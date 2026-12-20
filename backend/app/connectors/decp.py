"""Données essentielles de la commande publique (DECP) : marchés publics attribués.

Source libre et gratuite (Ministère de l'Économie, data.economie.gouv.fr), sans compte.
Jeu « decp-v3-marches-valides » : marchés publiés au format réglementaire en vigueur ; les
marchés anciens ou non publiés par l'acheteur n'y figurent pas."""
from ..services.http import get_json
from .base import Connector, ConnectorResult

BASE = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/decp-v3-marches-valides/records"


class DecpConnector(Connector):
    id = "decp"
    name = "DECP – marchés publics (data.economie.gouv.fr)"
    description = "Marchés publics attribués à l'entreprise (titulaire ou co-titulaire) : acheteur, objet, montant, procédure."
    homepage = "https://data.economie.gouv.fr/explore/dataset/decp-v3-marches-valides/"
    access = "libre"
    limits = "API Opendatasoft publique ; couverture selon les publications des acheteurs."
    categories = ("marches_publics",)

    async def marches(self, siren: str, limit: int = 30) -> ConnectorResult:
        lo, hi = int(siren) * 100000, (int(siren) + 1) * 100000
        # Titulaire principal (champ numérique). Les co-titulaires d'un groupement ne sont pas interrogeables
        # de façon fiable dans ce jeu (types hétérogènes) : limite signalée dans l'interface.
        where = f"titulaire_id_1 >= {lo} and titulaire_id_1 < {hi}"
        fields = "id,datenotification,montant,objet,acheteur_nom,acheteur_id,procedure,nature,dureemois"
        res, payload = await get_json(BASE, params={"where": where, "order_by": "datenotification desc", "limit": limit,
                                                     "select": fields})
        _, agg = await get_json(BASE, params={"where": where, "select": "count(*) as n, sum(montant) as total",
                                              "group_by": "nature"})
        items = payload.get("results", [])
        return ConnectorResult.from_http(
            self, res,
            {"total": payload.get("total_count", 0), "par_nature": agg.get("results", []), "marches": items},
            payload={"siren": siren, "total": payload.get("total_count", 0)},
            public_url=f"https://data.economie.gouv.fr/explore/dataset/decp-v3-marches-valides/table/?q={siren}",
        )
