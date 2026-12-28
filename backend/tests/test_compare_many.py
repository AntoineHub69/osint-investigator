"""Comparaison de 2 à 5 sociétés. Données synthétiques."""
from fastapi.testclient import TestClient

from app.services.compare import compare_many
from tests.test_cross_rules import CONTRACT, Dossier, db  # noqa: F401


def trio(db):  # noqa: F811
    sub = {"role": "sous-traitante", "autre_siren": "000002001", "acheteur_siren": "216300001", "objet": "Éclairage", "montant": 5000, "date": "2025-02-01"}
    a, b, c = (Dossier(db, x) for x in ("A", "B", "C"))
    a.company(1001, "ALPHA", root=True, adresse="5 RUE HAUTE 63000 CLERMONT-FERRAND", decp={"marches": [], "sous_traitances": [sub]})
    b.company(2001, "BETA", root=True, adresse="5 rue Haute 63000 Clermont-Ferrand", decp={"marches": [CONTRACT]})
    c.company(3001, "GAMMA", root=True, adresse="9 RUE BASSE 69001 LYON")
    a.link("DURAND Paul 1970-03", 1001).link("MARTIN Luc ?", 1001)
    b.link("DURAND Paul 1970-03", 2001).link("PETIT Jo 1960-01", 2001)
    c.link("DURAND Paul 1970-03", 4001).link(4001, 3001, "dirigeant_pm", "Présidente").link("MARTIN Luc 1981-01", 3001).link("PETIT Jo 1990-01", 3001)
    for d, n in ((a, 1001), (c, 3001)):
        d.company(9001, "CABINET AUDIT")
        d.link(9001, n, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
    return a, b, c


def test_three_networks_are_superposed(db):  # noqa: F811
    a, b, c = trio(db)
    g = compare_many(db, [a.inv, b.inv, c.inv])
    paul, = g["personnes_communes"]  # Jo PETIT : deux naissances différentes, donc deux personnes
    assert set(paul["presence"]) == {a.inv.id, b.inv.id, c.inv.id}
    assert paul["presence"][a.inv.id]["dirige_la_cible"] and not paul["presence"][c.inv.id]["dirige_la_cible"]
    assert len(paul["presence"][c.inv.id]["chemin"]) == 2
    luc, = g["homonymes_possibles"]
    assert {p["naissance"] for p in luc["presence"].values()} == {"?", "1981-01"}
    spot, = g["adresses_communes"]
    assert set(spot["presence"]) == {a.inv.id, b.inv.id} and spot["cibles"] == 2
    cac, = g["commissaires_communs"]
    assert cac["presence"][a.inv.id]["controle_la_cible"] and not g["societes_communes"]  # le cabinet n'est compté qu'une fois
    pair = {(p["a"], p["b"]): p for p in g["paires"]}
    assert len(pair) == 3 and pair[(a.inv.id, c.inv.id)]["commissaires"] == 1 and pair[(b.inv.id, c.inv.id)]["adresses"] == 0


def test_flows_between_targets(db):  # noqa: F811
    a, b, c = trio(db)
    g = compare_many(db, [a.inv, b.inv, c.inv])
    flow, = g["flux"]
    assert (flow["de"], flow["vers"], flow["montant"], flow["annee"]) == ("BETA", "ALPHA", 5000, "2025")  # le titulaire paie le sous-traitant
    buyer, = g["acheteurs_communs"]
    assert set(buyer["presence"]) == {a.inv.id, b.inv.id}


def test_clients_of_a_shared_auditor_are_not_common_buyers(db):  # noqa: F811
    a, b = Dossier(db, "A"), Dossier(db, "B")
    for d, n in ((a, 1001), (b, 2001)):
        d.company(n, root=True)
        d.company(9001, "CABINET AUDIT", decp={"marches": [CONTRACT]})
        d.link(9001, n, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
    g = compare_many(db, [a.inv, b.inv])
    assert len(g["commissaires_communs"]) == 1 and not g["acheteurs_communs"]


def test_unrelated_networks(db):  # noqa: F811
    a, b = Dossier(db, "A"), Dossier(db, "B")
    a.company(1001, root=True)
    b.company(2001, root=True)
    g = compare_many(db, [a.inv, b.inv])
    assert g["verdict"].startswith("Aucun point commun") and not g["flux"]


def test_route_takes_two_to_five(db):  # noqa: F811
    from app.main import app

    a, b, c = trio(db)
    db.commit()
    ids = [d.inv.id for d in (a, b, c)]
    with TestClient(app) as client:
        assert len(client.get(f"/api/compare?ids={','.join(ids)}").json()["cibles"]) == 3
        assert client.get(f"/api/compare?ids={ids[0]}").status_code == 400
        assert client.get(f"/api/compare?ids={ids[0]},{ids[0]}").status_code == 400
        assert client.get("/api/compare?ids=" + ",".join("abcdef")).status_code == 400
        assert client.get("/api/compare").status_code == 422
        assert "societes_communes" in client.get(f"/api/compare?a={ids[0]}&b={ids[1]}").json()  # ancienne forme conservée
