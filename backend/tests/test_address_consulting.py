"""Adresses partagées (dirigeants communs, domiciliataire), sociétés de conseil unipersonnelles et activité
réelle des sociétés d'une personne. Données synthétiques."""
from datetime import date

from app.models import Entity, Investigation, Relation
from app.services.investigation import address_director_links
from app.services.person import activity_profile
from app.services.redflags import FlagBuilder, address_flags, consulting_flags, near_election

ROOT_DIRIGEANTS = [
    {"type_dirigeant": "personne physique", "nom": "DUPONT", "prenoms": "Jean Pierre", "date_de_naissance": "1970-03", "qualite": "Président"},
    {"type_dirigeant": "personne morale", "siren": "111111111", "denomination": "HOLDING D", "qualite": "Associé"},
    {"type_dirigeant": "personne morale", "siren": "999999999", "denomination": "GRAND CABINET", "qualite": "Commissaire aux comptes titulaire"},
]


def test_address_links_common_director_family_and_cac_ignored():
    neighbours = [
        {"siren": "A", "nom_complet": "SCI A", "dirigeants": [{"type_dirigeant": "personne physique", "nom": "Dupont", "prenoms": "Jean", "date_de_naissance": "1970-03"}]},
        {"siren": "B", "nom_complet": "SCI B", "dirigeants": [{"type_dirigeant": "personne physique", "nom": "DUPONT", "prenoms": "Marie"}]},
        {"siren": "C", "nom_complet": "C SAS", "dirigeants": [{"type_dirigeant": "personne morale", "siren": "111111111", "denomination": "HOLDING D"}]},
        {"siren": "D", "nom_complet": "D SAS", "dirigeants": [{"type_dirigeant": "personne morale", "siren": "999999999", "qualite": "Commissaire aux comptes titulaire"}]},
        {"siren": "E", "nom_complet": "E SAS", "dirigeants": [{"type_dirigeant": "personne physique", "nom": "DUPONT", "prenoms": "Jean", "date_de_naissance": "1985-01"}]},
    ]
    links = {l["siren"]: l for l in address_director_links(ROOT_DIRIGEANTS, neighbours)}
    assert links["A"]["motif"] == "dirigeant_commun" and links["C"]["motif"] == "dirigeant_commun"
    assert links["B"]["motif"] == "meme_nom"
    assert links["E"]["motif"] == "meme_nom"  # même nom et prénom mais né à une autre date : homonyme, pas la même personne
    assert "D" not in links


def test_address_flags_domiciliation_vs_unexplained_cluster():
    inv = Investigation(id="i", query="x")
    dom = Entity(id="r", investigation_id="i", kind="company", key="k", label="CIBLE", is_root=True, source_ids=["s"], data={
        "adresse_partagee": {"adresse": "1 RUE X", "nombre_societes": 900, "centre_de_domiciliation": True,
                             "domiciliataire": [{"siren": "123", "nom": "DOMICILIA"}], "liens_dirigeants": []}})
    fb = FlagBuilder(inv)
    address_flags(fb, dom, [])
    assert [(f.code, f.severity) for f in fb.items] == [("ADRESSE_DOMICILIATION", "low")]

    cluster = Entity(id="r2", investigation_id="i", kind="company", key="k2", label="CIBLE", is_root=True, source_ids=["s"], data={
        "adresse_partagee": {"adresse": "2 RUE Y", "nombre_societes": 6, "centre_de_domiciliation": False,
                             "liens_dirigeants": [{"siren": "A", "nom": "SCI A", "motif": "dirigeant_commun", "personnes": ["DUPONT Jean"]}]}})
    fb = FlagBuilder(inv)
    address_flags(fb, cluster, [])
    got = {f.code: f.severity for f in fb.items}
    assert got == {"ADRESSE_DOMICILIATION": "medium", "ADRESSE_COMMUNE_DIRIGEANTS": "medium"}


def test_near_election():
    assert near_election(date(2022, 2, 1))["scrutin"] == "présidentielle"
    assert near_election(date(2022, 2, 1))["ecart_mois"] < 0
    assert near_election(date(2018, 9, 1)) is None


def test_consulting_rule_network_only():
    inv = Investigation(id="i", query="x")
    prof = {"nature_juridique": "5720", "activite_principale": "70.22Z", "tranche_effectif_salarie": "NN",
            "date_creation": "2022-01-10", "finances": {"annee": 2023, "ca": 420_000, "resultat_net": 300_000}}
    linked = Entity(id="c1", investigation_id="i", kind="company", key="c1", label="CONSEIL X", source_ids=["s"], data={"profil_mandat": prof})
    neighbour = Entity(id="c2", investigation_id="i", kind="company", key="c2", label="VOISIN", source_ids=["s"], data={"profil_mandat": prof})
    person = Entity(id="p", investigation_id="i", kind="person", key="p", label="DUPONT Jean", is_root=True)
    rels = [Relation(source_id="p", target_id="c1", kind="dirigeant", source_ids=[]),
            Relation(source_id="p", target_id="c2", kind="adresse_partagee", source_ids=[])]
    fb = FlagBuilder(inv)
    consulting_flags(fb, [person, linked, neighbour], rels)
    assert [(f.entity_id, f.code, f.severity) for f in fb.items] == [("c1", "CONSEIL_UNIPERSONNEL", "medium")]
    assert fb.items[0].evidence[0]["scrutin_proche"]["scrutin"] == "présidentielle"


def test_activity_profile_empty_shell():
    p = activity_profile({"finances_resume": {"2022": {"ca": 5000}, "2023": {"ca": 0, "resultat_net": -1200}}},
                         {"tranche_effectif_salarie": "NN", "etat_administratif": "A", "activite_principale": "70.22Z"})
    assert p["chiffre_affaires"] == 0 and p["annee_comptes"] == 2023 and p["sans_activite_apparente"]
    assert not activity_profile({}, {"tranche_effectif_salarie": "NN", "etat_administratif": "A"})["sans_activite_apparente"]
