"""Ratios financiers INPI / Banque de France (BCE) – data.economie.gouv.fr.

Jeu de données ouvert « ratios_inpi_bce » : agrégats et ratios calculés à partir des
comptes annuels déposés au RNE (hors comptes confidentiels). Gratuit, sans compte."""
from .base import Connector, ConnectorResult
from ..services.http import get_json

BASE = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/ratios_inpi_bce/records"

FIELDS = {
    "chiffre_d_affaires": ("Chiffre d'affaires", "eur"),
    "marge_brute": ("Marge brute", "eur"),
    "ebe": ("EBE", "eur"),
    "ebit": ("Résultat d'exploitation (EBIT)", "eur"),
    "resultat_net": ("Résultat net", "eur"),
    "taux_d_endettement": ("Taux d'endettement", "pct"),
    "ratio_de_liquidite": ("Ratio de liquidité", "ratio"),
    "ratio_de_vetuste": ("Ratio de vétusté", "pct"),
    "autonomie_financiere": ("Autonomie financière (CP / total bilan)", "pct"),
    "poids_bfr_exploitation_sur_ca": ("BFR d'exploitation / CA", "pct"),
    "poids_bfr_exploitation_sur_ca_jours": ("BFR d'exploitation (jours de CA)", "jours"),
    "couverture_des_interets": ("Couverture des intérêts", "ratio"),
    "caf_sur_ca": ("CAF / CA", "pct"),
    "capacite_de_remboursement": ("Capacité de remboursement (années)", "ratio"),
    "marge_ebe": ("Marge d'EBE", "pct"),
    "resultat_courant_avant_impots_sur_ca": ("RCAI / CA", "pct"),
    "rotation_des_stocks_jours": ("Rotation des stocks (jours)", "jours"),
    "credit_clients_jours": ("Crédit clients (jours)", "jours"),
    "credit_fournisseurs_jours": ("Crédit fournisseurs (jours)", "jours"),
}


class RatiosConnector(Connector):
    id = "ratios_inpi_bce"
    name = "Ratios financiers INPI / BCE (data.economie.gouv.fr)"
    description = "Comptes annuels publics : CA, marge brute, EBE, EBIT, résultat net, endettement, autonomie financière, BFR…"
    homepage = "https://data.economie.gouv.fr/explore/dataset/ratios_inpi_bce/"
    access = "libre"
    limits = "Comptes confidentiels exclus. Mise à jour périodique (décalage de plusieurs mois)."
    categories = ("finances",)

    async def financials(self, siren: str) -> ConnectorResult:
        res, payload = await get_json(
            BASE, params={"where": f'siren="{siren}"', "order_by": "date_cloture_exercice desc", "limit": 100}
        )
        rows = payload.get("results", [])
        # Plusieurs bilans peuvent exister pour un exercice : C = comptes sociaux complets,
        # S = simplifiés, K = consolidés (groupe). On retient le bilan social (C, puis S) comme
        # référence et on conserve le consolidé à part.
        by_year: dict[str, dict] = {}
        for row in rows:
            key = row.get("date_cloture_exercice")
            if not key:
                continue
            entry = by_year.setdefault(key, {"social": None, "consolidated": None})
            if row.get("type_bilan") == "K":
                entry["consolidated"] = row
            elif entry["social"] is None or row.get("type_bilan") == "C":
                entry["social"] = row

        def metrics(row):
            return {f: row.get(f) for f in FIELDS if row and row.get(f) is not None} if row else None

        data = []
        for k, v in sorted(by_year.items(), reverse=True):
            main = v["social"] or v["consolidated"]
            data.append(
                {
                    "date_cloture_exercice": k,
                    "type_bilan": main.get("type_bilan"),
                    "confidentiality": main.get("confidentiality"),
                    "metrics": metrics(main),
                    "consolidated": metrics(v["consolidated"]) if v["social"] else None,
                }
            )
        return ConnectorResult.from_http(
            self, res, data, payload={"siren": siren, "rows": rows}, public_url=f"{self.homepage}?q={siren}"
        )
