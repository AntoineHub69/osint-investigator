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
        # Historique : l'état de DANONE est conservé ; un second passage identique ne signale aucun changement
        hist = client.get(f"/api/investigations/{inv_id}/changes").json()
        assert hist["passages"] >= 1 and hist["etat_connu"]["denomination"] == "DANONE"
        assert hist["etat_connu"]["depots_comptes"], "comptes déposés relevés au BODACC"
        before = len(client.get("/api/changes?siren=552032534").json())
        rerun = Investigation(title="t2", query="552032534", depth=1, options={"press": False, "judicial": False})
        with SessionLocal() as db:
            db.add(rerun)
            db.commit()
        with respx.mock(assert_all_called=False) as router:
            _mock(router, real_annuaire, real_bodacc, real_ratios)
            asyncio.run(run_investigation(rerun.id))
        assert len(client.get("/api/changes?siren=552032534").json()) == before
        assert client.get("/api/companies/552032534/history").json()["passages"] >= 2
        open("/tmp/rapport-test.pdf", "wb").write(pdf.content)


def test_interrupted_investigation_is_marked_failed_not_relaunched():
    """Après un redémarrage (ex. manque de mémoire), aucune relance automatique : passage en erreur."""
    from app.services import investigation as engine

    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="552032534", depth=0, status="running", progress=15)
        db.add(inv)
        db.commit()
        inv_id = inv.id
    engine.resume_interrupted()
    assert not engine._TASKS
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "error" and "redémarrage" in inv.error


def test_stop_keeps_collected_data(real_annuaire, real_bodacc, real_ratios):
    """Arrêt pendant la cascade : la tâche est annulée, l'investigation conclue avec les données partielles."""
    from app.services import investigation as engine

    from app.models import HttpCache

    init_db()
    with SessionLocal() as db:
        db.query(HttpCache).delete()  # éviter que le cache des tests précédents ne court-circuite la source lente
        inv = Investigation(title="t", query="552032534", depth=2, options={"press": False, "judicial": False})
        db.add(inv)
        db.commit()
        inv_id = inv.id

    async def slow_person(request):
        await asyncio.sleep(30)  # simule une source très lente
        return httpx.Response(200, json={"results": []})

    async def scenario():
        engine.launch(inv_id)
        for _ in range(200):
            await asyncio.sleep(0.05)
            with SessionLocal() as db:
                if (db.get(Investigation, inv_id).progress or 0) >= 30:
                    break
        with SessionLocal() as db:
            await engine.stop(db, db.get(Investigation, inv_id))

    with respx.mock(assert_all_called=False) as router:
        router.get(url__regex=r".*nom_personne.*").mock(side_effect=slow_person)
        _mock(router, real_annuaire, real_bodacc, real_ratios)
        asyncio.run(asyncio.wait_for(scenario(), 25))
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done"
        assert "PARTIELS" in inv.summary
        assert any("arrêtée par l'utilisateur" in l["msg"] for l in inv.log)
        assert db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))


def test_non_diffusible_company_does_not_crash():
    """Réponse réelle de l'Annuaire pour une entreprise non diffusible (SIREN 852890011, 13/12/2026)."""
    import json
    from pathlib import Path

    fix = Path(__file__).parent / "fixtures"
    annuaire = json.loads((fix / "annuaire_nd.json").read_text())
    bodacc = json.loads((fix / "bodacc_nd.json").read_text())
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="852890011", depth=1, options={"press": True, "judicial": False})
        db.add(inv)
        db.commit()
        inv_id = inv.id
    with respx.mock(assert_all_called=False) as router:
        _mock(router, annuaire, bodacc, {"total_count": 0, "results": []})
        asyncio.run(run_investigation(inv_id))
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done", inv.error
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        assert root.data["identite"]["non_diffusible"] is True
        assert root.label == "Entreprise non diffusible (852890011)"
        assert root.data["siege"]["latitude"] is None
        # aucune personne fictive créée à partir des champs masqués
        assert not db.scalars(select(Entity).where(Entity.investigation_id == inv_id, Entity.kind == "person")).all()
        assert "non diffusible" in inv.summary
        assert any("non diffusible" in l["msg"].lower() for l in inv.log)

    from app.main import app

    with TestClient(app) as client:
        assert client.get(f"/api/investigations/{inv_id}/report.pdf").content[:4] == b"%PDF"


def test_bodacc_identity_fallback():
    """Repli BODACC : la dénomination légale publiée remplace l'intitulé masqué."""
    from app.services.investigation import Investigator

    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="123456789", depth=0)
        db.add(inv)
        db.flush()
        ent = Entity(investigation_id=inv.id, kind="company", key="company:123456789", label="Entreprise non diffusible (123456789)",
                     siren="123456789", is_root=True, data={"identite": {"non_diffusible": True}}, source_ids=[])
        db.add(ent)
        db.commit()
        Investigator(db, inv).bodacc_identity_fallback(ent, [
            {"denomination": "[NON-DIFFUSIBLE]"},
            {"denomination": "ACME CONSEIL", "forme_juridique": "SAS", "adresse": "1 rue X 75001 Paris",
             "date": "2025-01-02", "url": "https://www.bodacc.fr/x"},
        ], "s1")
        assert ent.label == "ACME CONSEIL"
        assert ent.data["identite_legale"]["source"] == "BODACC"


def test_queued_investigation_is_relaunched_after_restart():
    from app.services import investigation as engine

    init_db()

    with SessionLocal() as db:
        inv = Investigation(title="t", query="552032534", status="pending", options={},
                            log=[{"t": "2026-01-01T00:00:00", "level": "info", "msg": "En file d'attente : une autre investigation est en cours"}])
        db.add(inv)
        db.commit()
        inv_id = inv.id
    assert inv_id in engine.resume_interrupted()
    with SessionLocal() as db:
        assert db.get(Investigation, inv_id).status == "pending"
        db.get(Investigation, inv_id).status = "error"
        db.commit()


def test_worker_process_survives_child_crash(monkeypatch):
    """Le fils est tué (comme par le noyau en cas de manque de mémoire) : l'investigation passe en erreur
    avec un message clair, et le processus parent continue."""
    import sys
    from app.services import investigation as engine

    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="x", status="running", options={}, log=[])
        db.add(inv)
        db.commit()
        inv_id = inv.id

    real = asyncio.create_subprocess_exec

    async def fake_exec(*args, **kw):
        return await real(sys.executable, "-c", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    asyncio.run(engine._run_in_subprocess(inv_id))
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "error" and "manque de mémoire" in inv.error
