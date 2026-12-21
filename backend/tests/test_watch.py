"""Surveillance : annonces BODACC et vérification complète avec journal des changements (données synthétiques)."""
import asyncio

from sqlalchemy import select

from app.db import SessionLocal, init_db
from app.models import Alert, CompanyChange, CompanySnapshot, Watch
from app.services import watch as svc
from app.services.watch import bodacc_alerts


def test_bodacc_alerts():
    ann = [{"id": "1", "famille": "collective", "famille_lib": "Procédure collective", "jugement": {"nature": "Jugement d'ouverture de redressement judiciaire"},
            "date": "2026-12-01", "descriptif": "x", "url": "u"},
           {"id": "2", "famille": "modification", "famille_lib": "Modification", "date": "2026-12-02", "descriptif": "y", "url": "v"},
           {"id": "3", "famille": "radiation", "famille_lib": "Radiation", "date": "2026-12-03", "descriptif": "", "url": None}]
    out = bodacc_alerts(ann, {"2"})
    assert [a["kind"] for a in out] == ["procedure", "radiation"]
    assert out[0]["severity"] == "high" and "redressement" in out[0]["title"]


def _company(dirigeant="DURAND", siret="12345678900011", adresse="1 RUE A 75001 PARIS"):
    return {"siren": "123456789", "nom_complet": "ACME", "nature_juridique": "5710", "activite_principale": "62.01Z",
            "etat_administratif": "A", "siege": {"siret": siret, "adresse": adresse, "libelle_commune": "PARIS"},
            "dirigeants": [{"type_dirigeant": "personne physique", "nom": dirigeant, "prenoms": "Paul", "qualite": "Président",
                            "date_de_naissance": "1970-01"}]}


def test_check_watch_detects_changes(monkeypatch):
    init_db()
    full = [{"id": "a1", "date": "2024-05-01", "famille": "dpc", "date_cloture_comptes": "2023-12-31"},
            {"id": "a0", "date": "2020-01-01", "famille": "creation", "capital": "10000"}]
    recent = [{"id": "a2", "date": "2026-12-15", "famille": "modification", "famille_lib": "Modification", "capital": "5000",
               "descriptif": "Réduction du capital", "url": "https://bodacc/a2"},
              {"id": "a3", "date": "2026-12-16", "famille": "collective", "famille_lib": "Procédure collective",
               "jugement": {"nature": "Jugement d'ouverture de redressement judiciaire"}, "url": "https://bodacc/a3"},
              {"id": "a4", "date": "2026-12-17", "famille": "dpc", "date_cloture_comptes": "2025-12-31"}]
    state = {"company": _company(), "full": full, "recent": []}

    async def company(siren):
        return state["company"]

    async def fetch_full(siren):
        return state["full"]

    async def fetch_recent(siren, since):
        return state["recent"]

    monkeypatch.setattr(svc, "fetch_company_fresh", company)
    monkeypatch.setattr(svc, "fetch_bodacc_full", fetch_full)
    monkeypatch.setattr(svc, "fetch_bodacc_recent", fetch_recent)
    monkeypatch.setattr(svc, "send_alert_email", lambda w, a: False)

    with SessionLocal() as db:
        w = Watch(siren="123456789", label="ACME")
        db.add(w)
        db.commit()
        assert asyncio.run(svc.check_watch(db, w)) == []  # référence : lecture complète du BODACC, aucune alerte

        state["company"] = _company(dirigeant="MARTIN", siret="12345678900029", adresse="9 AV B 69001 LYON")
        state["recent"] = recent
        created = asyncio.run(svc.check_watch(db, w))
        kinds = sorted(a.kind for a in created)
        assert kinds == ["bodacc", "capital", "depot_comptes", "dirigeants", "procedure", "siege"], kinds
        cap = next(a for a in created if a.kind == "capital")
        assert cap.title == "Réduction de capital" and cap.severity == "high"
        assert db.scalar(select(CompanySnapshot).where(CompanySnapshot.siren == "123456789").limit(1)) is not None
        assert len(db.scalars(select(CompanyChange).where(CompanyChange.siren == "123456789")).all()) == 5

        # Même état au passage suivant : rien de nouveau
        assert asyncio.run(svc.check_watch(db, w)) == []
        db.query(Alert).delete()
        db.query(Watch).delete()
        db.query(CompanyChange).delete()
        db.query(CompanySnapshot).delete()
        db.commit()
