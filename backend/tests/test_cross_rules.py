"""Index global et règles inter-dossiers. Données synthétiques, aucune société réelle."""
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from app.db import SessionLocal, init_db
from app.models import ActCitation, Entity, Event, IndexLink, IndexNode, Investigation, RedFlag, Relation, SourceRecord
from app.services.cross_rules import CODES, RULES_CROSS, neighbours, refresh
from app.services.global_index import World, address_key, backfill, identified
from app.services.legal import RULE_LEGAL
from app.services.redflags import RULES_DOC, detect_red_flags

TODAY = date(2026, 12, 28)


@pytest.fixture
def db():
    init_db()
    with SessionLocal() as s:
        for m in (IndexLink, IndexNode, ActCitation):
            s.execute(delete(m))
        s.commit()
        yield s


class Dossier:
    """Dossier en base. Les sociétés sont désignées par leur SIREN, les personnes par « NOM Prénom AAAA-MM »."""

    def __init__(self, db, title="t"):
        self.db = db
        self.inv = self.put(Investigation(title=title, query="x", status="done", options={}, log=[]))
        self.src = self.put(SourceRecord(investigation_id=self.inv.id, connector="annuaire", source_name="Annuaire",
                                         url="https://recherche-entreprises.api.gouv.fr/x", public_url="https://annuaire-entreprises.data.gouv.fr/x"))
        self.ents = {}

    def put(self, obj):
        self.db.add(obj)
        self.db.flush()
        return obj

    def company(self, n, label=None, root=False, naf="43.99C", nj="5710", adresse=None, creation="2010-01-01", fermeture=None, depth=0, **data):
        siren = f"{n:09d}"
        e = self.ents[n] = self.put(Entity(
            investigation_id=self.inv.id, kind="company", key=f"company:{siren}", siren=siren, label=label or f"SOCIETE {n}", is_root=root,
            depth=0 if root else 1, source_ids=[self.src.id], data={
                "identite": {"activite_principale": naf, "nature_juridique": nj, "date_creation": creation, "date_fermeture": fermeture,
                             "etat_administratif": "C" if fermeture else "A"}, **({"siege": {"adresse": adresse}} if adresse else {}), **data}))
        return e

    def person(self, name, **data):
        nom, prenom, birth = name.split()
        b = None if birth == "?" else birth
        e = self.ents[name] = self.put(Entity(investigation_id=self.inv.id, kind="person", key=f"person:{nom}|{prenom.upper()}|{birth}",
                                              label=f"{prenom} {nom}", source_ids=[self.src.id],
                                              data={"nom": nom, "prenoms": prenom, "date_de_naissance": b, **data}))
        return e

    def link(self, a, b, kind="dirigeant", role="Président", **data):
        for x in (a, b):
            if x not in self.ents:
                self.company(x) if isinstance(x, int) else self.person(x)
        self.put(Relation(investigation_id=self.inv.id, source_id=self.ents[a].id, target_id=self.ents[b].id, kind=kind, role=role,
                          data=data, source_ids=[self.src.id]))
        return self

    def failure(self, n, day):
        self.put(Event(investigation_id=self.inv.id, entity_id=self.ents[n].id, date=date.fromisoformat(day), category="bodacc_collective", title="Liquidation"))

    def flags(self, code=None):
        out = detect_red_flags(self.db, self.inv, today=TODAY)
        root = next(e for e in self.ents.values() if e.is_root)
        assert not root.data["controles_legaux"]["non_evalues"]
        return [f for f in out if (f.code == code if code else f.code in CODES)]


def test_rules_are_documented_and_cite_texts():
    assert set(CODES) <= set(RULES_DOC) and set(CODES) <= set(RULE_LEGAL)


def test_keys_only_join_what_is_identified():
    assert identified("company:1") and identified("person:A|B|1970-01") and not identified("person:A|B|?")
    assert address_key("12 RUE DES LILAS 63000 CLERMONT") == address_key("Bureau 3, 12 rue des Lilas 63000 Clermont")
    assert address_key("63000 CLERMONT-FERRAND") is None and address_key(None) is None and address_key("[NON-DIFFUSIBLE]") is None


# ------------------------------------------------------------------ ponts
def two_dossiers(db, name="DURAND Paul 1970-03", **other):
    b = Dossier(db, "Dossier B")
    b.company(200, "CIBLE B", root=True, **other)
    b.link(name, 200)
    a = Dossier(db, "Dossier A")
    a.company(100, "CIBLE A", root=True)
    a.link(name, 100)
    return a, b


def test_bridge_between_two_dossiers(db):
    a, b = two_dossiers(db)
    b.flags()
    f, = a.flags("PONT_ENTRE_DOSSIERS")
    assert f.severity == "low" and "Paul DURAND relie CIBLE A à CIBLE B" in f.description
    assert f.evidence[0]["dossier_lie"] == b.inv.id
    assert all(e["source"].startswith("https://annuaire") and e["consulte_le"] for e in f.evidence[1:])
    root = next(e for e in a.ents.values() if e.is_root)
    assert root.data["ponts_dossiers"][0]["cible"] == "CIBLE B"


def test_namesakes_without_birth_never_bridge(db):
    a, b = two_dossiers(db, "DURAND Paul ?")
    b.flags()
    assert not a.flags()


def test_no_bridge_when_the_other_target_is_already_visible(db):
    a, b = two_dossiers(db)
    a.link("DURAND Paul 1970-03", 200)
    b.flags()
    assert not a.flags("PONT_ENTRE_DOSSIERS")


def test_shared_auditor_or_public_body_is_not_a_bridge(db):
    b = Dossier(db)
    b.company(200, root=True)
    a = Dossier(db)
    a.company(100, root=True)
    for d, n in ((b, 200), (a, 100)):
        d.company(900, "CABINET AUDIT")
        d.link(900, n, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
        d.company(901, "COMMUNE DE X", nj="7210")
        d.link(901, n, "actionnaire", "associé")
        d.link("CACTUS Jean 1960-01", n, "dirigeant", "Commissaire aux comptes suppléant")
    b.flags()
    assert not a.flags()


def test_older_dossier_is_updated_then_cleaned_on_deletion(db):
    from app.main import app

    a, b = two_dossiers(db)
    assert not a.flags()  # B n'est pas encore indexé
    b.flags("PONT_ENTRE_DOSSIERS")
    ida, idb = a.inv.id, b.inv.id
    assert neighbours(db, idb) == [ida]
    score = a.inv.risk_score
    assert refresh(db, [ida]) == 1 and refresh(db, [ida]) == 0  # sans changement, rien n'est réécrit
    assert db.get(Investigation, ida).risk_score > score
    db.commit()
    assert TestClient(app).delete(f"/api/investigations/{idb}").status_code == 204
    db.expire_all()
    assert not db.scalar(select(func.count()).select_from(IndexNode).where(IndexNode.investigation_id == idb))
    assert not list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == ida, RedFlag.code.in_(CODES))))


def test_backfill_indexes_older_dossiers_once(db):
    a, _ = two_dossiers(db)
    db.commit()
    assert backfill(db) >= 2 and backfill(db) == 0
    assert db.scalar(select(func.count()).select_from(IndexNode).where(IndexNode.investigation_id == a.inv.id)) == 2


# ------------------------------------------------------------------ SCI
def test_property_company_of_one_dossier_housing_another_target(db):
    b = Dossier(db)
    b.company(200, "LOCATAIRE", root=True, adresse="5 RUE HAUTE 63000 CLERMONT-FERRAND")
    b.link("BLANC Luc 1980-02", 200)
    a = Dossier(db)
    a.company(100, "CIBLE A", root=True, adresse="1 RUE BASSE 69001 LYON")
    a.company(300, "SCI MURS", naf="68.20B", nj="6540", adresse="5 rue Haute 63000 Clermont-Ferrand")
    a.link("DURAND Paul 1970-03", 100).link("DURAND Paul 1970-03", 300, role="Gérant")
    b.flags()
    f, = a.flags("SCI_LIEE_AUTRE_DOSSIER")
    assert "LOCATAIRE" in f.title and "Aucun loyer n'est publié" in f.description
    f, = b.flags("SCI_LIEE_AUTRE_DOSSIER")  # et dans l'autre sens
    assert "Ce lien vient d'un autre dossier" in f.description


# ------------------------------------------------------------------ boucles
def test_circular_ownership_across_dossiers(db):
    b = Dossier(db)
    b.company(200, root=True)
    b.link(200, 300, "participation", "filiale", pourcentage=60)
    c = Dossier(db)
    c.company(300, root=True)
    c.link(300, 100, "actionnaire", "associé", pourcentage=20)
    a = Dossier(db)
    a.company(100, root=True)
    a.link(100, 200, "actionnaire", "associé", pourcentage=51)
    b.flags(), c.flags()
    f, = a.flags("PARTICIPATIONS_CIRCULAIRES")
    assert f.severity == "high" and len(f.evidence) == 3 and "(51 %)" in f.description


def test_small_cross_holding_is_not_high_and_former_holding_is_ignored(db):
    a = Dossier(db)
    a.company(100, root=True)
    a.link(100, 200, "actionnaire", "associé", pourcentage=5).link(200, 100, "actionnaire", "associé", pourcentage=60)
    f, = a.flags("PARTICIPATIONS_CIRCULAIRES")
    assert f.severity == "medium"
    a = Dossier(db)
    a.company(101, root=True)
    a.link(101, 201, "actionnaire", "associé", pourcentage=50).link(201, 101, "ancien_actionnaire", "ancien associé")
    assert not a.flags("PARTICIPATIONS_CIRCULAIRES")


def test_ordinary_holding_is_silent(db):
    a = Dossier(db)
    a.company(100, "EXPLOITATION", root=True)
    a.company(200, "HOLDING", naf="64.20Z")
    a.link("DURAND Paul 1970-03", 200).link(200, 100, "dirigeant_pm").link(200, 100, "actionnaire", "associé", pourcentage=100)
    assert not a.flags()


def test_loop_closed_by_an_act_read_elsewhere(db):
    db.add(ActCitation(doc_url="https://data.inpi.fr/acte/1", doc_kind="acte", doc_title="Statuts", doc_date="2024-01-01", owner_siren="000000100",
                       owner_label="SOCIETE 100", type="societe", label="SOCIETE 200", name_key="200", siren="000000200", role="associé, 50 action(s) (50 %)",
                       statut="lu", page=2))
    a = Dossier(db)
    a.company(100, root=True)
    a.link(100, 200, "participation", "filiale", pourcentage=30)
    f, = a.flags("PARTICIPATIONS_CIRCULAIRES")
    assert any(e.get("document") == "Statuts (2024-01-01)" for e in f.evidence)


# ------------------------------------------------------------------ carrousels
def test_director_carousel_across_dossiers(db):
    p = "DURAND Paul 1970-03"
    b = Dossier(db)
    b.company(201, root=True, creation="2018-01-01", fermeture="2019-12-01")
    b.company(202, creation="2020-01-15", fermeture="2022-01-10")
    b.link(p, 201).link(p, 202)
    b.failure(201, "2019-10-01"), b.failure(202, "2021-12-01")
    a = Dossier(db)
    a.company(100, root=True, creation="2022-03-01")
    a.link(p, 100)
    assert not a.flags("CARROUSEL_DIRIGEANT")
    b.flags()
    f, = a.flags("CARROUSEL_DIRIGEANT")
    assert f.severity == "high" and "2 ne sont connues que par d'autres dossiers" in f.description


def test_failures_in_different_sectors_are_not_a_carousel(db):
    p = "DURAND Paul 1970-03"
    a = Dossier(db)
    a.company(100, root=True, naf="47.11A", creation="2022-03-01")
    a.company(201, naf="43.99C", creation="2018-01-01", fermeture="2019-12-01")
    a.company(202, naf="56.10A", creation="2020-01-15", fermeture="2022-01-10")
    a.link(p, 100).link(p, 201).link(p, 202)
    assert not a.flags("CARROUSEL_DIRIGEANT")


def test_address_carousel(db):
    adr = "8 RUE DU PORT 13002 MARSEILLE"
    b = Dossier(db)
    b.company(200, root=True, adresse=adr, creation="2020-01-01", fermeture="2021-06-01")
    for n in (201, 202):
        b.company(n, adresse=adr, creation="2021-01-01", fermeture="2022-06-01")
        b.link(f"NOM{n} Jean 1980-0{n - 200}", n)
    b.link("BLANC Luc 1980-05", 200)
    a = Dossier(db)
    a.company(100, root=True, adresse=adr)
    b.flags()
    f, = a.flags("CARROUSEL_DOMICILIATION")
    assert f.severity == "medium" and "3 sociétés" in f.title


# ------------------------------------------------------------------ élus
BUYER = {"216300001": {"siren": "216300001", "nom": "COMMUNE FICTIVE", "nature_juridique": "7210", "niveau": "commune", "code_collectivite": "63999",
                       "commune": "63999", "elus": [{"nom": "MAIRE", "prenoms": "Anne", "annee_de_naissance": "1965-04", "fonction": "Adjointe"}]}}
CONTRACT = {"id": "m1", "acheteur_siren": "216300001", "objet": "Voirie", "montant": 90000, "datenotification": "2025-01-01", "cotitulaires": []}


def test_elected_shareholder_of_the_winner(db):
    a = Dossier(db)
    a.company(100, "TRAVAUX", root=True, commande_publique={"acheteurs": BUYER}, decp={"total": 1, "marches": [CONTRACT]})
    a.link("MAIRE Anne 1965-04", 100, "actionnaire", "associée", pourcentage=30)
    f, = a.flags("ELU_LIE_ATTRIBUTAIRE")
    assert f.severity == "high" and "possible, à vérifier" in f.description


def test_elected_director_of_a_subcontractor(db):
    a = Dossier(db)
    sub = {"role": "sous-traitante", "autre_siren": "000000999", "acheteur_siren": "216300001", "montant": 5000, "date": "2025-02-01"}
    a.company(100, "SOUS-TRAITANT", root=True, commande_publique={"acheteurs": BUYER}, decp={"total": 0, "marches": [], "sous_traitances": [sub]})
    a.link("MAIRE Anne 1965-04", 100)
    f, = a.flags("ELU_LIE_ATTRIBUTAIRE")
    assert any(e.get("sous_traitance") for e in f.evidence)


def test_elected_link_known_from_another_dossier_only(db):
    b = Dossier(db)
    b.company(300, "HOLDING ELUE", root=True)
    b.link("MAIRE Anne 1965-04", 300).link(300, 100, "actionnaire", "associé", pourcentage=40)
    a = Dossier(db)
    a.company(100, "TRAVAUX", root=True, commande_publique={"acheteurs": BUYER}, decp={"total": 1, "marches": [CONTRACT]})
    a.company(400, "ASSOCIATION", nj="9220")
    a.link("MAIRE Anne 1965-04", 400)
    b.flags()
    f, = a.flags("ELU_LIE_ATTRIBUTAIRE")
    assert "HOLDING ELUE" in f.description


def test_other_elected_person_is_silent(db):
    a = Dossier(db)
    a.company(100, root=True, commande_publique={"acheteurs": BUYER}, decp={"total": 1, "marches": [CONTRACT]})
    a.link("MAIRE Anne 1971-09", 100, "actionnaire", "associée")  # autre mois de naissance
    assert not a.flags("ELU_LIE_ATTRIBUTAIRE")


# ------------------------------------------------------------------ actes, commissaire aux comptes
def test_person_of_the_acts_missing_from_the_register(db):
    for i in (100, 200, 300):
        db.add(ActCitation(doc_url=f"https://data.inpi.fr/acte/{i}", doc_kind="acte", doc_title="PV", doc_date="2024-01-01", owner_siren=f"{i:09d}",
                           owner_label=f"SOCIETE {i}", type="personne", label="Marc OMBRE", name_key="marc ombre", naissance="1975-05",
                           role="associé présent à l'assemblée", statut="lu", page=1))
    b = Dossier(db)
    b.company(200, root=True)
    b.link("BLANC Luc 1980-02", 200).link("BLANC Luc 1980-02", 300)
    b.flags()
    a = Dossier(db)
    a.company(100, root=True)
    f, = a.flags("PERSONNE_ACTES_HORS_REGISTRE")
    assert "3 sociétés" in f.description and len(f.evidence) == 3
    a.link("OMBRE Marc ?", 100)  # mandataire au registre : il reste deux sociétés, plus de signal
    assert not a.flags("PERSONNE_ACTES_HORS_REGISTRE")


def test_auditor_sharing_a_property_company_with_a_director(db):
    b = Dossier(db)
    b.company(300, "SCI COMMUNE", root=True, naf="68.20B", nj="6540")
    b.link("AUDIT Jean 1960-01", 300, "actionnaire", "associé").link("DURAND Paul 1970-03", 300, "actionnaire", "associé")
    a = Dossier(db)
    a.company(100, root=True)
    a.company(900, "CABINET")
    a.link("DURAND Paul 1970-03", 100).link(900, 100, "commissaire_aux_comptes", "Commissaire aux comptes titulaire").link("AUDIT Jean 1960-01", 900)
    assert not a.flags("CAC_INTERETS_COMMUNS")
    b.flags()
    f, = a.flags("CAC_INTERETS_COMMUNS")
    assert "SCI COMMUNE" in f.description


# ------------------------------------------------------------------ robustesse
def test_missing_data_never_breaks_a_rule(db):
    a = Dossier(db)
    a.company(100, root=True, adresse="?", creation=None, naf=None, nj=None, decp={"sous_traitances": None}, commande_publique={"acheteurs": {"1": {}}})
    a.link("DURAND Paul ?", 100).link(100, 100, "actionnaire", "auto")
    assert not a.flags()


def test_person_dossier_uses_the_index(db):
    b = Dossier(db)
    b.company(200, "CIBLE B", root=True)
    b.link("DURAND Paul 1970-03", 200, "actionnaire", "associé")
    b.flags()
    a = Dossier(db)
    a.person("DURAND Paul 1970-03").is_root = True
    a.link("DURAND Paul 1970-03", 100)
    assert [f.code for f in a.flags()] == ["PONT_ENTRE_DOSSIERS"]
    assert World(db, a.inv).root == "person:DURAND|PAUL|1970-03"
    assert len(RULES_CROSS) == 8
