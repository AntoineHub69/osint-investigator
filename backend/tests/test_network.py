"""Chaînes de contrôle (holdings), adresses de siège partagées et postes des comptes du rapport."""
from types import SimpleNamespace as NS

from app.services.network import control_chains, graph_extras, shared_domiciliations
from app.services.report import accounts_table, graph_svg


def company(i, label, siren, root=False, depth=1, adresse=None, naf="70.10Z"):
    data = {"identite": {"activite_principale": naf, "etat_administratif": "A"}}
    if adresse:
        data["siege"] = {"adresse": adresse}
    return NS(id=i, kind="company", label=label, siren=siren, is_root=root, depth=depth, data=data, risk_score=0)


def person(i, label):
    return NS(id=i, kind="person", label=label, siren=None, is_root=False, depth=1, data={}, risk_score=0)


def rel(s, t, kind, role=""):
    return NS(source_id=s, target_id=t, kind=kind, role=role, source_ids=[])


ADDR = "12 RUE DE LA PAIX 75002 PARIS"


def network():
    ents = [
        company("c0", "CIBLE SAS", "100000001", root=True, depth=0, adresse=ADDR),
        company("h1", "HOLDING UN", "100000002", adresse="BUREAU 3 12 rue de la Paix 75002 Paris"),
        company("h2", "HOLDING DEUX", "100000003", depth=2, adresse="5 avenue Foch 69006 Lyon"),
        company("h3", "HOLDING TROIS", "100000004", depth=3),
        company("f1", "FILIALE", "100000005", depth=1, adresse=ADDR),
        company("v1", "VOISINE", "100000006", depth=1, adresse=ADDR),
        person("p1", "DUPONT Jean"),
    ]
    rels = [
        rel("h1", "c0", "dirigeant_pm", "Président"),
        rel("h2", "h1", "dirigeant_pm", "Président"),
        rel("h3", "h2", "dirigeant_pm", "Président"),
        rel("p1", "h3", "dirigeant", "Gérant"),
        rel("p1", "f1", "dirigeant", "Gérant"),
        rel("p1", "h1", "dirigeant", "Directeur général"),
        rel("c0", "f1", "participation", "Citée dans les comptes 2023"),
        rel("c0", "v1", "adresse_partagee", ADDR),
    ]
    return ents, rels


def test_holding_chain_goes_up_several_levels():
    ents, rels = network()
    ch = control_chains(ents, rels)
    assert ch["niveaux_amont"] == 3
    top = ch["amont"][0]
    assert [e["label"] for e in top["etapes"]] == ["HOLDING UN", "HOLDING DEUX", "HOLDING TROIS"]
    assert top["personnes_tete"][0]["label"] == "DUPONT Jean"
    assert ch["niveaux"]["h3"] == 3 and ch["niveaux"]["f1"] == -1
    assert ch["aval"][0]["etapes"][0]["label"] == "FILIALE"
    assert ch["personnes_en_tete"][0]["holdings"] == ["HOLDING TROIS"]


def test_control_loop_is_reported_not_followed():
    ents, rels = network()
    rels.append(rel("c0", "h3", "dirigeant_pm", "Président"))  # boucle : la cible préside sa holding de tête
    ch = control_chains(ents, rels)
    assert any(c["boucle"] for c in ch["amont"])


def test_shared_domiciliation_in_network_only():
    ents, rels = network()
    doms = shared_domiciliations(ents, rels)
    assert len(doms) == 1
    g = doms[0]
    labels = {s["label"] for s in g["societes"]}
    # « bureau 3 » placé avant le numéro est ignoré ; la voisine d'adresse hors réseau n'est pas comptée
    assert labels == {"CIBLE SAS", "HOLDING UN", "FILIALE"}
    assert g["cible"] is True
    assert g["dirigeants_communs"][0]["label"] == "DUPONT Jean"


def test_graph_extras_and_svg_add_address_node():
    ents, rels = network()
    extras = graph_extras(ents, rels)
    assert extras["nodes"][0]["kind"] == "address"
    assert len(extras["edges"]) == 3
    svg = graph_svg(ents, rels, domiciliations=extras["domiciliations"])
    assert "<polygon" in svg and "HOLDING TROIS" in svg


def test_accounts_table_rows_and_distribution():
    saisis = [
        {"date_cloture": "2022-12-31", "type_bilan": "C", "duree_mois": 12,
         "postes": {"chiffre_affaires": 1000, "resultat_net": 100, "capitaux_propres": 500, "dettes_fiscales_sociales": 50}},
        {"date_cloture": "2023-12-31", "type_bilan": "C", "duree_mois": 12, "confidentialite": "Publication simplifiée",
         "postes": {"chiffre_affaires": 1200, "resultat_net": 150, "capitaux_propres": 550, "charges_exceptionnelles": 30,
                    "dettes_fiscales_sociales": 60}},
    ]
    t = accounts_table(saisis)
    by_key = {r["cle"]: r["valeurs"] for r in t["lignes"]}
    assert by_key["distribution_estimee"] == [None, 100]
    assert by_key["charges_exceptionnelles"] == [None, 30]
    assert "subventions_exploitation" not in by_key
    assert t["confidentialites"][0]["exercice"] == "2023-12-31"
    assert accounts_table([]) is None
