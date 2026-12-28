"""Surveillance : import d'une liste, vérification par lots, actes INPI. Données synthétiques."""
import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.connectors import registry
from app.db import SessionLocal, init_db
from app.models import Alert, CompanyChange, CompanySnapshot, Watch
from app.services import watch as svc

SIRENS = ["552032534", "732829320", "542065479"]


@pytest.fixture
def db(monkeypatch):
    init_db()

    async def company(siren):
        return {"siren": siren, "nom_complet": f"SOCIETE {siren}", "etat_administratif": "A", "dirigeants": []}

    async def none(*a):
        return []

    async def docs(siren):
        return None

    monkeypatch.setattr(svc, "fetch_company_fresh", company)
    monkeypatch.setattr(svc, "fetch_bodacc_full", none)
    monkeypatch.setattr(svc, "fetch_bodacc_recent", none)
    monkeypatch.setattr(svc, "fetch_inpi_documents", docs)
    with SessionLocal() as s:
        yield s
        s.rollback()
        for m in (Alert, Watch, CompanyChange, CompanySnapshot):
            s.execute(delete(m))
        s.commit()


def watches(db, n=3):
    for x in SIRENS[:n]:
        db.add(Watch(siren=x, label=x))
    db.commit()


def test_new_inpi_filing_raises_one_alert(db, monkeypatch):
    acts = [{"kind": "acte", "id": "1", "title": "Statuts", "date": "2020-01-01"}]

    async def docs(siren):
        return list(acts)

    monkeypatch.setattr(svc, "fetch_inpi_documents", docs)
    watches(db, 1)
    w = db.scalar(select(Watch))
    assert asyncio.run(svc.check_watch(db, w)) == []  # référence
    acts += [{"kind": "acte", "id": "2", "title": "Cession de parts", "date": "2026-12-20"},
             {"kind": "comptes", "id": "2", "title": "Comptes annuels clos le 2025-12-31", "date_cloture": "2025-12-31", "date": "2026-12-20"}]
    made = asyncio.run(svc.check_watch(db, w))
    assert sorted(a.kind for a in made) == ["acte_inpi", "comptes_inpi"] and "20/12/2026" in made[0].detail
    assert asyncio.run(svc.check_watch(db, w)) == []


def test_accounts_already_announced_by_bodacc_are_not_repeated():
    d = [{"kind": "comptes", "id": "9", "date_cloture": "2025-12-31"}]
    assert svc.inpi_alerts("552032534", d, set(), {"2025-12-31"}) == [] and len(svc.inpi_alerts("552032534", d, set(), set())) == 1


def test_inpi_outage_keeps_the_rest_and_the_reference(db, monkeypatch):
    async def ok(siren):
        return [{"kind": "acte", "id": "1", "title": "Statuts"}]

    async def down(siren):
        raise RuntimeError("503")

    watches(db, 1)
    w = db.scalar(select(Watch))
    monkeypatch.setattr(svc, "fetch_inpi_documents", ok)
    asyncio.run(svc.check_watch(db, w))
    monkeypatch.setattr(svc, "fetch_inpi_documents", down)
    asyncio.run(svc.check_watch(db, w))
    assert w.last_error is None and w.last_checked_at and w.baseline["inpi"] == "erreur" and w.baseline["inpi_ids"] == ["acte:1"]


def test_batches_resume_and_skip_failures(db, monkeypatch):
    async def company(siren):
        if siren == SIRENS[0]:
            raise RuntimeError("503")
        return {"siren": siren, "nom_complet": "X", "dirigeants": []}

    monkeypatch.setattr(svc, "fetch_company_fresh", company)
    watches(db)
    first = asyncio.run(svc.run_all(db, budget=0))
    assert first["entreprises"] == 1 and first["restantes"] == 2
    rest = asyncio.run(svc.run_all(db, since=datetime.fromisoformat(first["depuis"])))
    assert rest["entreprises"] == 2 and rest["restantes"] == 0 and first["erreurs"] + rest["erreurs"] == 1  # l'échec ne boucle pas


def test_automatic_pass_only_takes_late_companies(db):
    watches(db)
    now = datetime.now(timezone.utc)
    a, b, c = db.scalars(select(Watch).order_by(Watch.siren))
    a.last_checked_at = a.last_attempt_at = now - timedelta(hours=5)      # vérifiée récemment
    b.last_checked_at, b.last_attempt_at = now - timedelta(days=2), now - timedelta(minutes=10)  # vient d'échouer
    c.last_checked_at = c.last_attempt_at = now - timedelta(days=2)
    db.commit()
    assert asyncio.run(svc.auto_pass())["entreprises"] == 1
    assert asyncio.run(svc.auto_pass()) is None


def test_import_recognises_numbers_and_names(db, monkeypatch):
    def co(siren, name):
        return {"siren": siren, "nom_complet": name, "etat_administratif": "A", "siege": {"libelle_commune": "PARIS"}}

    async def search(q, per_page=10):
        if q == "panne":
            raise RuntimeError("503")
        return SimpleNamespace(data={"Danone": [co(SIRENS[0], "DANONE"), co("111", "DANONE NUTRITION")], "Dupont": [co("1", "DUPONT"), co("2", "DUPONT")]}.get(q, []))

    monkeypatch.setattr(registry.annuaire, "search", search)
    watches(db, 0)
    db.add(Watch(siren=SIRENS[2], label="x"))
    db.commit()
    text = f"{SIRENS[1][:3]} {SIRENS[1][3:6]} {SIRENS[1][6:]};Ma société\n{SIRENS[1]}00012\n123456789\nDanone\nDupont\nRien\npanne\n{SIRENS[2]}\n\n--\n"
    from app.main import app

    with TestClient(app) as client:
        r = client.post("/api/watches/preview", json={"texte": text}).json()
        got = {x["saisie"]: x for x in r["lignes"]}
        assert [x["statut"] for x in r["lignes"]] == ["ok", "doublon", "invalide", "ok", "a_choisir", "introuvable", "erreur", "deja_suivie", "invalide"]
        assert got["Danone"]["siren"] == SIRENS[0] and r["lignes"][0]["label"] == "Ma société" and len(got["Dupont"]["choix"]) == 2
        body = {"entreprises": [{"siren": SIRENS[0], "label": "DANONE"}, {"siren": SIRENS[2]}], "emails": "a@example.org"}
        assert client.post("/api/watches/import", json=body).json() == {"ajoutees": 1, "deja_suivies": 1}
        run = client.post("/api/watches/run?nouvelles=true&budget=20").json()
        assert run["entreprises"] == 2 and run["restantes"] == 0
        assert client.post("/api/watches/run?nouvelles=true").json()["entreprises"] == 0
        assert client.post("/api/watches/import", json={**body, "emails": "pas-un-mail"}).status_code == 422
