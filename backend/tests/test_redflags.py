from datetime import date

from app.db import SessionLocal, init_db
from app.models import Entity, Event, Financial, Investigation, RedFlag
from app.services.redflags import detect_red_flags


def test_financial_and_governance_rules():
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="x", depth=0)
        db.add(inv)
        db.flush()
        e = Entity(investigation_id=inv.id, kind="company", key="company:123456789", label="TEST", siren="123456789",
                   is_root=True, source_ids=["s0"],
                   data={"identite": {"etat_administratif": "A", "date_creation": "2015-01-01", "nature_juridique": "5710",
                                      "tranche_effectif_salarie": "00"},
                         "bodacc": {"depots_comptes": ["2019-12-31"], "transferts_siege": ["2025-01-10", "2025-09-01"]}})
        db.add(e)
        db.flush()
        for y, ca, rn in [(2021, 5_000_000, 10_000), (2022, 3_000_000, -50_000), (2023, 2_900_000, -80_000)]:
            db.add(Financial(investigation_id=inv.id, entity_id=e.id, fiscal_year_end=date(y, 12, 31),
                             metrics={"chiffre_d_affaires": ca, "resultat_net": rn, "autonomie_financiere": 5.0}, source_id="s1"))
        for d in ("2024-03-01", "2025-02-01", "2025-06-01"):
            db.add(Event(investigation_id=inv.id, entity_id=e.id, date=date.fromisoformat(d), category="bodacc_modification",
                         title="m", description="Modification survenue sur l'administration.", source_id="s2"))
        db.add(Event(investigation_id=inv.id, entity_id=e.id, date=date(2025, 10, 1), category="bodacc_collective",
                     title="p", description="Jugement d'ouverture d'une procédure de redressement judiciaire", source_id="s3"))
        db.commit()
        flags = detect_red_flags(db, inv, today=date(2026, 12, 13))
        codes = {f.code for f in flags}
        assert {"PROCEDURE_COLLECTIVE", "TURNOVER_DIRIGEANTS", "DEGRADATION_CA", "PERTES_RECURRENTES",
                "AUTONOMIE_FAIBLE", "COMPTES_NON_DEPOSES", "TRANSFERTS_SIEGE", "INCOHERENCE_CA_EFFECTIF"} <= codes
        assert all(f.source_ids and f.evidence for f in flags)
        assert e.risk_score > 0
