"""Grille de légalité : règles, textes cités et état des contrôles. Données synthétiques, aucune société réelle."""
import re
from datetime import date

from fastapi.testclient import TestClient

from app.db import SessionLocal, init_db
from app.models import Entity, Event, Financial, Investigation, Relation
from app.services.accounts_audit import analyze_pdf_text, cac_thresholds_exceeded
from app.services.legal import ARTICLES, GRID, INDIRECT, NEEDS, NEP, RULE_LEGAL, control_grid, flag_legal
from app.services.redflags import RULES_DOC, detect_red_flags


class Net:
    """Petit réseau en base."""

    def __init__(self, db):
        self.db, self.n = db, 0
        self.inv = Investigation(title="t", query="x", status="done", options={}, log=[])
        db.add(self.inv)
        db.flush()

    def add(self, obj):
        self.db.add(obj)
        self.db.flush()
        return obj

    def company(self, label, root=False, nj="5710", etat="A", saisis=None, **ident):
        self.n += 1
        data = {"identite": {"nature_juridique": nj, "etat_administratif": etat, **ident}}
        if saisis is not None:
            data["comptes_inpi"] = {"source_id": "liasse", "bilans_saisis": saisis, "depots": []}
        return self.add(Entity(investigation_id=self.inv.id, kind="company", key=f"company:{self.n}", siren=f"{self.n:09d}", label=label,
                               is_root=root, data=data, source_ids=["annuaire"]))

    def person(self, nom, prenoms="Jean", birth="1970-01"):
        self.n += 1
        return self.add(Entity(investigation_id=self.inv.id, kind="person", key=f"person:{self.n}", label=f"{prenoms} {nom}",
                               data={"nom": nom, "prenoms": prenoms, "date_de_naissance": birth}, source_ids=["annuaire"]))

    def link(self, a, b, kind="dirigeant", role="Président", **data):
        return self.add(Relation(investigation_id=self.inv.id, source_id=a.id, target_id=b.id, kind=kind, role=role, data=data, source_ids=["annuaire"]))

    def ratios(self, ent, year, **metrics):
        self.add(Financial(investigation_id=self.inv.id, entity_id=ent.id, fiscal_year_end=date(year, 12, 31),
                           metrics={"_type_bilan": "C", **metrics}, source_id="ratios"))

    def flags(self, code):
        return [f for f in detect_red_flags(self.db, self.inv, today=date(2026, 12, 22)) if f.code == code]


def bilan(year, **postes):
    return {"date_cloture": f"{year}-12-31", "type_bilan": "C", "duree_mois": 12, "postes": postes}


def net(db):
    init_db()
    return Net(db)


def test_references_are_well_formed():
    assert set(RULE_LEGAL) <= set(RULES_DOC)
    for key, (_, num, lid, since, obj) in ARTICLES.items():
        assert re.fullmatch(r"LEGIARTI\d{12}", lid), key
        assert date.fromisoformat(since) and num and obj
    assert len({a[2] for a in ARTICLES.values()}) == len(ARTICLES), "deux articles ne partagent pas un identifiant"
    for keys, todo in RULE_LEGAL.values():
        assert todo and all(k in ARTICLES or k in NEP for k in keys)
    assert all(weak <= {c for g in GRID if g[0] == pid for c in g[2]} for pid, weak in INDIRECT.items())
    assert len(GRID) == 35 and len({g[0] for g in GRID}) == 35
    for _, _, codes, needs, texts, limit in GRID:
        assert set(codes) <= set(RULES_DOC) and set(needs) <= set(NEEDS) and limit and texts
        assert all(k in ARTICLES or k in NEP for k in texts)


def test_half_capital_delay_and_exclusions():
    with SessionLocal() as db:
        n = net(db)
        late = n.company("TARD", root=True, saisis=[bilan(y, capital_social=100_000, capitaux_propres=20_000) for y in (2021, 2022, 2023, 2024)])
        recent = n.company("RECENT", saisis=[bilan(2023, capital_social=100_000, capitaux_propres=90_000),
                                             bilan(2024, capital_social=100_000, capitaux_propres=49_000)])
        n.company("REGULARISE", saisis=[bilan(2023, capital_social=100_000, capitaux_propres=10_000), bilan(2024, capital_social=100_000, capitaux_propres=60_000)])
        sci = n.company("SCI", nj="6540")
        n.ratios(sci, 2024, autonomie_financiere=-20)
        proc = n.company("REDRESSEMENT")
        n.ratios(proc, 2024, autonomie_financiere=-20)
        n.add(Event(investigation_id=n.inv.id, entity_id=proc.id, date=date(2025, 3, 1), category="bodacc_collective", title="RJ"))
        open_data = n.company("RATIOS")
        n.ratios(open_data, 2024, autonomie_financiere=-20)
        got = {f.entity_id: f for f in n.flags("CAPITAUX_PROPRES_MOITIE_CAPITAL")}
        assert set(got) == {late.id, recent.id, open_data.id}
        assert got[late.id].severity == "high" and got[recent.id].severity == "medium"


def test_accounts_rules():
    with SessionLocal() as db:
        n = net(db)
        bad = n.company("FAUX", root=True, saisis=[
            bilan(2022, capital_social=100_000, capitaux_propres=150_000, report_a_nouveau=40_000, resultat_net=10_000, chiffre_affaires=1_000_000, charges_externes=200_000),
            # 80 000 € sortis, capitaux propres sous le capital, réserves gonflées, charges externes doublées à activité constante
            bilan(2023, capital_social=100_000, capitaux_propres=80_000, report_a_nouveau=120_000, resultat_net=10_000, resultat_bilan=-50_000,
                  chiffre_affaires=1_000_000, charges_externes=400_000)])
        flags = detect_red_flags(db, n.inv, today=date(2026, 12, 22))
        codes = [f.code for f in flags if f.entity_id == bad.id]
        assert {"DISTRIBUTION_CAPITAUX_INSUFFISANTS", "CHARGES_EXTERNES_HAUSSE"} <= set(codes)
        assert codes.count("COMPTES_OUVERTURE_INCOHERENTS") == 2  # réserves, puis résultat différent
        n2 = net(db)
        n2.company("REGULIER", root=True, saisis=[
            bilan(2022, capital_social=200_000, capitaux_propres=250_000, report_a_nouveau=40_000, resultat_net=10_000, chiffre_affaires=1e6, charges_externes=2e5),
            # réduction de capital imputée sur le report à nouveau : pas une incohérence
            bilan(2023, capital_social=100_000, capitaux_propres=260_000, report_a_nouveau=150_000, resultat_net=10_000, resultat_bilan=10_000, chiffre_affaires=2e6, charges_externes=4e5)])
        assert not {f.code for f in detect_red_flags(db, n2.inv)} & {"DISTRIBUTION_CAPITAUX_INSUFFISANTS", "CHARGES_EXTERNES_HAUSSE", "COMPTES_OUVERTURE_INCOHERENTS"}


def test_company_created_around_a_procedure():
    with SessionLocal() as db:
        n = net(db)
        p = n.person("FICTIF")
        old = n.company("ANCIENNE BTP", root=True, activite_principale="43.21A", date_creation="2015-01-01")
        new = n.company("NOUVELLE BTP", activite_principale="43.99C", date_creation="2023-10-01")
        early = n.company("AUTRE BTP", activite_principale="43.99C", date_creation="2018-10-01")
        n.link(p, old, "ancien_dirigeant")
        n.link(p, new)
        n.link(p, early)
        n.add(Event(investigation_id=n.inv.id, entity_id=old.id, date=date(2024, 2, 1), category="bodacc_collective", title="LJ"))
        got = n.flags("SOCIETE_CREEE_AUTOUR_PROCEDURE")
        assert [f.entity_id for f in got] == [new.id] and "avant" in got[0].title and "Aucun transfert" in got[0].description


def test_sa_mandates_only_count_sa():
    with SessionLocal() as db:
        n = net(db)
        p, q = n.person("CUMUL"), n.person("SAS")
        for i in range(6):
            n.link(p, n.company(f"SA {i}", root=i == 0, nj="5599"), role="Administrateur")
            n.link(q, n.company(f"SAS {i}"), role="Président")
        assert [f.entity_id for f in n.flags("CUMUL_MANDATS_SA")] == [p.id]


def test_ownership_and_auditor_links():
    with SessionLocal() as db:
        n = net(db)
        root = n.company("CIBLE", root=True)
        boss, owner, third = n.person("GERANT"), n.person("MAJORITAIRE"), n.person("HOLDINGS")
        n.link(boss, root)
        n.link(owner, root, "actionnaire", "60 parts", pourcentage=60)
        for i in range(2):
            h = n.company(f"HOLDING {i}")
            n.link(third, h)
            n.link(h, root, "actionnaire", "24,9 %", pourcentage=20 + i)
        cac = n.company("CABINET AUDIT")
        n.link(cac, root, "commissaire_aux_comptes", "Commissaire aux comptes titulaire")
        partner = n.person("GERANT", "Paul", "1950-01")
        n.link(partner, cac)
        codes = {f.code: f for f in detect_red_flags(db, n.inv)}
        assert codes["ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT"].severity == "low"
        assert codes["DETENTION_SOUS_SEUIL_RBE"].severity == "medium"
        assert codes["CAC_LIEN_DIRIGEANT"].severity == "low"  # même nom de famille seulement
        sci = n.company("SCI COMMUNE", nj="6540")
        n.link(boss, sci, role="Gérant")
        n.link(partner, sci, role="Gérant")
        assert n.flags("CAC_LIEN_DIRIGEANT")[0].severity == "high"


def test_majority_owner_managing_through_a_holding_is_ignored():
    with SessionLocal() as db:
        n = net(db)
        root, holding, owner = n.company("CIBLE", root=True), n.company("HOLDING"), n.person("PATRON")
        n.link(holding, root, "dirigeant_pm")
        n.link(owner, holding)
        n.link(owner, root, "actionnaire", "80 %", pourcentage=80)
        assert not n.flags("ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT")


def test_staff_and_closing_rules():
    with SessionLocal() as db:
        n = net(db)
        btp = n.company("BTP", root=True, activite_principale="43.21A", tranche_effectif_salarie="00")
        n.ratios(btp, 2024, chiffre_d_affaires=800_000)
        conseil = n.company("CONSEIL", activite_principale="62.02A", tranche_effectif_salarie="00")
        n.ratios(conseil, 2024, chiffre_d_affaires=800_000)
        paid = n.company("BTP SALARIES", activite_principale="43.21A", tranche_effectif_salarie="NN", saisis=[bilan(2024, salaires=90_000)])
        n.ratios(paid, 2024, chiffre_d_affaires=800_000)
        closed = n.company("FERMEE", etat="C", date_fermeture="2025-06-30")
        closed.data = {**closed.data, "bodacc": {"count": 1}}
        n.ratios(closed, 2024, autonomie_financiere=-40)
        unread = n.company("FERMEE SANS BODACC", etat="C", date_fermeture="2025-06-30")
        n.ratios(unread, 2024, autonomie_financiere=-40)
        assert [f.entity_id for f in n.flags("CA_SANS_SALARIE_MAIN_OEUVRE")] == [btp.id]
        assert [f.entity_id for f in n.flags("FERMETURE_CAPITAUX_NEGATIFS")] == [closed.id]


def test_debit_account_wording():
    def hits(text):
        return analyze_pdf_text([text])["marqueurs"].get("compte_courant_debiteur")

    assert hits("Autres créances : compte courant d'associé débiteur de 42 000 euros")
    assert hits("Avances consenties au gérant : 12 000 euros")
    assert not hits("Avances et crédits alloués aux dirigeants : néant")
    assert not hits("Comptes courants d'associés créditeurs : 42 000 euros")
    assert not hits("Il est interdit de se faire consentir un compte courant débiteur")


def test_auditor_thresholds_follow_the_closing_date():
    assert len(cac_thresholds_exceeded(4.5e6, 9e6, None, "2023-12-31")) == 2
    assert cac_thresholds_exceeded(4.5e6, 9e6, None, "2024-12-31") == []


def test_texts_follow_the_legal_form():
    with SessionLocal() as db:
        n = net(db)
        cases = {"5499": {"art. L. 223-42"}, "5710": {"art. L. 225-248"}}
        for nj, expected in cases.items():
            ent = n.company(nj, nj=nj, saisis=[bilan(2024, capital_social=100, capitaux_propres=-5)])
            flag = next(f for f in n.flags("CAPITAUX_PROPRES_MOITIE_CAPITAL") if f.entity_id == ent.id)
            assert {t["ref"] for t in flag_legal(flag, ent)["textes"]} == expected


def test_grid_api_and_refresh():
    from app.main import app

    with SessionLocal() as db:
        n = net(db)
        root = n.company("CIBLE", root=True, activite_principale="80.10Z")
        n.ratios(root, 2024, autonomie_financiere=-20)
        db.commit()
        inv_id = n.inv.id
    with TestClient(app) as client:
        url = f"/api/investigations/{inv_id}/legality"
        before = client.get(url).json()
        assert before["a_actualiser"] and len(before["points"]) == 35
        after = client.post(url).json()
        assert not after["a_actualiser"]
        status = {p["id"]: p["statut"] for p in after["points"]}
        assert status["4.3"] == "signal" and status["5.4"] == "rien_releve"
        assert status["3.1"] == "donnees_manquantes" and status["1.6"] == "manuel"
        assert status["5.5"] == "manuel"  # activité réglementée : information, pas une anomalie
        flag = next(f for f in client.get(f"/api/investigations/{inv_id}/redflags").json() if f["code"] == "CAPITAUX_PROPRES_MOITIE_CAPITAL")
        assert flag["textes"][0]["url"].startswith("https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI") and flag["a_verifier"]
        assert client.get(f"/api/investigations/{inv_id}/report.pdf").content[:4] == b"%PDF"


def test_linked_companies_accounts_are_read_in_the_same_search(monkeypatch):
    """Les comptes détaillés des sociétés liées sont lus d'office ; les organismes publics et la cible sont écartés."""
    import asyncio

    from app.connectors import registry
    from app.connectors.base import ConnectorResult
    from app.services.investigation import Investigator

    asked = []

    async def attachments(siren):
        asked.append(siren)
        return ConnectorResult(connector="inpi_rne", source_name="INPI", url="u", public_url=None, status_code=200, sha256="0", payload={},
                               data={"documents": [], "bilans_saisis": [bilan(2024, capital_social=100_000, capitaux_propres=1_000)]})

    monkeypatch.setattr(registry.inpi, "is_configured", lambda: True)
    monkeypatch.setattr(registry.inpi, "attachments", attachments)
    with SessionLocal() as db:
        n = net(db)
        root, linked, public, boss = n.company("CIBLE", root=True), n.company("LIEE"), n.company("REGIE", nj="4110"), n.person("PATRON")
        for c in (root, linked, public):
            n.link(boss, c)
        engine = Investigator(db, n.inv)
        engine.entities = {e.key: e for e in (root, linked, public, boss)}
        asyncio.run(engine.read_linked_accounts(root))
        assert asked == [linked.siren]
        assert [f.entity_id for f in n.flags("CAPITAUX_PROPRES_MOITIE_CAPITAL")] == [linked.id]


def test_indirect_findings_do_not_raise_a_point_alone():
    """Une hausse de charges externes ne suffit pas à signaler des management fees ou des loyers abusifs."""
    with SessionLocal() as db:
        n = net(db)
        root = n.company("CHARGES", root=True, saisis=[bilan(2023, chiffre_affaires=1_000_000, charges_externes=200_000),
                                                       bilan(2024, chiffre_affaires=1_000_000, charges_externes=400_000)])
        flags = detect_red_flags(db, n.inv, today=date(2026, 12, 22))
        points = {p["id"]: p for p in control_grid(n.inv, [root], flags, set())["points"]}
        assert points["3.6"]["statut"] == "signal"
        for pid in ("3.2", "3.3"):
            assert points[pid]["statut"] == "manuel" and points[pid]["signaux"]
