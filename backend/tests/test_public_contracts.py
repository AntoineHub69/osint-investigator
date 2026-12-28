"""Commande publique : connecteur DECP (réponses réelles enregistrées le 21/12/2026 pour le SIREN 411483654) et
rapprochements marchés / élus / représentants d'intérêts."""
import asyncio
import json
from pathlib import Path

import httpx
import respx

from app.connectors.decp import CURRENT, LEGACY, DecpConnector, where
from app.models import Entity, Investigation, Relation
from app.services.public_contracts import buyer_profile, pick_companies, seat_in_buyer, territory_match
from app.services.redflags import FlagBuilder, _public_body, public_role_flags

FIX = Path(__file__).parent / "fixtures"


def test_where_clause_covers_cotitulaires_and_splits_datasets():
    w = where(CURRENT, "411483654")
    assert 'startswith(titulaire_id_2, "411483654")' in w and 'datenotification >= "2024-01-01"' in w
    w = where(LEGACY, "411483654")
    assert "titulaire_id_1 >= 41148365400000" in w and "titulaire_id_3 < 41148365500000" in w
    assert 'datenotification < "2024-01-01"' in w


def test_decp_connector_real_responses():
    calls = json.loads((FIX / "decp_411483654.json").read_text())

    def handler(request: httpx.Request):
        ds = request.url.path.split("/datasets/")[1].split("/")[0]
        gb = request.url.params.get("group_by")
        kind = "acheteurs" if gb == "acheteur_id" else "stats" if gb else "liste"
        hit = next(c for c in calls if c["jeu"] == ds and c["requete"] == kind)
        return httpx.Response(200, json=hit["reponse"])

    with respx.mock(assert_all_called=False) as router:
        router.get(url__regex=r"https://data\.economie\.gouv\.fr/.*").mock(side_effect=handler)
        res = asyncio.run(DecpConnector().marches("411483654", limit=12))
    d = res.data
    assert d["total"] == 81 and d["jeux"] == {CURRENT: 38, LEGACY: 43}
    assert d["periode"]["debut"] == "2019-03-19" and d["periode"]["fin"] == "2026-12-14"
    # « MARCHE » (ancien format) et « Marché » regroupés
    assert [n["nature"] for n in d["par_nature"]] == ["Marché"] and d["par_nature"][0]["n"] == 81
    assert round(d["montant_total"]) == 4972533
    assert d["tronque"] and len(d["marches"]) == 12
    assert d["marches"][0]["datenotification"] == "2026-12-14" and d["marches"][0]["acheteur_siren"] == "266307461"
    top = d["principaux_acheteurs"][0]
    assert top["siren"] == "266307461" and top["n"] == 14  # CHU de Clermont-Ferrand, sur les deux jeux
    assert top["nom"] == "CHU Clermont-Ferrand"  # nom repris de l'ancien jeu


ANNUAIRE_COMMUNE = {
    "siren": "216301234", "nom_complet": "COMMUNE DE VILLEFICTIVE", "nature_juridique": "7210",
    "siege": {"commune": "63999", "departement": "63", "region": "84", "epci": "246300701"},
    "complements": {"collectivite_territoriale": {"code_insee": "63999", "niveau": "Commune", "elus": [
        {"nom": "DUPONT-MOREL", "prenoms": "Jean-Pierre", "annee_de_naissance": "1970-03", "fonction": "Maire"},
        {"nom": "MARTIN", "prenoms": "Paul", "annee_de_naissance": "1980-01", "fonction": None}]}},
}
ANNUAIRE_CHU = {"siren": "266307461", "nom_complet": "CHU DE VILLEFICTIVE", "nature_juridique": "7364",
                "siege": {"commune": "63999", "departement": "63", "region": "84", "epci": "246300701"}, "complements": {}}


def test_buyer_profile_seat_and_territory():
    commune, chu = buyer_profile(ANNUAIRE_COMMUNE), buyer_profile(ANNUAIRE_CHU)
    assert commune["code_collectivite"] == "63999" and len(commune["elus"]) == 2
    # Même personne : nom composé et prénoms écrits autrement, même mois de naissance
    assert seat_in_buyer({"nom": "DUPONT MOREL", "prenoms": "Jean Pierre Marie", "date_de_naissance": "1970-03"}, commune)
    assert not seat_in_buyer({"nom": "DUPONT MOREL", "prenoms": "Jean", "date_de_naissance": "1971-03"}, commune)
    assert not seat_in_buyer({"nom": "MARTIN", "prenoms": "Paul", "date_de_naissance": None}, commune)  # sans naissance : rien

    maire = {"mandat": "Maire", "code_territoire": "63999"}
    assert territory_match(maire, commune) == "collectivite"
    assert territory_match(maire, chu) == "territoire"
    assert territory_match({"mandat": "Conseiller communautaire", "code_territoire": "246300701"}, chu) == "territoire"
    assert territory_match({"mandat": "Conseiller départemental", "code_territoire": "063"}, chu) == "territoire"
    assert territory_match({"mandat": "Conseiller départemental", "code_territoire": "63"},
                           {**chu, "nature_juridique": "7220"}) == "collectivite"
    assert territory_match({"mandat": "Conseiller régional", "code_territoire": "11"}, chu) is None
    # Lyon : siège codé par arrondissement, mandat par commune
    assert territory_match({"mandat": "Conseiller municipal", "code_territoire": "69123"}, {"commune": "69383"}) == "territoire"


def _person(pid, label, **data):
    return Entity(id=pid, investigation_id="i", kind="person", key=pid, label=label, source_ids=["s"], data=data)


def _company(cid, label, decp=None, **data):
    return Entity(id=cid, investigation_id="i", kind="company", key=cid, label=label, siren=f"{int(cid[1:]):09d}", source_ids=["s"],
                  data={"identite": {"nature_juridique": "5710"}, **({"decp": decp} if decp else {}), **data})


DECP = {"total": 3, "montant_total": 420000, "source_id": "sd",
        "principaux_acheteurs": [{"siren": "216301234", "n": 2, "total": 300000}, {"siren": "266307461", "n": 1, "total": 120000}],
        "marches": [{"acheteur_siren": "216301234", "acheteur_nom": "COMMUNE DE VILLEFICTIVE", "objet": "Voirie", "montant": 200000,
                     "datenotification": "2026-05-01"},
                    {"acheteur_siren": "216301234", "acheteur_nom": "COMMUNE DE VILLEFICTIVE", "objet": "Éclairage", "montant": 100000,
                     "datenotification": "2025-02-01"},
                    {"acheteur_siren": "266307461", "acheteur_nom": "CHU DE VILLEFICTIVE", "objet": "Sols", "montant": 120000,
                     "datenotification": "2024-09-01"}]}


def test_contract_flags_seat_territory_and_lobbying():
    buyers = {"216301234": {**buyer_profile(ANNUAIRE_COMMUNE), "source_id": "sb1"},
              "266307461": {**buyer_profile(ANNUAIRE_CHU), "source_id": "sb2"}}
    # Le maire (liste de l'Annuaire) dirige une société liée, pas la cible : rapprochement sans Répertoire des élus
    maire = _person("p1", "DUPONT-MOREL Jean-Pierre", nom="DUPONT-MOREL", prenoms="Jean-Pierre", date_de_naissance="1970-03")
    # Conseiller départemental (Répertoire national des élus) dirigeant de la cible
    cd = _person("p2", "LEROY Anne", nom="LEROY", prenoms="Anne", date_de_naissance="1975-05",
                 mandats_electifs=[{"mandat": "Conseiller départemental", "territoire": "Puy-de-Dôme", "code_territoire": "63"}])
    root = _company("c1", "BTP LEROY", DECP, hatvp={"denomination": "BTP LEROY", "client_de": "CABINET INFLUENCE",
                                                   "clients_de": ["CABINET INFLUENCE"]})
    root.is_root = True
    root.data["commande_publique"] = {"acheteurs": buyers}
    sci = _company("c2", "TRAVAUX DUPONT", DECP)
    rels = [Relation(source_id="p2", target_id="c1", kind="dirigeant", source_ids=[]),
            Relation(source_id="p1", target_id="c2", kind="dirigeant", source_ids=[])]
    fb = FlagBuilder(Investigation(id="i", query="x"))
    public_role_flags(fb, root, [maire, cd, root, sci], rels)
    got = {(f.code, f.entity_id): f for f in fb.items}

    seat = got[("ELU_ACHETEUR_MARCHES", "c2")]
    assert seat.severity == "high" and "COMMUNE DE VILLEFICTIVE" in seat.description and "sb1" in seat.source_ids
    assert seat.evidence[0]["fonction"] == "Maire" and seat.evidence[0]["nombre_marches"] == 2
    # Le maire n'est pas en plus signalé « sur son territoire » pour la même commune
    assert ("ELU_MARCHES_PUBLICS", "c2") not in got

    terr = got[("ELU_MARCHES_PUBLICS", "c1")]
    assert terr.severity == "medium"  # acheteurs situés dans le département, pas le département lui-même
    assert {e["acheteur_siren"] for e in terr.evidence} == {"216301234", "266307461"}

    lobby = got[("LOBBY_MARCHES_PUBLICS", "c1")]
    assert lobby.severity == "info" and "cliente de représentant(s) d'intérêts" in lobby.description
    assert ("LOBBY_MARCHES_PUBLICS", "c2") not in got


def test_pick_companies_prioritizes_root_and_elected():
    root = _company("c1", "CIBLE")
    other = _company("c2", "AUTRE")
    elue = _company("c3", "ZZZ SOCIETE DE L'ELU")
    mairie = _company("c4", "COMMUNE", identite={"nature_juridique": "7210"})
    elu = _person("p1", "X", mandats_electifs=[{"mandat": "Maire"}])
    rels = [Relation(source_id="p0", target_id="c2", kind="dirigeant"), Relation(source_id="p1", target_id="c3", kind="dirigeant"),
            Relation(source_id="p1", target_id="c4", kind="dirigeant"), Relation(source_id="p1", target_id="c1", kind="dirigeant")]
    for e in (root, other, elue, mairie):
        e.depth = 1
    by_id = {e.id: e for e in (root, other, elue, mairie, elu)}
    picked = pick_companies(root, by_id, rels, 10, _public_body)
    assert [e.id for e in picked] == ["c1", "c3", "c2"]  # la commune (organisme public) est écartée


def test_subcontracts_are_read_and_their_failure_keeps_the_contracts():
    rows = [{"id": "m1", "objet": "Voirie", "acheteur_id": "21630123400011", "titulaire_id_1": "99999999900011", "idsoustraitant": "41148300000012",
             "montantactesoustraitance": "4350.5", "datenotificationactesoustraitance": "2025-02-01"},
            {"id": "m2", "objet": "Toiture", "acheteur_id": "21630123400011", "titulaire_id_1": "41148300000012", "idsoustraitant": "FR123",
             "montantactesoustraitance": None, "datenotificationactesoustraitance": None}]

    def run(status):
        def handler(request: httpx.Request):
            if "idsoustraitant" in request.url.params.get("select", ""):
                return httpx.Response(status, json={"results": [*rows, rows[0]]})
            return httpx.Response(200, json={"total_count": 0, "results": []})

        with respx.mock(assert_all_called=False) as router:
            router.get(url__regex=r"https://data\.economie\.gouv\.fr/.*").mock(side_effect=handler)
            return asyncio.run(DecpConnector().marches("411483000")).data

    got = run(200)["sous_traitances"]
    assert [(s["role"], s["autre_siren"], s["montant"]) for s in got] == [("sous-traitante", "999999999", 4350.5), ("donneuse d'ordre", None, None)]
    from app.db import SessionLocal
    from app.models import HttpCache
    with SessionLocal() as db:
        db.query(HttpCache).delete()
        db.commit()
    assert run(400)["sous_traitances"] is None
