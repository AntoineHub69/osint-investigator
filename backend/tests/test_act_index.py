"""Index local des actes lus : recherche inverse et recoupement entre investigations (noms fictifs)."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.db import SessionLocal, init_db
from app.main import app
from app.models import ActCitation, Investigation, Relation
from app.services.act_index import cross_check, search
from app.services.investigation import Investigator
from tests.test_act_facts import company, person, reading, sale, table

READ = {"pages_total": 1, "operations": [], "a_verifier": [], "passages_a_verifier": []}


@pytest.fixture
def db():
    init_db()
    with SessionLocal() as s:
        s.execute(delete(ActCitation))
        s.commit()
        yield s
        s.rollback()


def investigate(db, siren, label, url=None, **facts):
    inv = Investigation(title=label, query=siren, depth=1, root_siren=siren)
    db.add(inv)
    db.flush()
    eng = Investigator(db, inv)
    ent, _ = eng.upsert_entity("company", f"company:{siren}", label, 0, None, siren=siren)
    if url:
        eng.add_reading(ent, {"title": "Cession de parts", "date": "2017-06-01", "kind": "acte", "url": url},
                        {**READ, "faits": reading("2017-06-01", **facts)["faits"]}, None)
    db.commit()
    return eng, ent


def first(db, **extra):
    paul = person("MARTINON", "Paul Jean", naissance="1960-01")
    return investigate(db, "111111118", "SOCIETE TEST", "https://registre-national-entreprises.inpi.fr/api/actes/a1/download",
                       repartitions=[table((paul, 90), (company("HOLDING DU LAC"), 10))],
                       cessions=[sale(paul, company("HOLDING DU LAC", "222222226"))], **extra)


def test_recherche_par_siren_nom_et_personne(db):
    first(db)
    by_siren = search(db, "222 222 226")["resultats"]
    assert {(c["rapprochement"], c["siren_societe"]) for c in by_siren} == {("siren", "111111118"), ("nom", "111111118")}
    assert by_siren[0]["pdf"].endswith("/pdf#page=2")
    assert {c["label"] for c in search(db, "SAS Holding du Lac")["resultats"]} == {"HOLDING DU LAC"}
    assert search(db, "martinon paul")["resultats"]
    assert search(db, "%%")["resultats"] == [] and search(db, "inconnu")["index"]["documents"] == 1


def test_relecture_remplace_et_suppression_conserve(db):
    eng, _ = first(db)
    n = len(db.scalars(select(ActCitation)).all())
    first(db)
    assert len(db.scalars(select(ActCitation)).all()) == n
    db.delete(eng.inv)
    db.commit()
    assert len(db.scalars(select(ActCitation)).all()) == n


def test_recoupement_avec_une_autre_investigation(db):
    first(db)
    eng, root = investigate(db, "222222226", "HOLDING DU LAC")
    for birth, key in (("1960-01", "a"), ("1985-05", "b")):
        e, _ = eng.upsert_entity("person", key, "Paul MARTINON", 1, None)
        e.data = {"nom": "MARTINON", "prenoms": "Paul", "date_de_naissance": birth}
    eng.cross_acts(root)
    found = root.data["recoupements_actes"]
    assert any(c["certain"] and c["entity_id"] == root.id for c in found)
    assert any(not c["certain"] and c["entity_id"] == root.id for c in found)  # cité par son nom seul
    assert {c["entity_id"] for c in found if c["type"] == "personne"} == {eng.entities["a"].id}  # l'homonyme est écarté
    rels = db.scalars(select(Relation).where(Relation.investigation_id == eng.inv.id, Relation.kind == "cite_acte")).all()
    assert rels and {r.source_id for r in rels} == {eng.entities["company:111111118"].id}


def test_ses_propres_lectures_ne_sont_pas_des_recoupements(db):
    eng, root = first(db)
    eng.upsert_entity("company", "company:222222226", "HOLDING DU LAC", 1, None, siren="222222226")
    assert cross_check(eng, root) == []


def test_api(db):
    first(db)
    client = TestClient(app)
    r = client.get("/api/actes/citations", params={"q": "222222226"})
    assert r.status_code == 200 and r.json()["resultats"]
    assert client.get("/api/actes/citations/inconnu/pdf").status_code == 404
