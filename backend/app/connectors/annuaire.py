"""API Recherche d'entreprises (Annuaire des entreprises, DINUM).

Gratuite, sans compte. Agrège Sirene (INSEE), RNE (INPI) et d'autres sources publiques.
Documentation : https://recherche-entreprises.api.gouv.fr/docs/
Limite publiée : 7 requêtes / seconde."""
from .base import Connector, ConnectorResult
from ..services.http import get_json
from ..services.normalize import valid_siren

BASE = "https://recherche-entreprises.api.gouv.fr"
PUBLIC = "https://annuaire-entreprises.data.gouv.fr/entreprise/{siren}"


class AnnuaireConnector(Connector):
    id = "annuaire"
    name = "Annuaire des entreprises (API Recherche d'entreprises)"
    description = (
        "Identité légale, siège, dirigeants (RNE), chiffre d'affaires et résultat publiés, "
        "labels et certifications, recherche de personnes par nom et date de naissance, recherche géographique."
    )
    homepage = "https://annuaire-entreprises.data.gouv.fr"
    access = "libre"
    limits = "7 requêtes/s, 25 résultats/page, 10 000 résultats max par recherche."
    categories = ("identite", "dirigeants", "finances")

    async def search(self, q: str, page: int = 1, per_page: int = 10) -> ConnectorResult:
        res, payload = await get_json(f"{BASE}/search", params={"q": q, "page": page, "per_page": per_page})
        return ConnectorResult.from_http(self, res, payload.get("results", []), payload=_trim(payload))

    async def get_company(self, siren: str) -> ConnectorResult | None:
        if not valid_siren(siren):  # l'API refuse les termes trop courts (HTTP 400) et chercherait les autres dans les noms
            return None
        res, payload = await get_json(f"{BASE}/search", params={"q": siren, "per_page": 5})
        match = next((r for r in payload.get("results", []) if r.get("siren") == siren), None)
        if not match:
            return None
        return ConnectorResult.from_http(self, res, match, payload=match, public_url=PUBLIC.format(siren=siren))

    async def search_person(
        self, nom: str, prenoms: str | None = None, date_naissance: str | None = None, page: int = 1
    ) -> ConnectorResult:
        """Retrouve les entreprises dont la personne est dirigeante (mandats).

        date_naissance au format AAAA-MM (mois/année publiés par le RNE) : on borne la
        recherche sur ce mois pour limiter les homonymes."""
        params = {"nom_personne": nom, "per_page": 25, "page": page, "type_personne": "dirigeant"}
        if prenoms:
            params["prenoms_personne"] = prenoms.split()[0]
        if date_naissance and len(date_naissance) >= 7:
            y, m = date_naissance[:4], date_naissance[5:7]
            params["date_naissance_personne_min"] = f"{y}-{m}-01"
            params["date_naissance_personne_max"] = f"{y}-{m}-{_last_day(int(y), int(m)):02d}"
        res, payload = await get_json(f"{BASE}/search", params=params)
        return ConnectorResult.from_http(self, res, payload.get("results", []), payload=_trim(payload))

    async def search_person_all(
        self, nom: str, prenoms: str | None = None, date_naissance: str | None = None, max_pages: int = 4
    ) -> ConnectorResult:
        """Toutes les sociétés (actives et cessées) où la personne figure comme dirigeant, sur plusieurs pages.
        Les dirigeants proviennent du Registre national des entreprises (INPI), repris par l'Annuaire."""
        first = await self.search_person(nom, prenoms, date_naissance, page=1)
        results = list(first.data)
        total_pages = (first.payload or {}).get("total_pages") or 1
        for page in range(2, min(total_pages, max_pages) + 1):
            more = await self.search_person(nom, prenoms, date_naissance, page=page)
            results.extend(more.data)
        first.data = results
        first.payload = {**(first.payload or {}), "pages_lues": min(total_pages, max_pages),
                         "sirens": [r.get("siren") for r in results]}
        return first

    async def near_point(self, lat: float, lon: float, radius_km: float = 0.05, page: int = 1) -> ConnectorResult:
        params = {"lat": lat, "long": lon, "radius": radius_km, "per_page": 25, "page": page}
        res, payload = await get_json(f"{BASE}/near_point", params=params)
        return ConnectorResult.from_http(self, res, payload.get("results", []), payload=_trim(payload))


def _last_day(year: int, month: int) -> int:
    import calendar

    return calendar.monthrange(year, month)[1]


def _trim(payload: dict) -> dict:
    """Garde une trace compacte de la réponse (identifiants et pagination)."""
    return {
        "total_results": payload.get("total_results"),
        "page": payload.get("page"),
        "total_pages": payload.get("total_pages"),
        "sirens": [r.get("siren") for r in payload.get("results", [])],
    }
