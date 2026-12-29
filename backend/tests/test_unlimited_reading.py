"""Lecture de tous les actes sans limite de temps : résultats consultables pendant la lecture, pauses, pannes et blocages."""
import asyncio
import os
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import select

from app.config import get_settings
from app.connectors import registry
from app.connectors.base import ConnectorResult
from app.db import SessionLocal
from app.models import Document, Entity, Investigation, InvestigationCheckpoint
from app.services import act_reading, jobs, memory, ocr
from app.services.http import HttpError
from app.services.investigation import Investigator
from app.services.page_store import SUFFIX, PageStore

from .test_documents import blank_pdf, inpi, pages_read, read  # noqa: F401
from .test_resume import ACTS, READING, new_investigation, world  # noqa: F401


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app)


@pytest.fixture
def no_wait(monkeypatch):
    async def wait(self, seconds):
        return None

    monkeypatch.setattr(act_reading.ActReading, "wait_turn", wait)


# ------------------------------------------------------------------ investigation
def test_results_are_available_while_acts_are_being_read(world, monkeypatch, client):  # noqa: F811
    seen = []

    async def look(self, ent, doc):
        url = f"/api/investigations/{self.inv.id}"
        out, light = client.get(url).json(), client.get(url + "/suivi").json()
        acts = client.get(url + "/actes").json()["lecture"]
        seen.append((light["lecture"]["lus"], light["lecture"]["total"], len(acts["societes"][0]["documents"]) if acts else 0))
        assert out["status"] == light["status"] == "running" and out["risk_score"] is not None
        assert "PROVISOIRES" in out["summary"] and out["synthese"] and "lecture_actes" not in out["root"]["data"]
        assert client.get(url + "/report.pdf").status_code == 200
        doc_id = client.get(url + "/documents").json()[0]["id"]
        assert client.post(f"{url}/documents/{doc_id}/read").status_code == 409
        return dict(READING), None

    monkeypatch.setattr(Investigator, "read_pdf_url", look)
    monkeypatch.setattr("app.services.report.render_pdf", lambda db, inv: b"%PDF")
    inv_id = new_investigation()
    world.run(inv_id)
    n = len(ACTS)
    assert seen == [(i, n, i) for i in range(n)]
    out = client.get(f"/api/investigations/{inv_id}").json()
    assert out["status"] == "done" and out["lecture"] is None and "PROVISOIRES" not in out["summary"]


def test_reading_gives_way_then_continues_where_it_was(world, monkeypatch):  # noqa: F811
    monkeypatch.setattr(act_reading, "TURN_EVERY", 0)
    long = new_investigation()
    real, other = Investigator.read_pdf_url, []

    async def someone_arrives(self, ent, doc):
        if len(world.acts_read) == 1 and not other:
            other.append(new_investigation())
            with SessionLocal() as db:
                jobs.enqueue(db, db.get(Investigation, other[0]))
        return await real(self, ent, doc)

    monkeypatch.setattr(Investigator, "read_pdf_url", someone_arrives)
    world.run(long)
    with SessionLocal() as db:
        inv = db.get(Investigation, long)
        assert inv.status == "pending" and inv.lease_owner is None and len(world.acts_read) == 2
        lecture = db.scalar(select(Entity).where(Entity.investigation_id == long, Entity.is_root.is_(True))).data["lecture_actes"]
        assert lecture["actes_lus"] == 2, "ce qui est lu reste consultable pendant la pause"
        assert jobs.position(db, db.get(Investigation, other[0])) == 1 and jobs.position(db, inv) == 2
    assert jobs.claim() == other[0], "la nouvelle investigation passe avant la suite de la lecture"
    with SessionLocal() as db:
        db.get(Investigation, other[0]).status = "stopped"
        db.commit()
    world.run(long)
    assert sorted(world.acts_read) == [a["id"] for a in ACTS]  # chacun une seule fois
    with SessionLocal() as db:
        assert db.get(Investigation, long).status == "done"


def test_shortest_reading_goes_first():
    def add(total, lus):
        with SessionLocal() as db:
            inv = Investigation(title="t", query="552032534", status="pending", log=[])
            db.add(inv)
            db.flush()
            db.add(InvestigationCheckpoint(investigation_id=inv.id, key="lecture", value={"total": total, "lus": lus, "non_lus": 0}))
            db.commit()
            return inv.id

    big, small = add(300, 10), add(5, 2)
    assert jobs.should_give_way(big, {"total": 300, "lus": 10}) and not jobs.should_give_way(small, {"total": 5, "lus": 2})
    assert [jobs.claim(), jobs.claim()] == [small, big]


def test_inpi_outage_is_retried_then_left_for_resume(world, monkeypatch, no_wait):  # noqa: F811
    asked, down = [], True

    async def flaky(self, ent, doc):
        asked.append(doc["id"])
        if doc["id"] == "a2" and down:
            raise HttpError("panne", 503)
        return dict(READING), None

    monkeypatch.setattr(Investigator, "read_pdf_url", flaky)
    inv_id = new_investigation()
    world.run(inv_id)
    assert asked.count("a2") == 3 and all(asked.count(a["id"]) == 1 for a in ACTS if a["id"] != "a2")
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done" and "Lecture des actes" in inv.error and jobs.resumable(db, inv)
        b = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True))).data["lecture_actes"]["societes"][0]
        assert [d["raison"] for d in b["non_lus"]] == ["INPI sans réponse"]
        jobs.enqueue(db, inv, fresh=False)
    asked.clear()
    down = False
    world.run(inv_id)
    assert asked == ["a2"]
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done" and not inv.error


def test_company_found_in_an_act_is_followed(world, monkeypatch):  # noqa: F811
    """Un acte lu après les premiers résultats révèle une société : elle est développée et ses propres actes sont lus."""
    from .test_act_facts import company, reading, table

    read_for = []

    async def attachments(siren):
        docs = ACTS[:1] if siren == "552032534" else [{**ACTS[1], "id": f"b{siren}", "url": ACTS[1]["url"] + siren}]
        return ConnectorResult(connector="inpi_rne", source_name="INPI", url="https://inpi.test", data={"documents": docs}, payload={})

    async def acte(self, ent, doc):
        read_for.append(ent.siren)
        facts = {**reading("x")["faits"], "repartitions": [table((company("HOLDING DU LAC", "222222226"), 100))]} if ent.siren == "552032534" else None
        return {**READING, "operations": [], "faits": facts}, None

    monkeypatch.setattr(registry.inpi, "attachments", attachments)
    monkeypatch.setattr(Investigator, "read_pdf_url", acte)
    inv_id = new_investigation()
    world.run(inv_id)
    assert read_for[0] == "552032534" and "222222226" in read_for
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done" and not inv.error, inv.error
        found = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.siren == "222222226"))
        assert found.expanded or found.data.get("introuvable") or found.data.get("collecte_incomplete")


# ------------------------------------------------------------------ documents
def test_long_document_is_read_to_the_end(inpi, pages_read):  # noqa: F811
    files, asked = inpi
    files["https://inpi.test/long"] = blank_pdf(130)
    assert read("https://inpi.test/long")["pages_lues"] == 130
    read("https://inpi.test/long")
    assert len(pages_read) == 130 and len(asked) == 1


@pytest.fixture
def fake_reader(monkeypatch, tmp_path):
    """Processus de lecture réel, avec une reconnaissance simulée : la page 2 se comporte comme demandé."""
    def make(page_two: str):
        script = tmp_path / "lecteur.py"
        script.write_text(textwrap.dedent(f"""
            import json, os, sys, time
            sys.path.insert(0, {str(Path(ocr.__file__).parents[2])!r})
            from app.services import ocr
            def page(path, index, dpi=220):
                if index == 1:
                    {page_two}
                return [{{"block": 1, "par": 1, "words": [("mot", 96.0)], "conf": 96.0, "statut": "imprime", "boxes": []}}], []
            ocr.ocr_page = page
            ocr._main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))
        """))
        real = ocr._spawn_args

        def spawn(*args):
            cmd, options = real(*args)
            return [cmd[0], str(script), *cmd[3:]], options

        monkeypatch.setattr(ocr, "_spawn_args", spawn)
        pdf = tmp_path / "acte.pdf"
        pdf.write_bytes(blank_pdf(4))
        return str(pdf)

    return make


@pytest.mark.parametrize("page_two,why", [("time.sleep(600)", "délai dépassé"), ("os._exit(3)", "lecture interrompue"), ("1 / 0", "ZeroDivisionError")])
def test_blocked_page_does_not_block_the_document(fake_reader, monkeypatch, page_two, why):
    monkeypatch.setattr(ocr, "PAGE_STALL", 3)
    out = asyncio.run(asyncio.wait_for(ocr.read_document_isolated(fake_reader(page_two), poll=0.1), 60))
    assert out["pages_total"] == 4 and out["pages_lues"] == 3 and out["pages_non_lues"] == 1
    assert out["erreurs"] == [f"page 2 : {why}"]


def test_unreadable_file_fails_without_looping(tmp_path):
    pdf = tmp_path / "acte.pdf"
    pdf.write_bytes(b"pas un PDF")
    with pytest.raises(RuntimeError, match="impossible"):
        asyncio.run(asyncio.wait_for(ocr.read_document_isolated(str(pdf), poll=0.1), 60))


def test_cancelled_reading_kills_its_process_and_keeps_pages(fake_reader):
    pdf = fake_reader("open(path + '.pid', 'w').write(str(os.getpid())); time.sleep(600)")

    async def go():
        task = asyncio.create_task(ocr.read_document_isolated(pdf, poll=0.1))
        while not (os.path.exists(pdf + ".pid") and Path(pdf + ".pid").read_text()):
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(asyncio.wait_for(go(), 30))
    with pytest.raises(ProcessLookupError):
        os.kill(int(Path(pdf + ".pid").read_text()), 0)
    assert PageStore(pdf + SUFFIX).ocr(1) is not None


def test_report_goes_between_two_pages(fake_reader):
    """Un rapport demandé pendant une longue lecture n'attend que la fin de la page en cours."""
    pdf = fake_reader("open(path + '.la', 'w').close(); time.sleep(1.5)")

    def report():
        with memory.ask_turn(20):
            return PageStore(pdf + SUFFIX).ocr(3)

    async def go():
        task = asyncio.create_task(ocr.read_document_isolated(pdf, poll=0.1))
        while not os.path.exists(pdf + ".la"):
            await asyncio.sleep(0.05)
        assert await asyncio.to_thread(report) is None, "la page 3 attend que le rapport soit passé"
        return await task

    assert asyncio.run(asyncio.wait_for(go(), 60))["pages_lues"] == 4


# ------------------------------------------------------------------ hébergement et base
def test_api_stays_awake_only_while_working(monkeypatch):
    calls = []

    class Client:
        def __init__(self, **kw): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return None
        async def get(self, url): calls.append(url)

    monkeypatch.setattr("httpx.AsyncClient", Client)
    monkeypatch.setattr(jobs, "AWAKE_EVERY", 0.02)
    monkeypatch.setattr(get_settings(), "render_external_url", "https://api.exemple.invalid/")

    async def go():
        jobs.keep_awake()
        assert jobs._awake is None or jobs._awake.done()
        jobs.READING_ALONE.add("x")
        jobs.keep_awake()
        await asyncio.sleep(0.2)
        jobs.READING_ALONE.clear()
        await asyncio.wait_for(jobs._awake, 1)

    asyncio.run(go())
    assert len(calls) >= 2 and set(calls) == {"https://api.exemple.invalid/api/health"}


def test_results_are_not_rewritten_after_every_document(monkeypatch):
    """80 actes : les résultats complets sont réécrits de moins en moins souvent, pas à chaque acte."""
    writes, store = [], Investigator.store_lectures

    def spy(self, root):
        writes.append(1)
        store(self, root)

    async def read_one(self, ent, doc):
        return dict(READING), None

    monkeypatch.setattr(Investigator, "store_lectures", spy)
    monkeypatch.setattr(Investigator, "read_pdf_url", read_one)
    monkeypatch.setattr(act_reading, "PASSAGES_MAX", -1)
    with SessionLocal() as db:
        inv = Investigation(title="t", query="1", log=[])
        db.add(inv)
        db.flush()
        root = Entity(investigation_id=inv.id, kind="company", key="company:111111118", label="X", siren="111111118", is_root=True, data={}, source_ids=[])
        db.add(root)
        db.commit()
        engine = Investigator(db, inv)
        engine.entities, engine.active = {root.key: root}, True
        docs = [{"kind": "acte", "id": str(i), "title": "Statuts", "date": "2020-01-01", "url": f"https://inpi.test/{i}"} for i in range(80)]
        assert asyncio.run(engine.read_acts(root, docs))
        assert 15 < len(writes) < 40 and root.data["lecture_actes"]["actes_lus"] == 80


def test_reading_cut_by_a_restart_is_not_left_pending():
    with SessionLocal() as db:
        inv = Investigation(title="t", query="1", log=[])
        db.add(inv)
        db.flush()
        d = Document(investigation_id=inv.id, kind="acte", title="Statuts", data={"id": "1", "lecture": {"en_cours": True}})
        db.add(d)
        db.commit()
        doc_id = d.id
    jobs.forget_cut_readings()
    with SessionLocal() as db:
        assert "interrompue" in db.get(Document, doc_id).data["lecture"]["erreur"]
