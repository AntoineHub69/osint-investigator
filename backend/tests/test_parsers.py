from datetime import date

from app.connectors.bodacc import parse_administration, parse_announcement
from app.services.normalize import address_signature, parse_bodacc_person, person_key
from app.services.qualify import homonym_risk, qualify_text


def test_parse_administration_cuts_prose():
    roles = parse_administration(
        "Administrateur : Saucier Guylaine modification du Commissaire aux comptes titulaire MAZARS ; "
        "Président : DUPONT Jean, Paul ; Commissaire aux comptes titulaire : ERNST & YOUNG AUDIT"
    )
    assert roles[0] == {"role": "Administrateur", "nom": "Saucier Guylaine"}
    assert roles[1]["nom"] == "DUPONT Jean, Paul"
    assert roles[2]["role"].startswith("Commissaire")


def test_parse_bodacc_person():
    assert parse_bodacc_person("RODRIGUES DA FONSECA Romain, Jonathan") == ("RODRIGUES DA FONSECA", "Romain Jonathan")
    assert parse_bodacc_person("ERNST & YOUNG AUDIT") is None
    assert parse_bodacc_person("Saucier Guylaine") is None
    assert parse_bodacc_person("représenté par Laurent Adresse : 27 bis Edouard Devaux 62500 Saint-Omer MIQUEL") is None


def test_person_key_normalizes_accents_and_case():
    assert person_key("Dupré", "Élodie Marie", "1980-05") == person_key("DUPRE", "ELODIE", "1980-05-12")


def test_address_signature():
    assert address_signature("59-61 RUE LA FAYETTE 75009 PARIS") == address_signature("59-61 rue La Fayette 75009 Paris")


def test_qualification_never_converts_press_into_conviction():
    q = qualify_text("Le dirigeant condamné pour fraude fiscale")
    assert q["qualification"] == "mention_mediatique"
    assert "fraude" in q["keywords"]


def test_homonym_risk():
    assert homonym_risk("ACME", "ACME SAS à Lyon (SIREN 123456789)", ["123456789"]) == "faible"
    assert homonym_risk("ACME", "ACME rachète", []) == "moyen"
    assert homonym_risk("ACME", "autre chose", []) == "eleve"


def test_parse_real_bodacc_record(real_bodacc):
    parsed = [parse_announcement(r) for r in real_bodacc["results"]]
    assert all(p["id"] and p["famille"] for p in parsed)
    dpc = [p for p in parsed if p["famille"] == "dpc"]
    assert dpc and dpc[0]["date_cloture_comptes"]
    assert date.fromisoformat(parsed[0]["date"])
