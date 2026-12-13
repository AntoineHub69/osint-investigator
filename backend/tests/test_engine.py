"""Test de bout en bout du moteur à partir de réponses RÉELLES enregistrées
(fixtures capturées sur les API publiques le 13/12/2026), rejouées via respx."""
import asyncio
import re

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal, init_db
from app.models import Entity, Event, Financial, Investigation, RedFlag, Relation, SourceRecord
from app.services.investigation import run_investigation


def _mock(router, annuaire, bodacc, ratios):
    def annuaire_handler(request: httpx.Request):
        params = dict(request.url.params)
        if "nom_personne" in params:
            return httpx.Response(200, json={"results": [], "total_results": 0, "page": 1, "total_pages": 0})
        return httpx.Response(200, json=annuaire)

    router.get(url__regex=r"https://recherche-entreprises\.api\.gouv\.fr/search.*").mock(side_effect=annuaire_handler)
    router.get(url__regex=r"https://recherche-entreprises\.api\.gouv\.fr/near_point.*").mock(
        return_value=httpx.Response(200, json={"results": [], "total_results": 0})
    )

    def bodacc_handler(request: httpx.Request):
        if request.url.params.get("offset", "0") != "0":
            return httpx.Response(200, json={"total_count": bodacc["total_count"], "results": []})
        return httpx.Response(200, json=bodacc)

    router.get(url__regex=r"https://bodacc-datadila\.opendatasoft\.com/.*").mock(side_effect=bodacc_handler)
    router.get(url__regex=r"https://data\.economie\.gouv\.fr/.*").mock(return_value=httpx.Response(200, json=ratios))


def test_full_investigation(real_annuaire, real_bodacc, real_ratios):
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="552032534", depth=1, options={"press": False, "judicial": False})
        db.add(inv)
        db.commit()
        inv_id = inv.id
    with respx.mock(assert_all_called=False) as router:
        _mock(router, real_annuaire, real_bodacc, real_ratios)
        asyncio.run(run_investigation(inv_id))

    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done", inv.error
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        assert root.siren == "552032534" and root.label == "DANONE"
        persons = db.scalars(select(Entity).where(Entity.investigation_id == inv_id, Entity.kind == "person")).all()
        assert len(persons) >= 5
        rels = db.scalars(select(Relation).where(Relation.investigation_id == inv_id)).all()
        assert all(r.source_ids for r in rels), "chaque relation doit être sourcée"
        fins = db.scalars(select(Financial).where(Financial.investigation_id == inv_id)).all()
        assert len(fins) >= 5
        events = db.scalars(select(Event).where(Event.investigation_id == inv_id)).all()
        assert any(e.category == "bodacc_dpc" for e in events)
        sources = db.scalars(select(SourceRecord).where(SourceRecord.investigation_id == inv_id)).all()
        assert {s.connector for s in sources} >= {"annuaire", "bodacc", "ratios_inpi_bce"}
        assert all(s.sha256 for s in sources)
        flags = db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)).all()
        for f in flags:
            assert f.source_ids, f"red flag {f.code} sans source"
        assert inv.summary and "DANONE" in inv.summary

    # API + rapport PDF
    from app.main import app

    with TestClient(app) as client:
        r = client.get(f"/api/investigations/{inv_id}")
        assert r.status_code == 200 and r.json()["counts"]["companies"] >= 1
        g = client.get(f"/api/investigations/{inv_id}/graph").json()
        assert g["nodes"] and g["edges"]
        fin = client.get(f"/api/investigations/{inv_id}/financials").json()
        assert len(fin["analysis"]["series"]) == 5
        pdf = client.get(f"/api/investigations/{inv_id}/report.pdf")
        assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
        open("/tmp/rapport-test.pdf", "wb").write(pdf.content)
