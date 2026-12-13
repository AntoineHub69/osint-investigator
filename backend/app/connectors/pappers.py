"""Pappers – fournisseur commercial (PAYANT au-delà d'un crédit d'essai).

Désactivé par défaut. Exemple d'extension de l'architecture : il suffit de renseigner
PAPPERS_API_KEY pour que le moteur l'utilise en complément des sources publiques.
Infogreffe suit le même modèle (API commerciale, contrat requis) : non intégré tant
qu'aucun accès n'est fourni."""
from ..config import get_settings
from ..services.http import get_json
from .base import Connector, ConnectorResult

BASE = "https://api.pappers.fr/v2"


class PappersConnector(Connector):
    id = "pappers"
    name = "Pappers (payant)"
    description = "Données consolidées (représentants, bénéficiaires effectifs selon droits, finances). Service commercial."
    homepage = "https://www.pappers.fr/api"
    signup_url = "https://www.pappers.fr/api"
    access = "payant"
    limits = "Facturation au jeton selon l'offre Pappers. Non nécessaire au fonctionnement de base."
    categories = ("identite", "dirigeants", "finances")
    enabled_by_default = False

    def is_configured(self) -> bool:
        return bool(get_settings().pappers_api_key)

    async def company(self, siren: str) -> ConnectorResult:
        self.require_configured()
        res, payload = await get_json(
            f"{BASE}/entreprise", params={"siren": siren, "api_token": get_settings().pappers_api_key}
        )
        data = {
            "representants": payload.get("representants", []),
            "beneficiaires_effectifs": payload.get("beneficiaires_effectifs", []),
            "finances": payload.get("finances", []),
        }
        res.url = res.url.split("api_token=")[0] + "api_token=***"
        return ConnectorResult.from_http(self, res, data, payload={"siren": siren})
