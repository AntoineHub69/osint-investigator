"""Surveillance : comparaison d'instantanés et annonces BODACC (données synthétiques)."""
from app.services.watch import bodacc_alerts, diff, officer_set


def test_officer_changes_and_state():
    old = {"dirigeants": officer_set([{"type_dirigeant": "personne physique", "nom": "DURAND", "prenoms": "Paul", "qualite": "Président",
                                       "date_de_naissance": "1970-01"}]), "etat": "A"}
    new = {"dirigeants": officer_set([{"type_dirigeant": "personne physique", "nom": "MARTIN", "prenoms": "Luc", "qualite": "Président",
                                       "date_de_naissance": "1980-02"}]), "etat": "C"}
    alerts = diff(old, new)
    kinds = {a["kind"] for a in alerts}
    assert kinds == {"dirigeants", "etat"}
    d = next(a for a in alerts if a["kind"] == "dirigeants")["detail"]
    assert "arrivée : Luc MARTIN (Président)" in d and "départ : Paul DURAND (Président)" in d
    assert diff({}, new) == []  # première vérification : référence seulement
    assert diff(old, {**old}) == []


def test_bodacc_alerts():
    ann = [{"id": "1", "famille": "collective", "famille_lib": "Procédure collective", "jugement": {"nature": "Jugement d'ouverture de redressement judiciaire"},
            "date": "2026-12-01", "descriptif": "x", "url": "u"},
           {"id": "2", "famille": "modification", "famille_lib": "Modification", "date": "2026-12-02", "descriptif": "y", "url": "v"},
           {"id": "3", "famille": "radiation", "famille_lib": "Radiation", "date": "2026-12-03", "descriptif": "", "url": None}]
    out = bodacc_alerts(ann, {"2"})
    assert [a["kind"] for a in out] == ["procedure", "radiation"]
    assert out[0]["severity"] == "high" and "redressement" in out[0]["title"]
