"""Quatre dimensions du score, décote, faisceaux d'indices, preuves et synthèse exécutive. Données synthétiques."""
import asyncio
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db
from app.main import app
from app.models import Document, Entity, Financial, Investigation, RedFlag, SourceRecord
from app.services import ai, executive, scoring
from app.services.legal import RULE_LEGAL
from app.services.redflags import RULES_DOC, backfill_scores, store_score

TODAY = date(2026, 12, 28)


def flag(code, severity="medium", confidence=0.6, evidence=None, entity="root", title=None):
    return RedFlag(id=f"{code}{entity}", code=code, category="x", severity=severity, confidence=confidence, title=title or code, description="d",
                   entity_id=entity, evidence=evidence or [], source_ids=[])


def ents(etat="A"):
    return {"root": Entity(id="root", kind="company", label="CIBLE", depth=0, is_root=True, data={"identite": {"etat_administratif": etat}})}


def score(*flags, etat="A", accounts=None):
    return scoring.global_score(list(flags), ents(etat), today=TODAY, last_accounts=accounts)


# ------------------------------------------------------------------ dimensions
def test_every_rule_belongs_to_exactly_one_dimension():
    codes = [c for group in scoring.CODES.values() for c in group]
    assert len(codes) == len(set(codes)) and set(codes) == set(RULES_DOC)


def test_other_tables_only_name_existing_rules():
    named = {c for _, groups in scoring.CLUSTERS for g in groups for c in g} | scoring.FADING | scoring.FADING_ACCOUNTS
    named |= {c for t in (executive.MONTAGES, executive.QUALIFICATION) for codes in t.values() for c in codes}
    assert named <= set(RULES_DOC)
    # Une qualification proposée s'appuie toujours sur un texte
    assert all(RULE_LEGAL[c][0] for codes in executive.QUALIFICATION.values() for c in codes)


def test_sub_scores_and_main_factors():
    res = score(flag("COMPTE_COURANT_DEBITEUR", "critical", 0.9), flag("COMPTES_NON_DEPOSES", "high"), flag("MULTI_MANDATS"), flag("RADIATION", "low"))
    subs = {d["id"]: d["score"] for d in res["dimensions"]}
    assert subs == {"penal": 54, "gouvernance": 7, "finances": 2, "conformite": 18}
    assert [f["titre"] for f in res["facteurs"]] == ["COMPTE_COURANT_DEBITEUR", "COMPTES_NON_DEPOSES", "MULTI_MANDATS"]
    assert max(subs.values()) <= res["score"] <= 100


# ------------------------------------------------------------------ ancienneté
@pytest.mark.parametrize("when, factor", [("2026-01-01", 1), ("2022-06-01", 0.75), ("2019-06-01", 0.5), ("2009-06-01", 0.3)])
def test_old_procedure_fades_for_a_living_company(when, factor):
    f = flag("PROCEDURE_COLLECTIVE", "critical", 0.95, [{"date": "2005-01-01"}, {"date": when}])
    assert score(f)["signaux"][0]["anciennete"] == factor
    assert score(f, etat="C")["signaux"][0]["anciennete"] == 1  # société fermée : rien n'a été régularisé


def test_accounts_anomaly_fades_only_when_later_accounts_exist():
    f = flag("CHARGES_EXTERNES_HAUSSE", evidence=[{"exercice": "2019-12-31"}])
    assert score(f)["signaux"][0]["anciennete"] == 1
    assert score(f, accounts={"root": date(2019, 12, 31)})["signaux"][0]["anciennete"] == 1
    assert score(f, accounts={"root": date(2024, 12, 31)})["signaux"][0]["anciennete"] == 0.5


def test_sanctions_and_ongoing_situations_never_fade():
    for code in ("GEL_AVOIRS", "SANCTION_DIRIGEANT", "COMPTES_NON_DEPOSES", "MANDAT_EXPIRE"):
        assert score(flag(code, evidence=[{"date": "2008-01-01"}]), accounts={"root": TODAY})["signaux"][0]["anciennete"] == 1


def test_creation_and_consultation_dates_are_not_facts():
    assert scoring.fact_date(flag("X", evidence=[{"creation": "2001-01-01", "consulte_le": "2026-12-28"}])) is None


# ------------------------------------------------------------------ faisceaux
def cluster(charges="2024-12-31", cac="2024-06-01"):
    return [flag("HOLDING_SANS_MOYENS"), flag("CHARGES_EXTERNES_HAUSSE", evidence=[{"exercice": charges}]), flag("CHANGEMENT_CAC", evidence=[{"date": cac}])]


def test_three_clues_of_the_same_period_reinforce_each_other():
    res = score(*cluster())
    assert res["faisceaux"][0]["indices"] == 3 and all(s["concordance"] == 1.5 for s in res["signaux"])
    apart = score(*cluster(cac="2015-01-01"))
    assert not apart["faisceaux"] and apart["score"] < res["score"]


def test_two_clues_need_two_dates():
    a, b, c = cluster()
    assert score(b, c)["faisceaux"][0]["coefficient"] == 1.2
    assert not score(a, b)["faisceaux"]  # holding sans date : rien ne dit que la période est la même


def test_boost_never_reaches_certainty():
    res = score(*[flag(f.code, "critical", 1.0, f.evidence) for f in cluster()])
    assert res["score"] <= 100 and res["signaux"][0]["points"] <= 90


# ------------------------------------------------------------------ preuves
@pytest.fixture
def case():
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="x", status="done", options={}, log=[])
        db.add(inv)
        db.flush()
        root = Entity(investigation_id=inv.id, kind="company", key="company:1", label="ACME", siren="123456789", is_root=True, data={})
        act = "https://registre-national-entreprises.inpi.fr/api/actes/a1/download"
        src = SourceRecord(investigation_id=inv.id, connector="inpi", source_name="INPI", url=act, sha256="ab" * 32)
        db.add_all([root, src])
        db.flush()
        doc = Document(investigation_id=inv.id, entity_id=root.id, kind="acte", title="Procès-verbal", url=act, source_id=src.id, data={"id": "a1"})
        caution = RedFlag(investigation_id=inv.id, entity_id=root.id, code="CAUTION_DONNEE", category="legalite", severity="low", confidence=0.4, title="Caution",
                          description="d", evidence=[{"document": "Procès-verbal", "page": 3, "extrait": "se porte caution"}], source_ids=[src.id])
        accounts = RedFlag(investigation_id=inv.id, entity_id=root.id, code="CHARGES_EXTERNES_HAUSSE", category="legalite", severity="medium", confidence=0.4,
                           title="Charges", description="d", evidence=[{"exercice": "2019-12-31", "charges_externes": 150000, "vide": None}], source_ids=[src.id])
        fin = Financial(investigation_id=inv.id, entity_id=root.id, fiscal_year_end=date(2024, 12, 31), metrics={})
        db.add_all([doc, caution, accounts, fin])
        db.commit()
        yield db, inv, caution, accounts, doc


def test_proof_of_an_act_opens_the_right_page(case):
    db, inv, caution, _, doc = case
    p = TestClient(app).get(f"/api/investigations/{inv.id}/red-flags/{caution.id}/preuve").json()
    x, = p["elements"]
    assert x["extrait"] == "se porte caution" and x["pdf"] == f"/api/investigations/{inv.id}/documents/{doc.id}/pdf#page=3"
    assert x["consulte_le"] and p["sources"][0]["sha256"] == "ab" * 32


def test_proof_of_accounts_shows_the_line(case):
    db, inv, _, accounts, _ = case
    x, = TestClient(app).get(f"/api/investigations/{inv.id}/red-flags/{accounts.id}/preuve").json()["elements"]
    assert x["lignes"] == [["Exercice clos le", "31/12/2019"], ["Charges externes", "150 000 €"]]


def test_proof_of_a_recomputed_or_foreign_flag_is_refused(case):
    _, inv, caution, _, _ = case
    assert TestClient(app).get(f"/api/investigations/{inv.id}/red-flags/nope/preuve").status_code == 404
    assert TestClient(app).get(f"/api/investigations/autre/red-flags/{caution.id}/preuve").status_code == 404


def test_older_scores_receive_the_dimensions_and_the_report_shows_them(case):
    db, inv, *_ = case
    inv.risk_score, inv.risk_detail = 5, {"score": 5, "signaux": []}
    db.commit()
    assert backfill_scores(db) >= 1 and backfill_scores(db) == 0
    inv = db.get(Investigation, inv.id)
    assert len(inv.risk_detail["dimensions"]) == 4
    # Comptes plus récents lus en base : le constat de 2019 est décoté
    assert next(s for s in inv.risk_detail["signaux"] if s["code"] == "CHARGES_EXTERNES_HAUSSE")["anciennete"] == 0.5
    from app.services.report import render_html

    html = render_html(db, inv)
    cover = html[html.index('class="cover"'):html.index("</section>")]
    assert "Pénal et fraude" in cover and "Ce qui tire le score vers le haut" in cover
    assert "« se porte caution »" in html and "Qualifications juridiques possibles" in html


# ------------------------------------------------------------------ synthèse
def test_summary_groups_facts_with_their_exact_articles():
    res = executive.build([flag("COMPTE_COURANT_DEBITEUR", "critical"), flag("PARTICIPATIONS_CIRCULAIRES", "high"), flag("REPRESENTANT_INTERETS", "info")], ents())
    assert len(res["faits"]) == 2 and res["montages"][0]["nom"].startswith("Réseau circulaire")
    assert res["qualifications"][0]["nom"].startswith("Abus de biens sociaux") and "L241-3" in executive.allowed(res)
    assert "à vérifier" in executive.plain(res) and executive.build([], {})["faits"] == []


def test_articles_are_recognised_whatever_their_spelling():
    assert executive.articles("art. L. 241-3, L241-3, l'article 432-12 et art. 314-7 ; 2024-12") == {"L241-3", "432-12", "314-7"}


@pytest.mark.parametrize("text, kept", [("Infraction possible, à vérifier (art. L. 241-3).", True), ("Infraction au L. 999-9.", False)])
def test_ai_text_citing_an_unverified_article_is_rejected(monkeypatch, text, kept):
    with SessionLocal() as db:
        inv = Investigation(title="t", query="x", status="done", options={}, log=[])
        db.add(inv)
        db.flush()
        root = Entity(investigation_id=inv.id, kind="company", key="company:1", label="ACME", is_root=True, data={"identite": {"nature_juridique": "5499"}})
        db.add(root)
        db.flush()
        f = flag("COMPTE_COURANT_DEBITEUR", "critical", entity=root.id)
        f.investigation_id, f.id = inv.id, None
        db.add(f)
        db.flush()
        store_score(db, inv, [f], {root.id: root})
        db.commit()

        async def chat(messages, **_):
            return text

        monkeypatch.setattr(ai, "chat", chat)
        monkeypatch.setattr(ai, "llm_configured", lambda: True)
        out, engine = asyncio.run(ai.summarize_investigation(db, inv))
    assert (text in out) is kept and ("écarté" in engine) is not kept
