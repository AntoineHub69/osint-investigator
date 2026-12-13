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
