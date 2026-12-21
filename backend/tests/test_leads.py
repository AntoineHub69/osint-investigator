"""Pistes d'investigation sur des données de test synthétiques (aucune donnée réelle)."""
from datetime import date

from app.db import SessionLocal, init_db
from app.models import Entity, Event, Investigation, Relation
from app.services.leads import build_leads
from app.services.redflags import detect_red_flags


def test_leads_and_flags():
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="111111111", status="done", options={}, log=[])
        db.add(inv)
        db.flush()
        root = Entity(investigation_id=inv.id, kind="company", key="company:111111111", label="CIBLE SAS", siren="111111111",
                      is_root=True, depth=0, source_ids=[], data={
                          "identite": {"date_creation": "2015-01-01", "etat_administratif": "A"},
                          "gouvernance": [
                              {"date": "2022-01-10", "roles": [{"role": "Président", "nom": "DURAND Paul"}]},
                              {"date": "2022-06-01", "roles": [{"role": "Président", "nom": "MARTIN Luc"}]},
                              {"date": "2023-03-01", "roles": [{"role": "Président", "nom": "PETIT Anne"}]},
                          ],
                          "comptes_inpi": {"source_id": "s", "depots": [], "bilans_saisis": [
                              {"date_cloture": "2022-12-31", "type_bilan": "C", "postes": {"chiffre_affaires": 1e6, "dettes_fiscales_sociales": 1e5, "creances_clients": 2e5, "dettes_fournisseurs": 1e5}},
                              {"date_cloture": "2023-12-31", "type_bilan": "C", "postes": {"chiffre_affaires": 1e6, "dettes_fiscales_sociales": 3e5, "creances_clients": 2e5, "dettes_fournisseurs": 1e5}},
                          ]},
                          "decp": {"total": 0, "marches": [], "par_nature": []},
                      })
        buyer = Entity(investigation_id=inv.id, kind="company", key="company:222222222", label="REPRISE SAS", siren="222222222",
                       depth=1, source_ids=[], data={})
        person = Entity(investigation_id=inv.id, kind="person", key="person:x", label="PETIT Anne", depth=0, source_ids=[], data={
            "nom": "PETIT", "prenoms": "Anne", "sanctions_bodacc": {"resultats": [
                {"date": "2020-01-01", "personne": "PETIT, Anne", "nature": "Jugement d'interdiction de gérer",
                 "complement": "ancien représentant légal de REPRISE SAS", "url": "u", "societe_citee_liee": ["REPRISE SAS"]}]}})
        db.add_all([root, buyer, person])
        db.flush()
        db.add_all([
            Relation(investigation_id=inv.id, source_id=person.id, target_id=root.id, kind="dirigeant", role="Président", source_ids=[]),
            Relation(investigation_id=inv.id, source_id=person.id, target_id=buyer.id, kind="dirigeant", role="Gérant", source_ids=[]),
            Event(investigation_id=inv.id, entity_id=root.id, date=date(2023, 6, 1), category="bodacc_collective", title="Liquidation",
                  data={"jugement": {"nature": "Jugement arrêtant le plan de cession",
                                     "complementJugement": "Plan de cession au profit de la société REPRISE SAS. Liquidateur : Maître X"}}),
            Event(investigation_id=inv.id, entity_id=root.id, date=date(2023, 3, 1), category="bodacc_modification",
                  title="Modification", description="Modification de l'administration"),
        ])
        db.commit()
        pistes = {p["id"]: p for p in build_leads(db, inv)}
        assert len(pistes) == 7 and "flux" in pistes
        assert pistes["procedures"]["statut"] == "alerte" and pistes["procedures"]["reprises"][0]["societe_liee"] == "REPRISE SAS"
        assert pistes["nominations"]["statut"] == "alerte"
        assert pistes["dirigeants"]["statut"] == "alerte"
        assert pistes["bfr"]["statut"] == "alerte"
        codes = {f.code for f in detect_red_flags(db, inv)}
        assert {"REPRISE_ACTIFS_SOCIETE_LIEE", "NOMINATIONS_AVANT_PROCEDURE", "SANCTION_DIRIGEANT", "DETTES_FISCALES_SOCIALES"} <= codes, codes
