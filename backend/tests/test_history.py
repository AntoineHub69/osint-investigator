"""Historique des sociétés : construction de l'état, état de référence et détection des changements."""
from app.db import SessionLocal, init_db
from app.models import CompanyChange, CompanySnapshot, Watch, Alert
from app.services import history as h


def company(**kw):
    base = {"nom_complet": "ACME", "nature_juridique": "5710", "activite_principale": "62.01Z", "etat_administratif": "A",
            "siege": {"siret": "11111111100011", "adresse": "1 RUE A 75001 PARIS", "libelle_commune": "PARIS"},
            "dirigeants": [{"type_dirigeant": "personne physique", "nom": "DURAND", "prenoms": "Paul Jean", "qualite": "Président",
                            "date_de_naissance": "1970-01"}]}
    return {**base, **kw}


ANN = [{"id": "1", "date": "2020-02-01", "famille": "creation", "capital": "10 000,00"},
       {"id": "2", "date": "2024-06-01", "famille": "dpc", "date_cloture_comptes": "2023-12-31"},
       {"id": "3", "date": "2025-06-01", "famille": "modification", "capital": "20000"}]


def test_build_state():
    s = h.build_state(company(), ANN)
    assert s["capital"]["montant"] == 20000 and s["capital"]["date"] == "2025-06-01"
    assert s["depots_comptes"] == ["2023-12-31"] and s["procedures"] == [] and s["radiations"] == []
    assert list(s["dirigeants"].values()) == ["Paul DURAND (Président)"]
    assert set(s["complet"]) == {"procedures", "depots_comptes", "radiations"}
    linked = h.build_state(company(), ANN, "procedures")
    assert linked["capital"] is None and linked["depots_comptes"] is None and linked["complet"] == ["procedures", "radiations"]
    unknown = h.build_state(company(), None)
    assert unknown["procedures"] is None and unknown["complet"] == []


def test_diff_all_kinds():
    ref = h.build_state(company(), ANN)
    cur = h.build_state(company(
        nom_complet="ACME HOLDING", nature_juridique="5499", activite_principale="70.10Z", etat_administratif="C",
        siege={"siret": "11111111100029", "adresse": "2 AV B 69001 LYON", "libelle_commune": "LYON"},
        dirigeants=[{"type_dirigeant": "personne morale", "siren": "999999999", "denomination": "HOLDCO", "qualite": "Président"}],
    ), ANN + [{"id": "4", "date": "2026-11-02", "famille": "modification", "capital": "1000"},
              {"id": "5", "date": "2026-11-03", "famille": "collective", "jugement": {"nature": "Jugement de liquidation judiciaire"}},
              {"id": "6", "date": "2026-11-04", "famille": "dpc", "date_cloture_comptes": "2025-12-31"},
              {"id": "7", "date": "2026-11-05", "famille": "radiation"}])
    out = {c["kind"]: c for c in h.diff_states(ref, cur)}
    assert set(out) == {"denomination", "forme_juridique", "activite", "etat", "siege", "dirigeants", "capital",
                        "procedure", "depot_comptes", "radiation"}
    assert out["capital"]["title"] == "Réduction de capital" and out["capital"]["severity"] == "high"
    assert out["siege"]["title"] == "Transfert du siège social"
    assert "arrivée : HOLDCO (Président)" in out["dirigeants"]["detail"] and "départ : Paul DURAND" in out["dirigeants"]["detail"]
    assert out["etat"]["title"] == "Entreprise cessée"
    assert "liquidation" in out["procedure"]["title"]
    assert out["depot_comptes"]["after"] == "2025-12-31"


def test_no_false_changes():
    ref = h.build_state(company(), ANN)
    assert h.diff_states({}, ref) == []  # premier passage : référence seulement
    assert h.diff_states(ref, h.build_state(company(), ANN)) == []
    # Champs inconnus (source indisponible) ou lecture partielle : jamais comparés
    assert h.diff_states(ref, h.build_state(None, None)) == []
    assert h.diff_states(ref, h.build_state(company(), [], "recent")) == []
    # Adresse identique à la casse et aux accents près
    same = company(siege={"siret": "11111111100011", "adresse": "1 rue a 75001 Paris", "libelle_commune": "PARIS"})
    assert h.diff_states(ref, h.build_state(same, ANN)) == []
    # Référence issue d'une lecture partielle : les anciennes annonces d'une lecture complète ne sont pas « nouvelles »
    partial_ref = h.merge_reference([h.build_state(company(), [], "procedures")])
    old_proc = [{"id": "p", "date": "2015-01-01", "famille": "collective", "jugement": {"nature": "Redressement"}}]
    assert [c["kind"] for c in h.diff_states(partial_ref, h.build_state(company(), ANN + old_proc))] == ["procedure"]
    no_bodacc_ref = h.merge_reference([h.build_state(company(), None)])
    assert h.diff_states(no_bodacc_ref, h.build_state(company(), ANN + old_proc)) == []


def test_merge_reference_keeps_last_known_values():
    newest = h.build_state(company(), [], "recent")  # capital inconnu (aucune annonce récente)
    older = h.build_state(company(), ANN)
    ref = h.merge_reference([newest, older])
    assert ref["capital"]["montant"] == 20000 and ref["depots_comptes"] == ["2023-12-31"]
    assert set(ref["complet"]) == {"procedures", "depots_comptes", "radiations"}
    stored = h.cumulate(ref, newest)
    assert stored["depots_comptes"] == ["2023-12-31"] and set(stored["complet"]) == set(ref["complet"])


def test_record_journal_and_watch_alerts():
    init_db()
    siren = "222222222"
    with SessionLocal() as db:
        assert h.record(db, siren, h.build_state(company(), ANN), "enquete", "inv1") == []
        w = Watch(siren=siren, label="ACME")
        db.add(w)
        db.flush()
        moved = company(siege={"siret": "11111111100029", "adresse": "2 AV B 69001 LYON", "libelle_commune": "LYON"})
        changes = h.record(db, siren, h.build_state(moved, None), "enquete", "inv2")
        assert [c.kind for c in changes] == ["siege"] and changes[0].previous_snapshot_id
        alerts = db.query(Alert).filter(Alert.watch_id == w.id).all()
        assert len(alerts) == 1 and "investigation" in alerts[0].detail
        # Le BODACC non relu au 2e passage : la référence garde le capital et les comptes connus
        ref, last = h.reference_for(db, siren)
        assert ref["capital"]["montant"] == 20000 and last.investigation_id == "inv2"
        db.query(Alert).delete()
        db.query(Watch).delete()
        db.query(CompanyChange).delete()
        db.query(CompanySnapshot).delete()
        db.commit()
