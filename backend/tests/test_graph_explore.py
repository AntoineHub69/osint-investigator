"""Onglet Graphe : nœuds et liens typés, périodes, alertes et sources. Données synthétiques."""
from datetime import date

from fastapi.testclient import TestClient

from app.models import Financial, RedFlag
from app.services.act_facts import extract_facts
from app.services.graph_view import explore
from app.services.ocr import Page
from tests.test_cross_rules import BUYER, CONTRACT, Dossier, db, two_dossiers  # noqa: F401


def edges(g, kind):
    return [e for e in g["edges"] if e["kind"] == kind]


def alert(d, n, code="SCI_MEME_ADRESSE", severity="medium", evidence=()):
    return d.put(RedFlag(investigation_id=d.inv.id, entity_id=d.ents[n].id, code=code, category="x", severity=severity, confidence=0.8,
                         title="Alerte", description="", evidence=list(evidence), source_ids=[]))


def test_every_registry_link_has_its_dated_source(db):  # noqa: F811
    d = Dossier(db)
    d.company(100, "CIBLE", root=True, adresse="5 RUE HAUTE 63000 CLERMONT-FERRAND")
    d.company(200, "AUTRE", adresse="5 rue Haute 63000 Clermont-Ferrand", creation="2015-01-01", fermeture="2019-06-30")
    d.link("DURAND Paul 1970-03", 100).link("DURAND Paul 1970-03", 200).link(100, 200, "participation", "51 % du capital", pourcentage=51)
    db.add(Financial(investigation_id=d.inv.id, entity_id=d.ents[100].id, fiscal_year_end=date(2024, 12, 31), metrics={"chiffre_d_affaires": 1000}))
    db.flush()
    g = explore(db, d.inv)
    assert all(e["sources"][0]["url"].startswith("https://annuaire") and e["sources"][0]["consulte_le"] for e in g["edges"])
    part, = edges(g, "participation")
    # date inconnue : bornée par la vie des deux sociétés, et signalée comme telle
    assert (part["pourcentage"], part["debut"], part["fin"], part["date_connue"]) == (51, 2015, 2019, False)
    assert part["famille"] == "detention" and len(edges(g, "domiciliation")) == 2
    assert next(n for n in g["nodes"] if n["is_root"] if n["kind"] == "company")["ca"] == 1000


def test_alert_colours_the_link_or_creates_it(db):  # noqa: F811
    d = Dossier(db)
    d.company(100, "CIBLE", root=True)
    d.company(300, "SCI MURS")
    d.link(100, 200, "actionnaire", "associé")
    f = alert(d, 100, evidence=[{"siren": "000000200"}, {"siren": "000000300"}])
    info = alert(d, 100, severity="info", evidence=[{"siren": "000000200"}])
    g = explore(db, d.inv)
    known, = edges(g, "actionnaire")
    assert known["alertes"] == [f.id] and known["gravite"] == "medium"
    new, = edges(g, "alerte")
    assert {new["source"], new["target"]} == {d.ents[100].id, d.ents[300].id} and new["alertes"] == [f.id]
    assert info.id not in known["alertes"]


def test_counting_mandates_does_not_redden_each_of_them(db):  # noqa: F811
    d = Dossier(db)
    d.company(100, "CIBLE", root=True)
    d.link("DURAND Paul 1970-03", 100)
    f = alert(d, "DURAND Paul 1970-03", "MULTI_MANDATS", evidence=[{"siren": "000000100"}])
    g = explore(db, d.inv)
    assert edges(g, "dirigeant")[0]["alertes"] == []
    assert next(n for n in g["nodes"] if n["kind"] == "person")["alertes"] == [f.id]


def test_public_buyer_joins_two_companies(db):  # noqa: F811
    d = Dossier(db)
    sub = {"role": "sous-traitante", "acheteur_siren": "216300001", "montant": 5000, "date": "2023-02-01"}
    d.company(100, "TRAVAUX", root=True, commande_publique={"acheteurs": BUYER}, decp={"marches": [{**CONTRACT, "dureemois": 24}]})
    d.company(200, "SECONDE", decp={"marches": [], "sous_traitances": [sub]})
    g = explore(db, d.inv)
    m, = [n for n in g["nodes"] if n["kind"] == "market"]
    assert "COMMUNE FICTIVE" in m["label"] and m["ca"] == 95000
    won, = edges(g, "marche")
    assert (won["montant"], won["debut"], won["fin"], won["famille"]) == (90000, 2025, 2027, "flux") and "Voirie" in won["lignes"][0]
    assert edges(g, "sous_traitance")[0]["debut"] == 2023


def test_public_clients_of_the_auditor_are_left_out(db):  # noqa: F811
    d = Dossier(db)
    d.company(100, "CIBLE", root=True)
    d.company(900, "CABINET AUDIT", decp={"marches": [CONTRACT]})
    d.link(900, 100, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
    assert not edges(explore(db, d.inv), "marche")


def test_namesakes_only_when_births_do_not_settle_it(db):  # noqa: F811
    d = Dossier(db)
    d.company(100, "CIBLE", root=True)
    d.link("DURAND Paul 1970-03", 100).link("DURAND Paul ?", 200).link("MARTIN Luc 1960-01", 100).link("MARTIN Luc 1981-05", 200)
    pair, = edges(explore(db, d.inv), "homonyme")
    assert {pair["source"], pair["target"]} == {d.ents["DURAND Paul 1970-03"].id, d.ents["DURAND Paul ?"].id} and pair["incertain"]


def test_acts_give_page_extract_and_flows(db):  # noqa: F811
    d = Dossier(db)
    paul = {"type": "personne", "nom": "DURAND", "prenoms": "Paul", "label": "Paul DURAND", "naissance": "1970-03"}
    luc = {"type": "personne", "nom": "BLANC", "prenoms": "Luc", "label": "Luc BLANC", "naissance": None}
    sale = {"cedant": paul, "cessionnaire": luc, "nombre": 50, "nature": "part", "prix": 10000, "date": "2021-05-04", "page": 3, "extrait": "cède 50 parts", "statut": "lu"}
    rent = {"code": "loyer", "libelle": "Loyer ou bail cité", "page": 2, "statut": "lu", "extrait": "le loyer annuel versé à la SCI LES MURS BLEUS est de 12 000 euros"}
    unsure = {**rent, "statut": "a_verifier", "extrait": "loyer versé à la société TIERCE"}
    doc = {"document_id": "d1", "document": "Cession", "date_document": "2021-06-01", "pdf": "/api/x/pdf",
           "faits": {"cessions": [sale], "mentions": [rent, unsure]}}
    d.company(100, "CIBLE", root=True, lecture_actes={"societes": [{"siren": "000000100", "documents": [doc]}]})
    d.company(300, "SCI LES MURS BLEUS")
    d.company(400, "TIERCE")
    d.link("DURAND Paul 1970-03", 100).link("BLANC Luc 1980-02", 100)
    g = explore(db, d.inv)
    flow, = edges(g, "cession")
    assert (flow["source"], flow["target"]) == (d.ents["BLANC Luc 1980-02"].id, d.ents["DURAND Paul 1970-03"].id)  # l'acquéreur paie
    assert flow["montant"] == 10000 and flow["debut"] == 2021
    assert flow["sources"][0]["pdf"] == "/api/x/pdf#page=3" and flow["sources"][0]["extrait"] == "cède 50 parts"
    paid, = edges(g, "loyer")
    assert paid["target"] == d.ents[300].id and "à vérifier" in paid["role"]
    assert [n["kind"] for n in g["nodes"]].count("act") == 1 and len(edges(g, "cite_dans")) == 3


def test_rent_is_read_in_acts():
    text = "CONVENTIONS REGLEMENTEES. La société verse à la SCI LES MURS BLEUS un loyer annuel de 12 000 euros. Autre sujet."
    m = [x for x in extract_facts([Page.native(1, text)], None)["mentions"] if x["code"] == "loyer"]
    assert m and "MURS BLEUS" in m[0]["extrait"]


def test_other_dossier_appears_with_its_own_source(db):  # noqa: F811
    a, b = two_dossiers(db)
    b.inv.risk_score = 42
    b.flags()
    a.flags()
    db.commit()
    from app.main import app

    # Sans « with » : le démarrage réindexerait les dossiers laissés par les autres tests, qui partagent ces personnes fictives
    client = TestClient(app)
    g = client.get(f"/api/investigations/{a.inv.id}/graph/explore").json()
    assert client.get("/api/investigations/inconnu/graph/explore").status_code == 404
    other, = [n for n in g["nodes"] if n.get("dossier")]
    assert other["dossier"] == b.inv.id and other["label"] == "CIBLE B" and other["score"] == b.inv.risk_score and g["autres_dossiers"] == 1
    link, = [e for e in edges(g, "dirigeant") if e["target"] == other["id"]]
    assert link["dossier"] == b.inv.id and link["sources"][0]["url"].startswith("https://annuaire")
    assert [e["target"] for e in edges(g, "alerte")] == [other["id"]]  # le pont lui-même est signalé


def test_empty_dossier(db):  # noqa: F811
    d = Dossier(db)
    g = explore(db, d.inv)
    assert g["nodes"] == [] and g["racine"] is None and g["annees"] is None
