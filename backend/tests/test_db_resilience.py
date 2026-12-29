"""Transactions courtes et coupures de la base ; panne du site de l'AMF."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.connectors import registry
from app.connectors.base import ConnectorResult
from app.db import SessionLocal, init_db
from app.models import Document, Entity, HttpCache, Investigation
from app.services import http
from app.services.investigation import Investigator

AMF = (Path(__file__).parent / "fixtures" / "amf_sanctions.json").read_text()
READING = {"pages_total": 3, "pages_ocr": 3, "operations": [], "a_verifier": [], "passages_a_verifier": [], "faits": None}


@pytest.fixture
def engine():
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="867500738", depth=0, root_siren="867500738", log=[])
        db.add(inv)
        db.flush()
        ent = Entity(investigation_id=inv.id, kind="company", key="company:867500738", label="ACME", siren="867500738",
                     is_root=True, data={}, source_ids=[])
        db.add(ent)
        db.commit()
        eng = Investigator(db, inv)
        eng.entities[ent.key] = ent
        yield eng


def root_of(eng) -> Entity:
    return eng.entities["company:867500738"]


def lost():
    return OperationalError("UPDATE entities", {}, Exception("terminating connection due to idle-in-transaction timeout"))


def fail_commit(monkeypatch, db, times: int):
    real, state = db.commit, {"left": times}

    def commit():
        if state["left"]:
            state["left"] -= 1
            raise lost()
        real()

    monkeypatch.setattr(db, "commit", commit)


def test_no_transaction_open_while_reading_acts(engine, monkeypatch):
    """Ni le téléchargement ni l'OCR ne doivent s'exécuter avec une transaction ouverte."""
    seen = []

    async def download(url, path, **kw):
        seen.append(engine.db.in_transaction())
        Path(path).write_bytes(b"%PDF-1.4")
        return 8

    async def ocr(*args, **kw):
        seen.append(engine.db.in_transaction())
        return dict(READING)

    monkeypatch.setattr(registry.inpi, "download_pdf", download)
    monkeypatch.setattr("app.services.ocr.read_document_isolated", ocr)
    monkeypatch.setattr("app.services.ocr.ocr_available", lambda: True)
    ent = root_of(engine)
    docs = [{"kind": "acte", "date": f"2021-04-0{i}", "title": "Cession de parts", "url": f"https://inpi.test/{i}"} for i in (1, 2)]
    ent.data = {"avant": True}
    engine.db.flush()  # transaction ouverte à l'entrée, comme dans la cascade
    asyncio.run(engine.read_acts(ent, docs))
    assert seen == [False] * 4
    assert len(engine.lectures["867500738"]["documents"]) == 2
    with SessionLocal() as other:  # tout est enregistré, sans attendre la fin de l'étape
        rows = other.scalars(select(Document).where(Document.investigation_id == engine.inv.id)).all()
        assert len(rows) == 2 and all(r.data["lecture"]["pages_ocr"] == 3 for r in rows)
        assert other.get(Entity, ent.id).data == {"avant": True}


def test_safe_step_starts_without_open_transaction(engine):
    root_of(engine).data = {"x": 1}
    engine.db.flush()

    async def step():
        return engine.db.in_transaction()

    assert asyncio.run(engine.safe("Étape", step())) is False


def test_write_is_replayed_after_connection_loss(engine, monkeypatch):
    ent = root_of(engine)

    def save():
        ent.data = {**ent.data, "n": ent.data.get("n", 0) + 1}

    engine.checkpoint()
    real, calls = engine.db.commit, []

    def commit():
        calls.append(1)
        if len(calls) == 2:  # 1er appel : point de contrôle ; 2e : l'écriture elle-même
            raise lost()
        real()

    monkeypatch.setattr(engine.db, "commit", commit)
    engine.write(save)
    with SessionLocal() as other:
        assert other.get(Entity, ent.id).data == {"n": 1}


def test_session_usable_and_loss_reported_after_disconnect(engine, monkeypatch):
    ghost, _ = engine.upsert_entity("person", "person:x", "X", 0, None)  # jamais validée
    fail_commit(monkeypatch, engine.db, 1)
    engine.logline("suite")
    assert "person:x" not in engine.entities and "company:867500738" in engine.entities
    msgs = [e["msg"] for e in engine.inv.log]
    assert "interrompue puis rétablie" in msgs[0] and msgs[1] == "suite"


def test_failed_flush_does_not_poison_next_steps(engine):
    """Le cas du journal : une étape avale l'erreur de flush, la suivante doit pouvoir écrire."""
    engine.db.add(Document(investigation_id=engine.inv.id, kind=None, title=None))
    with pytest.raises(Exception):
        engine.db.flush()
    assert not engine.db.is_active
    engine.logline("après l'échec")
    assert engine.inv.log[-1]["msg"] == "après l'échec"


# ------------------------------------------------------------------ AMF
@pytest.fixture
def no_sleep(monkeypatch):
    waits = []

    async def sleep(d):
        waits.append(d)

    monkeypatch.setattr(http.asyncio, "sleep", sleep)
    with SessionLocal() as db:
        init_db()
        db.query(HttpCache).filter(HttpCache.url.like("%amf-france%")).delete(synchronize_session=False)
        db.commit()
    return waits


MAINTENANCE = httpx.Response(503, text="<!-- maintenance.html --><html></html>", headers={"Retry-After": "5"})


def amf_state(root):
    return next(s for s in root.data["sanctions"]["sources"] if s["id"] == "amf")


def screen(engine, monkeypatch):
    from app.services import sanctions

    async def empty():
        return ConnectorResult(connector="x", source_name="x", url="x", data=[], payload={})

    monkeypatch.setattr(registry.gels, "names", empty)
    monkeypatch.setattr(registry.eu_sanctions, "entries", empty)
    found = asyncio.run(sanctions.screen(engine, root_of(engine)))
    sanctions.log_screening(engine, root_of(engine), found)
    return amf_state(root_of(engine)), [e["msg"] for e in engine.inv.log]


@respx.mock
def test_amf_retry_then_success(no_sleep):
    route = respx.get(url__startswith="https://www.amf-france.org/fr/rest/listing_sanction/").mock(
        side_effect=[MAINTENANCE, MAINTENANCE, httpx.Response(200, text=AMF)])
    res = asyncio.run(registry.amf.listing("sanction"))
    assert route.call_count == 3 and res.data and "copie_du" not in res.payload
    assert [w for w in no_sleep if w >= 2] == [5, 5]


@respx.mock
def test_amf_down_without_copy_is_reported_not_fatal(engine, no_sleep, monkeypatch):
    route = respx.get(url__startswith="https://www.amf-france.org/").mock(return_value=MAINTENANCE)
    state, msgs = screen(engine, monkeypatch)
    assert state["statut"] == "inaccessible" and route.call_count == 3  # 3 essais, puis la source est en pause pour la seconde liste
    assert any("site en maintenance" in m for m in msgs)
    assert "NON VÉRIFIÉ, source indisponible : AMF" in msgs[-1]
    from app.services.leads import build_leads

    lead = next(x for x in build_leads(engine.db, engine.inv) if x["id"] == "sources")
    assert lead["statut"] == "partiel" and not any("dans les sanctions AMF" in c["texte"] for c in lead["constats"])


@respx.mock
def test_amf_down_uses_dated_copy(engine, no_sleep, monkeypatch):
    respx.get(url__startswith="https://www.amf-france.org/").mock(return_value=MAINTENANCE)
    old = datetime.now(timezone.utc) - timedelta(days=4)
    with SessionLocal() as db:
        for kind in ("sanction", "transaction"):
            db.add(HttpCache(key=f"copie-{kind}", url=f"https://www.amf-france.org/fr/rest/listing_{kind}/all/0/1", status_code=200,
                             body=json.dumps(json.loads(AMF)), fetched_at=old))
        db.commit()
    state, msgs = screen(engine, monkeypatch)
    assert state["statut"] == "copie" and state["mise_a_jour"] == old.date().isoformat() and state["total"] > 0
    assert "n'ont pas été vérifiées" in state["erreur"] and "AMF (copie antérieure)" in msgs[-1]
