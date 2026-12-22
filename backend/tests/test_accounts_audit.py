"""Tests de l'audit des comptes déposés. Les documents ci-dessous sont des fixtures de test
synthétiques (aucune donnée réelle d'entreprise)."""
from datetime import date

from app.services.accounts_audit import cac_thresholds_exceeded, extract_pdf, reduce_bilan_saisi
from app.services.redflags import FlagBuilder, audit_accounts
from app.models import Entity, Investigation


def _saisi(conf="0", duree="12", he="120000", fj="900000"):
    return {"id": "x", "dateDepot": "2024-03-01", "deleted": False, "bilanSaisi": {
        "dateCloture": "2023-12-31", "typeBilan": "C",
        "bilan": {"identite": {"codeConfidentialite": conf, "dureeExerciceN": duree, "codeTypeBilan": "C"},
                  "detail": {"pages": [
                      {"numero": 2, "liasses": [{"code": "EE", "m1": "5000000", "m2": "4000000"}]},
                      {"numero": 3, "liasses": [{"code": "FJ", "m1": "800000", "m2": "100000", "m3": fj}]},
                      {"numero": 4, "liasses": [{"code": "HE", "m1": he, "m2": "0"}, {"code": "HN", "m1": "-20000"}]},
                  ]}}}}


def test_reduce_bilan_saisi_picks_year_n_columns():
    r = reduce_bilan_saisi(_saisi())
    assert r["postes"] == {"total_bilan": 5_000_000, "chiffre_affaires": 900_000, "charges_exc_gestion": 120_000, "resultat_net": -20_000}
    assert r["duree_mois"] == 12 and r["confidentialite"] is None


def test_pdf_text_markers(tmp_path):
    from weasyprint import HTML

    html = "<h1>Rapport du commissaire aux comptes sur les comptes annuels</h1>" + "<p>Texte de remplissage. </p>" * 30 + (
        "<p>Nous certifions, sous la réserve décrite ci-dessus, que les comptes annuels sont réguliers.</p>"
        "<p>Note 12 : dons et mécénat versés à des associations : 45 000 euros.</p>"
        "<p>Il existe une incertitude significative liée à la continuité d'exploitation.</p>")
    path = tmp_path / "comptes.pdf"
    HTML(string=html).write_pdf(str(path))
    out = extract_pdf(str(path))
    assert out["texte_exploitable"]
    for k in ("rapport_cac", "reserve", "dons", "continuite"):
        assert k in out["marqueurs"], k
    assert "signature" not in out["marqueurs"]


def test_audit_rules():
    inv = Investigation(id="i1", query="x")
    root = Entity(id="e1", investigation_id="i1", kind="company", key="company:1", label="SOCIETE TEST", is_root=True, data={
        "identite": {"tranche_effectif_salarie": "21"},
        "comptes_inpi": {"source_id": "s1", "bilans_saisis": [reduce_bilan_saisi(_saisi(conf="4", fj="9000000", he="600000"))],
                         "depots": [{"date": "2024-11-15", "date_cloture": "2023-12-31"}]},
        "audit_documents": [{"date_cloture": "2022-12-31", "source_id": "s2", "url": "u", "texte_exploitable": True,
                             "pages_total": 20, "pages_analysees": 20, "signature_numerique": False,
                             "marqueurs": {"dons": [{"page": 3, "extrait": "dons versés"}]}}],
    })
    fb = FlagBuilder(inv)
    audit_accounts(fb, root, [], [])
    codes = {f.code for f in fb.items}
    # CA 9 M€ et bilan 5 M€ : 2 seuils dépassés, aucun CAC connu
    assert {"CAC_ABSENT_SEUILS", "COMPTES_CONFIDENTIELS", "DEPOT_TARDIF", "CHARGES_EXCEPTIONNELLES_ELEVEES",
            "RAPPORT_CAC_ABSENT", "DONS_LIBERALITES"} <= codes, codes
    assert all(f.source_ids for f in fb.items)


def test_thresholds():
    assert len(cac_thresholds_exceeded(6e6, 11e6, None)) == 2
    assert cac_thresholds_exceeded(1e6, 1e6, 10) == []


def test_document_and_event_date_are_nullable():
    """Régression : un acte INPI sans date de dépôt faisait échouer toute l'investigation."""
    from app.models import Document, Event

    assert Document.__table__.c.date.nullable and Event.__table__.c.date.nullable


def _flux_saisi(cloture, cp, rn, prev_rn=None, capital="100000", fo=None, dv=None, tb="2000000", fj="3000000"):
    """Bilan saisi synthétique (liasse normale) avec les postes de flux."""
    passif = [{"code": "DA", "m1": capital}, {"code": "DL", "m1": cp}, {"code": "EE", "m1": tb}]
    if dv:
        passif.append({"code": "DV", "m1": dv})
    cr = [{"code": "FJ", "m3": fj}]
    if fo:
        cr.append({"code": "FO", "m1": fo})
    return {"id": cloture, "dateDepot": cloture, "bilanSaisi": {"dateCloture": cloture, "typeBilan": "C", "bilan": {
        "identite": {"codeConfidentialite": "0", "dureeExerciceN": "12", "codeTypeBilan": "C"},
        "detail": {"pages": [{"numero": 2, "liasses": passif}, {"numero": 3, "liasses": cr},
                             {"numero": 4, "liasses": [{"code": "HN", "m1": rn}]}]}}}}


def test_flows_dividends_subsidies_and_shareholder_loans():
    from app.services.accounts_audit import flows_series

    saisis = [reduce_bilan_saisi(_flux_saisi("2022-12-31", "1000000", "150000")),
              # 2023 : perte de 50 000 € et capitaux propres passés de 1 000 000 à 650 000 € -> 300 000 € sortis
              reduce_bilan_saisi(_flux_saisi("2023-12-31", "650000", "-50000", fo="400000", dv="900000"))]
    rows = flows_series(saisis)
    assert rows[0]["distribution_estimee"] is None
    last = rows[-1]
    assert last["distribution_estimee"] == 300_000 and last["resultat_precedent"] == 150_000
    assert last["subventions_pct_ca"] == 13.3 and last["dfd_pct_bilan"] == 45.0
    assert not last["distribution_indicative"]

    inv = Investigation(id="i2", query="x")
    root = Entity(id="e2", investigation_id="i2", kind="company", key="company:2", label="MEDIA TEST", is_root=True,
                  data={"comptes_inpi": {"source_id": "s1", "bilans_saisis": saisis}})
    fb = FlagBuilder(inv)
    audit_accounts(fb, root, [], [])
    flags = {f.code: f for f in fb.items}
    assert {"SUBVENTIONS_ELEVEES", "DISTRIBUTION_SUPERIEURE_RESULTAT", "FINANCEMENT_ASSOCIES_ELEVE"} <= set(flags)
    assert flags["DISTRIBUTION_SUPERIEURE_RESULTAT"].severity == "high"  # distribution pendant une perte


def test_flows_capital_change_marks_estimate_indicative():
    from app.services.accounts_audit import flows_series

    rows = flows_series([reduce_bilan_saisi(_flux_saisi("2022-12-31", "1000000", "100000")),
                         reduce_bilan_saisi(_flux_saisi("2023-12-31", "1300000", "100000", capital="500000"))])
    assert rows[-1]["distribution_estimee"] == 0 and rows[-1]["distribution_indicative"]
