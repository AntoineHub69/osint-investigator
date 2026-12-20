"""Audit financier pluriannuel (5 derniers exercices disponibles)."""
from ..connectors.ratios import FIELDS
from ..models import Financial
from .normalize import TRANCHES_EFFECTIFS

KEY_METRICS = ["chiffre_d_affaires", "marge_brute", "ebe", "ebit", "resultat_net"]
RATIO_METRICS = [
    "marge_ebe", "caf_sur_ca", "resultat_courant_avant_impots_sur_ca", "autonomie_financiere", "taux_d_endettement",
    "ratio_de_liquidite", "capacite_de_remboursement", "couverture_des_interets", "poids_bfr_exploitation_sur_ca_jours",
    "credit_clients_jours", "credit_fournisseurs_jours", "rotation_des_stocks_jours",
]


def comparable_rows(rows: list[Financial]) -> tuple[list[Financial], str]:
    """Ne compare que des bilans de même nature : comptes sociaux (C/S) si disponibles,
    sinon comptes consolidés (K). Mélanger les deux fausserait les évolutions."""
    rows = sorted(rows, key=lambda r: r.fiscal_year_end)
    social = [r for r in rows if (r.metrics or {}).get("_type_bilan") in ("C", "S", None)]
    if social:
        return social, "social"
    return rows, "consolide"


def analyze(rows: list[Financial], identite: dict | None = None, years: int = 5) -> dict:
    rows, perimetre = comparable_rows(rows)
    rows = rows[-years:]
    series = []
    for r in rows:
        m = r.metrics or {}
        item = {"exercice": r.fiscal_year_end.isoformat(), "annee": r.fiscal_year_end.year,
                "type_bilan": m.get("_type_bilan"), "source_id": r.source_id}
        for k in KEY_METRICS + RATIO_METRICS:
            item[k] = m.get(k)
        ca, rn = m.get("chiffre_d_affaires"), m.get("resultat_net")
        item["marge_nette"] = round(rn / ca * 100, 2) if ca and rn is not None else None
        item["consolide"] = m.get("_consolide")
        series.append(item)
    alertes_donnees = []
    for prev, cur in zip(series, series[1:]):
        keys = [k for k in KEY_METRICS if cur.get(k) is not None]
        if keys and all(prev.get(k) == cur.get(k) for k in keys):
            alertes_donnees.append(
                f"Exercices {prev['annee']} et {cur['annee']} strictement identiques dans la source : "
                "doublon probable du jeu ouvert, à vérifier sur les comptes déposés."
            )
    growth = []
    for prev, cur in zip(series, series[1:]):
        g = {"exercice": cur["exercice"]}
        for k in KEY_METRICS:
            a, b = prev.get(k), cur.get(k)
            g[k] = round((b - a) / abs(a) * 100, 1) if a not in (None, 0) and b is not None else None
        growth.append(g)
    cagr = None
    if len(series) >= 2:
        a, b = series[0].get("chiffre_d_affaires"), series[-1].get("chiffre_d_affaires")
        n = series[-1]["annee"] - series[0]["annee"]
        if a and b and a > 0 and b > 0 and n > 0:
            cagr = round(((b / a) ** (1 / n) - 1) * 100, 2)
    tendances = trends(series)
    effectifs = None
    if identite:
        t = TRANCHES_EFFECTIFS.get(identite.get("tranche_effectif_salarie") or "")
        if t:
            effectifs = {"code": identite.get("tranche_effectif_salarie"), "libelle": t[2], "min": t[0], "max": t[1],
                         "annee": identite.get("annee_tranche_effectif_salarie")}
    ca_par_salarie = None
    if effectifs and series and series[-1].get("chiffre_d_affaires") and effectifs["min"]:
        mid = (effectifs["min"] + (effectifs["max"] or effectifs["min"])) / 2
        ca_par_salarie = round(series[-1]["chiffre_d_affaires"] / mid)
    return {
        "series": series,
        "perimetre": perimetre,
        "alertes_donnees": alertes_donnees,
        "croissance": growth,
        "tcam_ca": cagr,
        "tendances": tendances,
        "effectifs": effectifs,
        "ca_par_salarie_estime": ca_par_salarie,
        "libelles": {k: v[0] for k, v in FIELDS.items()} | {"marge_nette": "Marge nette"},
        "unites": {k: v[1] for k, v in FIELDS.items()} | {"marge_nette": "pct"},
        "disponibilite": {
            "capitaux_propres": "Montant absolu non publié en open data : approché par l'autonomie financière (%). "
                                "Disponible dans les comptes PDF via l'INPI (compte gratuit).",
            "tresorerie": "Non publiée en open data : approchée par le ratio de liquidité ; détail dans les comptes PDF INPI.",
            "endettement": "Taux d'endettement (%) publié ; montant absolu dans les comptes PDF INPI.",
        },
    }


TREND_LABELS = {"chiffre_d_affaires": "Chiffre d'affaires", "ebe": "EBE", "resultat_net": "Résultat net",
                "marge_ebe": "Marge d'EBE", "marge_nette": "Marge nette", "autonomie_financiere": "Autonomie financière",
                "taux_d_endettement": "Taux d'endettement", "ratio_de_liquidite": "Liquidité",
                "poids_bfr_exploitation_sur_ca_jours": "BFR (jours de CA)", "credit_clients_jours": "Délai clients"}
# True : une hausse est favorable ; False : une hausse est défavorable
TREND_GOOD_UP = {"chiffre_d_affaires": True, "ebe": True, "resultat_net": True, "marge_ebe": True, "marge_nette": True,
                 "autonomie_financiere": True, "taux_d_endettement": False, "ratio_de_liquidite": True,
                 "poids_bfr_exploitation_sur_ca_jours": False, "credit_clients_jours": False}


def trends(series: list[dict]) -> list[dict]:
    """Lecture pluriannuelle : sens de l'évolution de chaque indicateur sur la période et régularité."""
    out = []
    if len(series) < 3:
        return out
    for k, label in TREND_LABELS.items():
        pts = [(s["annee"], s.get(k)) for s in series if s.get(k) is not None]
        if len(pts) < 3:
            continue
        ups = sum(1 for (_, a), (_, b) in zip(pts, pts[1:]) if b > a)
        downs = sum(1 for (_, a), (_, b) in zip(pts, pts[1:]) if b < a)
        steps = len(pts) - 1
        first, last = pts[0][1], pts[-1][1]
        if ups == steps:
            sens = "hausse continue"
        elif downs == steps:
            sens = "baisse continue"
        elif last > first and ups > downs:
            sens = "hausse irrégulière"
        elif last < first and downs > ups:
            sens = "baisse irrégulière"
        else:
            sens = "stable ou erratique"
        favorable = None
        if "hausse" in sens:
            favorable = TREND_GOOD_UP[k]
        elif "baisse" in sens:
            favorable = not TREND_GOOD_UP[k]
        var = round((last - first) / abs(first) * 100, 1) if first not in (0, None) else None
        out.append({"indicateur": k, "libelle": label, "sens": sens, "favorable": favorable,
                    "de": first, "a": last, "periode": f"{pts[0][0]}-{pts[-1][0]}", "variation_pct": var,
                    "hausses": ups, "baisses": downs})
    return out
