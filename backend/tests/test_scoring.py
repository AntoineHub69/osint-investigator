"""Score de risque global : bornes, explication point par point, absence d'inflation par accumulation."""
import pytest

from app.db import SessionLocal
from app.models import Entity, Investigation, RedFlag
from app.services import scoring
from app.services.redflags import backfill_scores, detect_red_flags


def flag(severity, confidence, code="A", entity="root", title="t"):
    return RedFlag(id=f"{code}{severity}{confidence}{entity}{title}", code=code, severity=severity, confidence=confidence, title=title, entity_id=entity)


def ents():
    return {"root": Entity(id="root", kind="company", label="CIBLE", depth=0, is_root=True),
            "liee": Entity(id="liee", kind="company", label="LIEE", depth=1, is_root=False),
            "loin": Entity(id="loin", kind="company", label="LOIN", depth=3, is_root=False)}


def total(res):
    return sum(s["points"] for s in res["signaux"])


def test_documented_examples():
    assert scoring.global_score([flag("critical", 0.9)], ents())["score"] == 54
    res = scoring.global_score([flag("critical", 0.9), flag("high", 0.5, "B")], ents())
    assert res["score"] == 61 and res["niveau"] == "élevé"


def test_no_flag_scores_zero():
    assert scoring.global_score([], ents())["score"] == 0


@pytest.mark.parametrize("n", [1, 7, 60])
def test_detail_adds_up_to_the_score_and_stays_bounded(n):
    flags = [flag(s, 0.8, f"{s}{i}") for i in range(n) for s in ("critical", "high", "medium", "low", "info")]
    res = scoring.global_score(flags, ents())
    assert 0 <= res["score"] <= 100
    assert abs(total(res) - res["score"]) <= 0.5 + 0.05 * len(res["signaux"])
    assert len(res["signaux"]) + res["sans_effet"] == len(flags)


def test_many_minor_anomalies_are_capped():
    res = scoring.global_score([flag("medium", 1, f"M{i}") for i in range(40)], ents())
    assert res["score"] == scoring.CAP_MINOR and res["plafonne"]
    assert abs(total(res) - 40) < 2.1
    assert not scoring.global_score([flag("medium", 1, f"M{i}") for i in range(40)] + [flag("high", 0.5, "H")], ents())["plafonne"]


def test_distance_and_repetition_reduce_weight():
    by = ents()
    on_root, on_linked, far = (scoring.global_score([flag("high", 1, entity=e)], by)["score"] for e in ("root", "liee", "loin"))
    assert on_root > on_linked > far > 0
    same = scoring.global_score([flag("high", 1, title=str(i)) for i in range(5)], by)["score"]
    distinct = scoring.global_score([flag("high", 1, code=str(i)) for i in range(5)], by)["score"]
    assert same < distinct


def test_missing_source_marks_score_incomplete():
    res = scoring.global_score([], ents(), [{"nom": "BODACC"}])
    assert res["incomplet"] and res["sources_manquantes"] == ["BODACC"]


def _inv(db, extract, form="5710"):
    inv = Investigation(title="t", query="x", status="done", sources_state={"bodacc": {"nom": "BODACC", "ok": 0, "copies": 0, "echecs": 2}})
    db.add(inv)
    db.flush()
    root = Entity(investigation_id=inv.id, kind="company", key="company:1", label="ACME", siren="123456789", is_root=True, source_ids=["s"], data={
        "identite": {"nature_juridique": form, "etat_administratif": "A"},
        "audit_documents": [{"date_cloture": "2024-12-31", "url": "u", "texte_exploitable": True, "source_id": "s",
                             "marqueurs": {"compte_courant_debiteur": [{"page": 4, "extrait": extract}]}}]})
    boss = Entity(investigation_id=inv.id, kind="person", key="person:d", label="Jean DUPONT", source_ids=["s"],
                  data={"nom": "DUPONT", "prenoms": "Jean Marc"})
    db.add_all([root, boss])
    db.flush()
    from app.models import Relation

    db.add(Relation(investigation_id=inv.id, source_id=boss.id, target_id=root.id, kind="dirigeant", role="Président", source_ids=["s"]))
    db.commit()
    return inv


@pytest.mark.parametrize("extract, form, severity", [
    ("Compte courant débiteur de M. Jean DUPONT : 45 000 €", "5710", "critical"),
    ("Comptes courants d'associés débiteurs", "5710", "high"),                      # ni montant ni nom
    ("Compte courant débiteur : 45 000 €", "5710", "high"),                         # bénéficiaire inconnu
    ("Compte courant débiteur de M. Jean DUPONT : 45 000 €", "6540", "high"),       # SCI : non visée par l'interdiction
])
def test_debit_account_is_critical_only_when_established(extract, form, severity):
    with SessionLocal() as db:
        inv = _inv(db, extract, form)
        f = next(f for f in detect_red_flags(db, inv) if f.code == "COMPTE_COURANT_DEBITEUR")
        assert f.severity == severity
        assert inv.risk_detail["incomplet"] and "BODACC" in inv.risk_detail["sources_manquantes"]
        assert any(s["flag_id"] == f.id for s in inv.risk_detail["signaux"])


def test_older_investigations_receive_a_score():
    with SessionLocal() as db:
        ids = [_inv(db, "Compte courant débiteur").id for _ in range(2)]
        for i in ids:
            inv = db.get(Investigation, i)
            detect_red_flags(db, inv)
            inv.risk_score = inv.risk_detail = None
        db.commit()
    with SessionLocal() as db:
        assert backfill_scores(db) >= 2
    with SessionLocal() as db:
        assert all(db.get(Investigation, i).risk_score > 0 for i in ids)
        assert backfill_scores(db) == 0
