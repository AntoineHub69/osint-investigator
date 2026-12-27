"""Judilibre (Cour de cassation) via PISTE.

Gratuit, nécessite un compte PISTE (https://piste.gouv.fr) avec souscription à l'API
Judilibre et une application OAuth (client_id / client_secret).
Les décisions sont pseudonymisées pour les personnes physiques : la recherche est donc
pertinente pour les personnes morales (dénomination) et non pour les dirigeants."""
import time

from ..config import get_settings
from ..services.http import get_json, json_with, request
from ..services.qualify import qualify_text
from .base import Connector, ConnectorResult

OAUTH = "https://oauth.piste.gouv.fr/api/oauth/token"
BASE = "https://api.piste.gouv.fr/cassation/judilibre/v1.0"
_token: dict = {"value": None, "expires": 0.0}


async def piste_token() -> str:
    s = get_settings()
    if _token["value"] and _token["expires"] > time.time():
        return _token["value"]
    res = await request(
        "POST", OAUTH,
        data={"grant_type": "client_credentials", "client_id": s.piste_client_id,
              "client_secret": s.piste_client_secret, "scope": "openid"},
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        use_cache=False, validate=json_with("access_token"),
    )
    payload = res.json()
    _token["value"] = payload["access_token"]
    _token["expires"] = time.time() + int(payload.get("expires_in", 3600)) - 60
    return _token["value"]


class JudilibreConnector(Connector):
    id = "judilibre"
    name = "Judilibre – Cour de cassation (PISTE)"
    description = "Décisions de justice publiques (Cour de cassation, cours d'appel, tribunaux judiciaires) en open data."
    homepage = "https://www.courdecassation.fr/acces-rapide-judilibre"
    signup_url = "https://piste.gouv.fr"
    access = "compte_gratuit"
    limits = "Quotas PISTE par application ; décisions pseudonymisées (personnes physiques)."
    categories = ("judiciaire",)

    def is_configured(self) -> bool:
        s = get_settings()
        return bool(s.piste_client_id and s.piste_client_secret)

    async def search(self, terms: str, page_size: int = 20) -> ConnectorResult:
        self.require_configured()
        token = await piste_token()
        res, payload = await get_json(
            f"{BASE}/search",
            params={"query": f'"{terms}"', "page_size": page_size, "resolve_references": "true", "sort": "date", "order": "desc"},
            headers={"Authorization": f"Bearer {token}"},
        )
        out = []
        for r in payload.get("results", []) or []:
            text = " ".join(r.get("highlights", {}).get("text", []) or []) + " " + (r.get("summary") or "")
            q = qualify_text(text, is_court_decision=True, solution=r.get("solution"))
            out.append(
                {
                    "id": r.get("id"),
                    "title": f"{r.get('jurisdiction', 'Cour de cassation')} – {r.get('chamber', '')} – n° {r.get('number', '')}".strip(),
                    "date": r.get("decision_date"),
                    "solution": r.get("solution"),
                    "summary": r.get("summary"),
                    "excerpt": text.strip()[:800],
                    "url": f"https://www.courdecassation.fr/decision/{r.get('id')}",
                    "qualification": q["qualification"],
                    "keywords": q["keywords"],
                }
            )
        return ConnectorResult.from_http(self, res, out, payload={"query": terms, "total": payload.get("total")})
