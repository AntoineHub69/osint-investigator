"""Investigation coupée net (serveur tué) : la reprise finit le travail sans rien perdre ni compter deux fois."""
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from sqlalchemy import select

from app.connectors import registry
from app.connectors.base import ConnectorResult
from app.db import SessionLocal
from app.models import (
    Document, Entity, Event, Financial, HttpCache, Investigation, InvestigationCheckpoint, RedFlag, Relation,
)
from app.services import http, jobs, sources
from app.services.http import HttpError
from app.services.investigation import Investigator

from .test_engine import _mock
from .test_person import _mock as mock_person

ACTS = [{"kind": "acte", "id": f"a{i}", "date": f"2021-04-0{i}", "title": "Cession de parts", "types": [],
         "url": f"https://registre-national-entreprises.inpi.fr/api/actes/a{i}/download"} for i in range(1, 5)]
READING = {"pages_total": 2, "pages_ocr": 2, "operations": [{"page": 1, "texte": "cession"}], "a_verifier": [], "passages_a_verifier": [], "faits": None}


class Killed(BaseException):
    """Le processus disparaît : aucun gestionnaire d'erreur de l'application ne doit pouvoir l'intercepter."""


class World:
    """Sources simulées qui comptent les appels, vérifient l'absence de transaction ouverte et peuvent couper le serveur."""

    def __init__(self, monkeypatch, annuaire, bodacc, ratios):
        self.mock = lambda router: _mock(router, annuaire, bodacc, ratios)
        self.calls, self.kill_at, self.acts_read, self.open, self.engine = 0, None, [], [], None
        world, init = self, Investigator.__init__

        def spy(inv_self, db, inv):
            init(inv_self, db, inv)
            world.engine = inv_self

        async def company(siren):
            world.tick("inpi")
            raise HttpError("absent", 404)

        async def attachments(siren):
            world.tick("inpi")
            docs = ACTS if siren == "552032534" else []
            return ConnectorResult(connector="inpi_rne", source_name="INPI", url="https://inpi.test", data={"documents": docs, "bilans": []}, payload={})

        async def read(inv_self, ent, doc):
            inv_self.checkpoint()
            world.tick("acte")
            world.acts_read.append(doc["id"])
            return dict(READING), None

        async def gels():
            world.tick("gels")
            return ConnectorResult(connector="gels_avoirs", source_name="Gels", url="https://gels.test", data=[], payload={})

        async def no_wait(host):
            return None

        monkeypatch.setattr(http._limiter, "wait", no_wait)
        monkeypatch.setattr(sources.Policy, "delay", lambda self, attempt: 0)
        monkeypatch.setattr(Investigator, "__init__", spy)
        monkeypatch.setattr(registry.gels, "names", gels)
        monkeypatch.setattr(registry.inpi, "is_configured", lambda: True)
        monkeypatch.setattr(registry.inpi, "company", company)
        monkeypatch.setattr(registry.inpi, "attachments", attachments)
        monkeypatch.setattr(Investigator, "read_pdf_url", read)
        monkeypatch.setattr("app.services.ocr.ocr_available", lambda: True)

    def tick(self, what):
        self.calls += 1
        if self.engine.db.in_transaction():
            self.open.append((what, self.calls))
        if self.kill_at == self.calls:
            raise Killed

    def run(self, inv_id):
        with respx.mock(assert_all_called=False) as router:
            self.mock(router)
            for route in router.routes:
                handler = route.side_effect or (lambda request, r=route.return_value: r)
                route.mock(side_effect=lambda request, h=handler, p=str(route.pattern): (self.tick(p), h(request))[1])
            router.route().mock(side_effect=lambda request: (self.tick(str(request.url)), httpx.Response(404))[1])
            asyncio.run(jobs.run_investigation(inv_id))


@pytest.fixture
def world(monkeypatch, real_annuaire, real_bodacc, real_ratios):
    return World(monkeypatch, real_annuaire, real_bodacc, real_ratios)


PERSON = {"mode": "person", "press": False, "person": {"nom": "Chabassol", "prenoms": "Christophe", "date_naissance": "1959-07"}}


def new_investigation(options=None):
    with SessionLocal() as db:
        db.query(HttpCache).delete()
        inv = Investigation(title="t", query="552032534", depth=1, options=options or {"press": False, "judicial": False})
        db.add(inv)
        db.commit()
        return inv.id


def expire_lease(inv_id):
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "running" and inv.lease_owner == jobs.OWNER
        inv.lease_until = datetime.now(timezone.utc) - timedelta(seconds=1)
        db.commit()


def snapshot(inv_id):
    with SessionLocal() as db:
        def rows(model):
            return db.scalars(select(model).where(model.investigation_id == inv_id)).all()

        ents = {e.id: e for e in rows(Entity)}
        root = next(e for e in ents.values() if e.is_root)
        readings = (root.data.get("lecture_actes") or {}).get("societes") or []
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done" and not inv.error, inv.error
        assert not rows(InvestigationCheckpoint), "point de reprise effacé en fin d'investigation"
        return {
            "entites": sorted((e.key, e.expanded, e.depth) for e in ents.values()),
            "relations": sorted((ents[r.source_id].key, ents[r.target_id].key, r.kind) for r in rows(Relation)),
            "evenements": Counter((ents[e.entity_id].key, str(e.date), e.category, e.title, e.url) for e in rows(Event)),
            "documents": Counter((d.kind, d.url, d.title) for d in rows(Document)),
            "bilans": Counter((ents[f.entity_id].key, str(f.fiscal_year_end)) for f in rows(Financial)),
            "signaux": sorted((f.code, f.severity, f.confidence, f.title) for f in rows(RedFlag)),
            "score": inv.risk_score,
            "actes": [d["document"] for s in readings for d in s["documents"]],
            "operations": sum(len(s["operations"]) for s in readings),
        }


@pytest.mark.parametrize("options", [None, PERSON], ids=["societe", "personne"])
def test_cut_anywhere_then_resumed_gives_the_same_result(world, options):
    if options:
        world.mock = mock_person
    inv_id = new_investigation(options)
    world.run(inv_id)
    ref = snapshot(inv_id)
    assert options or ref["operations"] == len(ACTS)
    assert not world.open, "transaction restée ouverte pendant un appel externe"
    warm = new_investigation(options)
    world.calls = 0
    world.run(warm)  # les listes de sanctions restent en mémoire : les passages suivants font moins d'appels
    calls = world.calls
    assert calls > 10
    for kill_at in sorted({2, 3, 5, 8, *range(10, calls, max(1, calls // 10)), calls}):
        inv_id = new_investigation(options)
        world.calls, world.kill_at = 0, kill_at
        with pytest.raises(Killed):
            world.run(inv_id)
        world.kill_at = None
        expire_lease(inv_id)
        world.run(inv_id)
        assert snapshot(inv_id) == ref, f"coupure à l'appel {kill_at}/{calls}"


def test_acts_already_read_are_not_read_again(world):
    inv_id = new_investigation()
    real = world.tick

    def kill_on_third_act(what):
        if what == "acte" and len(world.acts_read) == 2:
            world.kill_at = world.calls + 1
        real(what)

    world.tick = kill_on_third_act
    with pytest.raises(Killed):
        world.run(inv_id)
    world.tick, world.kill_at = real, None
    expire_lease(inv_id)
    world.run(inv_id)
    assert sorted(world.acts_read) == [a["id"] for a in ACTS]  # chacun une seule fois
    with SessionLocal() as db:
        assert any("Reprise de l'investigation" in line["msg"] for line in db.get(Investigation, inv_id).log)


def test_failed_step_is_reported_and_can_be_retried(world, monkeypatch):
    """Une étape facultative en échec n'arrête pas l'enquête ; elle est signalée et « Reprendre » ne refait qu'elle."""
    async def broken(self, root):
        raise ValueError("panne")

    real = Investigator.public_contracts
    monkeypatch.setattr(Investigator, "public_contracts", broken)
    inv_id = new_investigation()
    world.run(inv_id)
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done" and "Marchés publics" in inv.error
        assert jobs.resumable(db, inv)
        monkeypatch.setattr(Investigator, "public_contracts", real)
        jobs.enqueue(db, inv, fresh=False)
    before = len(world.acts_read)
    world.run(inv_id)
    assert len(world.acts_read) == before
    snapshot(inv_id)
