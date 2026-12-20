"""BOAMP (DILA, open data) : avis de marchés publics, y compris les avis d'attribution (« résultats de marché »).

Complète les DECP : le BOAMP publie aussi les attributions en groupement et les marchés européens, avec le
nom des titulaires (pas de SIREN exploitable). La correspondance se fait donc sur la dénomination exacte, filtrée
localement : un titulaire au nom proche mais différent est écarté."""
from .base import Connector, ConnectorResult
from ..services.http import get_json

BASE = "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records"
FIELDS = "idweb,objet,dateparution,nomacheteur,titulaire,type_marche,procedure_libelle,famille_libelle,url_avis"


class BoampConnector(Connector):
    id = "boamp"
    name = "BOAMP – avis d'attribution de marchés publics (DILA)"
    description = "Résultats de marchés publics (titulaires, acheteurs, objets), y compris marchés européens et groupements."
    homepage = "https://www.boamp.fr"
    access = "libre"
    limits = "API Opendatasoft publique. Titulaires identifiés par leur nom seulement : correspondance exacte exigée."
    categories = ("marches_publics",)

    async def attributions(self, name: str, limit: int = 100) -> ConnectorResult:
        from ..services.sanctions import company_matches

        q = name.replace('"', " ").strip()
        where = f'nature="ATTRIBUTION" and search(titulaire, "{q}")'
        res, payload = await get_json(BASE, params={"where": where, "select": FIELDS, "order_by": "dateparution desc", "limit": limit})
        items = []
        for r in payload.get("results", []):
            tit = r.get("titulaire") or []
            if isinstance(tit, str):
                tit = [tit]
            if not any(company_matches(name, t) for t in tit):
                continue
            items.append({"date": r.get("dateparution"), "acheteur": r.get("nomacheteur"), "objet": (r.get("objet") or "")[:300],
                          "titulaires": sorted(set(tit))[:8], "groupement": len(set(tit)) > 1, "type": r.get("type_marche"),
                          "procedure": r.get("procedure_libelle"), "famille": r.get("famille_libelle"), "url": r.get("url_avis")})
        acheteurs: dict[str, int] = {}
        for it in items:
            acheteurs[it["acheteur"]] = acheteurs.get(it["acheteur"], 0) + 1
        data = {"recherche": name, "total_api": payload.get("total_count", 0), "retenus": len(items), "avis": items[:50],
                "principaux_acheteurs": sorted(acheteurs.items(), key=lambda kv: -kv[1])[:10],
                "en_groupement": sum(1 for i in items if i["groupement"])}
        return ConnectorResult.from_http(self, res, data, payload={"where": where, "total": payload.get("total_count")},
                                         public_url=f"https://www.boamp.fr/pages/recherche/?q={q}")
