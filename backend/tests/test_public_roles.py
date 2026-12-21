"""Élus (Répertoire national des élus) et représentants d'intérêts (HATVP) : lecture des fichiers et règles.
Fichiers synthétiques au format des fichiers publiés (en-têtes réels)."""
import csv
import io

from app.models import Entity, Investigation, Relation
from app.services import referentials as refs
from app.services.redflags import FlagBuilder, public_role_flags

MAIRES = ("Code du département;Libellé du département;Code de la collectivité à statut particulier;Libellé de la collectivité à statut particulier;"
          "Code de la commune;Libellé de la commune;Nom de l'élu;Prénom de l'élu;Code sexe;Date de naissance;"
          "Code de la catégorie socio-professionnelle;Libellé de la catégorie socio-professionnelle;Date de début du mandat;Date de début de la fonction\n"
          "69;Rhône;;;69999;Villefictive;DUPONT-MOREL;Jean-Pierre;M;1970-03-12;23;Chef d'entreprise;2026-03-15;2026-03-22\n")
CM = ("Code du département;Libellé du département;Code de la collectivité à statut particulier;Libellé de la collectivité à statut particulier;"
      "Code de la commune;Libellé de la commune;Nom de l'élu;Prénom de l'élu;Code sexe;Date de naissance;Code de la catégorie socio-professionnelle;"
      "Libellé de la catégorie socio-professionnelle;Date de début du mandat;Libellé de la fonction;Date de début de la fonction;Code nationalité\n"
      "69;Rhône;;;69999;Villefictive;MARTIN;Paul;M;1980-01-01;37;Cadre;2026-03-15;;;FR\n"
      "69;Rhône;;;69999;Villefictive;DURAND;Lise;F;1975-05-05;37;Cadre;2026-03-15;1er adjoint;2026-03-22;FR\n")


def test_parse_elus_and_match_key(tmp_path):
    p = tmp_path / "elus-maire-mai.csv"
    p.write_text(MAIRES, encoding="utf-8")
    spec = refs.elus_file_spec("https://x/elus-maire-mai.csv")
    rows = list(refs.parse_elus_csv(str(p), *spec))
    assert rows[0]["mandat"] == "Maire" and rows[0]["territoire"] == "Villefictive"
    # « DUPONT MOREL Jean Pierre » au RNE, né en mars 1970 : même clé
    assert rows[0]["match_key"] == refs.person_match_key("DUPONT MOREL", "Jean Pierre Marie", "1970-03")

    p = tmp_path / "elus-conseiller-municipal-cm.csv"
    p.write_text(CM, encoding="utf-8")
    rows = list(refs.parse_elus_csv(str(p), *refs.elus_file_spec(p.name), only_with_function=True))
    assert [r["nom"] for r in rows] == ["DURAND"] and rows[0]["fonction"] == "1er adjoint"


def test_parse_hatvp_fused_rows():
    head = ("representants_id,denomination,identifiant_national,type_identifiant_national,label_categorie_organisation,"
            "denomination_client,identifiant_national_client,type_identifiant_national_client,"
            "fonction_dirigeant,nom_dirigeant,prenom_dirigeant,fonction_collaborateur,nom_collaborateur,prenom_collaborateur\n")
    body = ("7,CABINET INFLUENCE,552100554,SIREN,Société de conseil,CLIENTE SA,732829320,SIREN,Président,LEROY,Anne,Consultant,PETIT,Marc\n"
            "7,CABINET INFLUENCE,552100554,SIREN,Société de conseil,AUTRE CLIENT,,,Président,LEROY,Anne,Directeur,ROUX,Eva\n")
    orgs, people = refs.parse_hatvp_rows(csv.DictReader(io.StringIO(head + body)))
    own = [o for o in orgs if not o["client_de"]]
    assert len(own) == 1 and own[0]["siren"] == "552100554"
    assert {o["denomination"] for o in orgs if o["client_de"]} == {"CLIENTE SA", "AUTRE CLIENT"}
    assert sorted((p["role"], p["nom"]) for p in people) == [("collaborateur", "PETIT"), ("collaborateur", "ROUX"), ("dirigeant", "LEROY")]


def test_hatvp_reader_semicolon_file_from_hatvp_site(tmp_path):
    """Le zip du site de la HATVP est séparé par « ; » (la copie data.gouv.fr par « , ») et contient des
    champs multilignes et très longs : les deux doivent être lus."""
    import zipfile

    head = ("representants_id;adresse;denomination;identifiant_national;type_identifiant_national;label_categorie_organisation;"
            "denomination_client;identifiant_national_client;type_identifiant_national_client;"
            "fonction_dirigeant;nom_dirigeant;prenom_dirigeant;fonction_collaborateur;nom_collaborateur;prenom_collaborateur\n")
    long_text = "x" * 200_000
    body = (f'0;"SUNROCK\n1 AVENUE D\'ISLANDE {long_text}";SUNROCK;497632109;SIREN;Société commerciale;;;;Gérant;DRUON;Damien;;;\n'
            '1;"2 rue de Paris";CABINET, CONSEIL;552100554;SIREN;Société de conseil;CLIENTE SA;732829320;SIREN;Président;LEROY;Anne;;;\n')
    z = tmp_path / "Vues_Fusionnees.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Vues_Fusionnees/1_informations_generales.csv", "\ufeff" + head + body)
    with refs._open_hatvp_csv(str(z)) as f:
        orgs, people = refs.parse_hatvp_rows(refs.hatvp_reader(f))
    assert {o["siren"] for o in orgs if not o["client_de"]} == {"497632109", "552100554"}
    assert [o["denomination"] for o in orgs if o["client_de"]] == ["CLIENTE SA"]
    assert {p["nom"] for p in people} == {"DRUON", "LEROY"}

    gz = tmp_path / "copie.csv.gz"
    import gzip
    with gzip.open(gz, "wt", encoding="utf-8") as g:
        g.write(",representants_id,denomination,identifiant_national,type_identifiant_national\n0,7,CABINET,552100554,SIREN\n")
    with refs._open_hatvp_csv(str(gz)) as f:
        orgs, _ = refs.parse_hatvp_rows(refs.hatvp_reader(f))
    assert orgs[0]["siren"] == "552100554"


def _person(pid, label, **data):
    return Entity(id=pid, investigation_id="i", kind="person", key=pid, label=label, source_ids=["s"], data=data)


def test_flags_elected_director_public_contracts_and_lobbyist_partner():
    mandat = [{"mandat": "Maire", "fonction": "Maire", "territoire": "Villefictive", "debut_mandat": "2026-03-15", "date_naissance": "1970-03-12"}]
    elu = _person("p1", "DUPONT Jean", mandats_electifs=mandat)
    lobby = _person("p2", "LEROY Anne", hatvp_personnes=[{"role": "dirigeant", "organisation": "CABINET INFLUENCE"}])
    root = Entity(id="c1", investigation_id="i", kind="company", key="c1", label="BTP DUPONT", is_root=True, source_ids=["s"],
                  data={"identite": {"nature_juridique": "5710"},
                        "decp": {"marches": [{"acheteur_nom": "COMMUNE DE VILLEFICTIVE", "objet": "Voirie", "montant": 90000}]}})
    sci = Entity(id="c2", investigation_id="i", kind="company", key="c2", label="SCI DU PARC", source_ids=["s"], data={})
    rels = [Relation(source_id="p1", target_id="c1", kind="dirigeant", source_ids=[]),
            Relation(source_id="p1", target_id="c2", kind="dirigeant", source_ids=[]),
            Relation(source_id="p2", target_id="c2", kind="dirigeant", source_ids=[])]
    fb = FlagBuilder(Investigation(id="i", query="x"))
    public_role_flags(fb, root, [elu, lobby, root, sci], rels)
    got = {(f.code, f.entity_id): f.severity for f in fb.items}
    assert got[("ELU_DIRIGEANT", "p1")] == "medium"
    assert got[("ELU_MARCHES_PUBLICS", "c1")] == "high"
    assert got[("ELU_ET_LOBBYISTE_ASSOCIES", "c2")] == "medium"  # lobbyiste rapproché sur son seul nom

    # Société inscrite à la HATVP (SIREN) co-dirigeante de la SCI : rapprochement certain
    cabinet = Entity(id="c3", investigation_id="i", kind="company", key="c3", label="CABINET INFLUENCE", source_ids=["s"],
                     data={"hatvp": {"denomination": "CABINET INFLUENCE", "client_de": None}})
    fb = FlagBuilder(Investigation(id="i", query="x"))
    public_role_flags(fb, root, [elu, root, sci, cabinet], rels[:2] + [Relation(source_id="c3", target_id="c2", kind="dirigeant_pm", source_ids=[])])
    assert {(f.code, f.entity_id): f.severity for f in fb.items}[("ELU_ET_LOBBYISTE_ASSOCIES", "c2")] == "high"


def test_elected_of_public_body_only_is_info():
    elu = _person("p1", "DUPONT Jean", mandats_electifs=[{"mandat": "Maire", "territoire": "X"}])
    oph = Entity(id="c1", investigation_id="i", kind="company", key="c1", label="OPH DE X", source_ids=["s"],
                 data={"identite": {"nature_juridique": "4140"}})
    fb = FlagBuilder(Investigation(id="i", query="x"))
    public_role_flags(fb, None, [elu, oph], [Relation(source_id="p1", target_id="c1", kind="dirigeant", source_ids=[])])
    assert [(f.code, f.severity) for f in fb.items] == [("ELU_DIRIGEANT", "info")]


def test_screen_against_loaded_referentials():
    from datetime import datetime, timezone

    from app.db import SessionLocal, init_db
    from app.models import Document, Elected, Lobbyist
    from app.services import public_roles

    init_db()
    db = SessionLocal()
    inv = Investigation(title="t", query="t")
    db.add(inv)
    db.flush()
    elu = Entity(investigation_id=inv.id, kind="person", key="pk", label="DUPONT Jean", depth=1, source_ids=[],
                 data={"nom": "DUPONT", "prenoms": "Jean Paul", "date_de_naissance": "1970-03"})
    soc = Entity(investigation_id=inv.id, kind="company", key="ck", label="CABINET", siren="552100554", depth=0, is_root=True, source_ids=[], data={})
    db.add_all([elu, soc,
                Elected(match_key=refs.person_match_key("DUPONT", "Jean", "1970-03-12"), nom="DUPONT", prenom="Jean",
                        date_naissance="1970-03-12", mandat="Maire", territoire="Villefictive"),
                Lobbyist(siren="552100554", name_key="cabinet", denomination="CABINET", hatvp_id="7")])
    for name in ("elus", "hatvp"):
        r = refs.status(db, name)
        r.status, r.rows, r.loaded_at = "ok", 1, datetime.now(timezone.utc)
    db.commit()

    class Engine:
        def __init__(self):
            self.db, self.inv, self.entities, self.lines = db, inv, {"a": elu, "b": soc}, []

        def record(self, res):
            return "src1"

        def logline(self, msg, level="info"):
            self.lines.append(msg)

    eng = Engine()
    out = public_roles.screen(eng, soc)
    assert out["elus"] == 1 and out["lobbyistes"] == 1
    assert elu.data["mandats_electifs"][0]["territoire"] == "Villefictive" and soc.data["hatvp"]["denomination"] == "CABINET"
    kinds = sorted(d.kind for d in db.query(Document).filter(Document.investigation_id == inv.id))
    assert kinds == ["lobbying", "mandat_public"]
    public_roles.log_summary(eng, out)
    assert len(eng.lines) == 2
    db.close()
