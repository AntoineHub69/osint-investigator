"""API Sirene de l'INSEE.

Gratuite mais nécessite un compte sur https://portail-api.insee.fr (souscription à l'API
Sirene, plan « public ») qui fournit une clé d'intégration. Limite : 30 requêtes / minute.
Apporte l'historique complet de l'unité légale (périodes : dénomination, activité, état)
et la liste de tous les établissements, ouverts comme fermés."""
from ..config import get_settings
from ..services.http import get_json
from .base import Connector, ConnectorResult

BASE = "https://api.insee.fr/api-sirene/3.11"
MAX_ETABLISSEMENTS = 100
CHAMPS_ETAB = ",".join([
    "siret", "dateCreationEtablissement", "etablissementSiege", "trancheEffectifsEtablissement",
    "etatAdministratifEtablissement", "activitePrincipaleEtablissement", "enseigne1Etablissement",
    "numeroVoieEtablissement", "typeVoieEtablissement", "libelleVoieEtablissement",
    "codePostalEtablissement", "libelleCommuneEtablissement",
])


class InseeSireneConnector(Connector):
    id = "insee_sirene"
    name = "INSEE – API Sirene"
    description = "Historique de l'unité légale (périodes) et liste exhaustive des établissements avec dates."
    homepage = "https://portail-api.insee.fr"
    signup_url = "https://portail-api.insee.fr"
    access = "compte_gratuit"
    limits = "30 requêtes/minute (plan public)."
    categories = ("identite", "etablissements", "historique")

    def is_configured(self) -> bool:
        return bool(get_settings().insee_api_key)

    def _headers(self):
        return {"X-INSEE-Api-Key-Integration": get_settings().insee_api_key or ""}

    async def unite_legale(self, siren: str) -> ConnectorResult:
        self.require_configured()
        res, payload = await get_json(f"{BASE}/siren/{siren}", headers=self._headers())
        ul = payload.get("uniteLegale", {})
        periodes = [
            {
                "date_debut": p.get("dateDebut"),
                "date_fin": p.get("dateFin"),
                "etat": p.get("etatAdministratifUniteLegale"),
                "denomination": p.get("denominationUniteLegale") or p.get("nomUniteLegale"),
                "activite": p.get("activitePrincipaleUniteLegale"),
                "categorie_juridique": p.get("categorieJuridiqueUniteLegale"),
                "employeur": p.get("caractereEmployeurUniteLegale"),
                "changements": [
                    k.replace("changement", "").replace("UniteLegale", "")
                    for k, v in p.items()
                    if k.startswith("changement") and v
                ],
            }
            for p in ul.get("periodesUniteLegale", [])
        ]
        data = {
            "siren": siren,
            "date_creation": ul.get("dateCreationUniteLegale"),
            "tranche_effectifs": ul.get("trancheEffectifsUniteLegale"),
            "annee_effectifs": ul.get("anneeEffectifsUniteLegale"),
            "categorie_entreprise": ul.get("categorieEntreprise"),
            "nombre_periodes": ul.get("nombrePeriodesUniteLegale"),
            "periodes": periodes,
        }
        return ConnectorResult.from_http(self, res, data, payload={"siren": siren, "nombre_periodes": len(periodes)})

    async def etablissements(self, siren: str) -> ConnectorResult:
        self.require_configured()
        res, payload = await get_json(
            f"{BASE}/siret",
            params={"q": f"siren:{siren}", "nombre": MAX_ETABLISSEMENTS, "champs": CHAMPS_ETAB,
                    },
            headers=self._headers(),
        )
        total = (payload.get("header") or {}).get("total")
        out = []
        for e in payload.get("etablissements", []):
            a = e.get("adresseEtablissement", {}) or {}
            periods = e.get("periodesEtablissement", []) or []
            current = periods[0] if periods else {}
            out.append(
                {
                    "siret": e.get("siret"),
                    "date_creation": e.get("dateCreationEtablissement"),
                    "est_siege": e.get("etablissementSiege"),
                    "etat": current.get("etatAdministratifEtablissement"),
                    "date_debut_etat": current.get("dateDebut"),
                    "activite": current.get("activitePrincipaleEtablissement"),
                    "enseigne": current.get("enseigne1Etablissement"),
                    "tranche_effectifs": e.get("trancheEffectifsEtablissement"),
                    "adresse": " ".join(
                        str(a.get(k))
                        for k in (
                            "numeroVoieEtablissement", "typeVoieEtablissement", "libelleVoieEtablissement",
                            "codePostalEtablissement", "libelleCommuneEtablissement",
                        )
                        if a.get(k)
                    ),
                    "periodes": [
                        {"date_debut": p.get("dateDebut"), "date_fin": p.get("dateFin"), "etat": p.get("etatAdministratifEtablissement")}
                        for p in periods
                    ],
                }
            )
        del payload
        return ConnectorResult.from_http(self, res, out, payload={"siren": siren, "count": len(out), "total": total})
