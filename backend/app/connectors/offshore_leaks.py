"""Offshore Leaks Database du Consortium international des journalistes d'investigation (ICIJ).

Base publique et gratuite réunissant les entités, dirigeants, bénéficiaires et intermédiaires cités dans Offshore Leaks,
Panama Papers, Bahamas Leaks, Paradise Papers et Pandora Papers. L'API de rapprochement (W3C Reconciliation 0.2) reçoit
25 noms par requête ; la fiche de chaque nom retenu donne le pays et l'enquête d'origine.
Licence ODbL (base) et CC BY-SA 3.0 (contenu) : l'ICIJ doit être cité."""
from __future__ import annotations

from ..services.http import HttpError, HttpResult, request
from .base import Connector, ConnectorResult

BASE = "https://offshoreleaks.icij.org"
BATCH = 25


def node_url(node_id: str) -> str:
    return f"{BASE}/nodes/{node_id}"


def valid_id(node_id) -> bool:
    s = str(node_id or "")
    return s.isascii() and s.isdigit() and len(s) <= 20


def parse_batch(payload, keys: list[str]) -> dict[str, list[dict]]:
    """Candidats par requête. Une requête sans liste « result » n'a pas reçu de réponse : c'est une erreur, pas « aucun résultat »."""
    out = {}
    for k in keys:
        answer = payload.get(k) if isinstance(payload, dict) else None
        if not isinstance(answer, dict) or not isinstance(answer.get("result"), list):
            raise ValueError(f"réponse sans résultat pour {k}")
        out[k] = []
        for c in answer["result"]:
            if not isinstance(c, dict) or not valid_id(c.get("id")) or not c.get("name"):
                continue
            types = c.get("types") or c.get("type") or []
            names = [t.get("name") if isinstance(t, dict) else str(t) for t in (types if isinstance(types, list) else [types])]
            out[k].append({"id": str(c["id"]), "nom": str(c["name"]), "score": c.get("score"),
                           "type": next((n for n in names if n and n != "Node"), None), "description": c.get("description")})
    return out


def _values(v) -> list[str]:
    items = v if isinstance(v, list) else [v]
    return [str(x).strip() for x in items if x not in (None, "")]


def parse_node(payload: dict) -> dict:
    """Pays, enquête d'origine et dates d'une fiche. Chaque propriété peut être une valeur ou une liste."""
    p = payload.get("properties") if isinstance(payload.get("properties"), dict) else payload
    codes = [c.strip().upper() for v in _values(p.get("country_codes")) for c in v.replace(",", ";").split(";") if c.strip()]
    first = lambda k: next(iter(_values(p.get(k))), None)  # noqa: E731
    return {"pays": list(dict.fromkeys(codes)), "enquete": first("data_source") or first("sourceID"), "juridiction": first("jurisdiction"),
            "statut": first("status"), "creation": first("incorporation_date"), "donnees_jusqu_au": first("valid_until"), "note": first("note")}


class OffshoreLeaksConnector(Connector):
    id = "offshore_leaks"
    name = "Offshore Leaks (ICIJ)"
    description = ("Sociétés offshore, dirigeants, bénéficiaires et intermédiaires cités dans Offshore Leaks, Panama Papers, "
                   "Bahamas Leaks, Paradise Papers et Pandora Papers.")
    homepage = BASE
    access = "libre"
    limits = "25 noms par requête, sans compte ni quota publié. Licence ODbL / CC BY-SA 3.0 : citer l'ICIJ."
    categories = ("fuites", "offshore")

    async def match(self, names: list[str]) -> ConnectorResult:
        """Candidats de la base pour chaque nom, dans l'ordre reçu : data = {nom: [candidats]}."""
        found: dict[str, list[dict]] = {}
        last = None
        for i in range(0, len(names), BATCH):
            queries = {f"q{j}": {"query": n} for j, n in enumerate(names[i:i + BATCH])}
            keys = list(queries)

            def readable(res: HttpResult) -> bool:
                try:
                    parse_batch(res.json(), keys)
                except ValueError:
                    return False
                return True

            res = await request("POST", f"{BASE}/api/v1/reconcile", json_body={"queries": queries}, ok_statuses=(200, 201), validate=readable)
            batch = parse_batch(res.json(), keys)
            found.update({q["query"]: batch[k] for k, q in queries.items()})
            if last is None or res.copy_reason or (not last.copy_reason and res.fetched_at < last.fetched_at):
                last = res  # la réponse la plus ancienne, ou la copie de secours, date l'ensemble
        if last is None:
            raise HttpError("Aucun nom à rechercher", None, BASE)
        return ConnectorResult.from_http(self, last, found, payload={"noms": len(names), "candidats": sum(map(len, found.values()))}, public_url=BASE)

    async def node(self, node_id: str) -> ConnectorResult:
        def readable(res: HttpResult) -> bool:
            try:
                return isinstance(res.json(), dict)
            except ValueError:
                return False

        res = await request("GET", f"{BASE}/api/v1/rest/nodes/{node_id}", validate=readable)
        data = parse_node(res.json())
        return ConnectorResult.from_http(self, res, data, payload=data, public_url=node_url(node_id))
