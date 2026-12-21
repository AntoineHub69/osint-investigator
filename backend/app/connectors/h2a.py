"""Haute autorité de l'audit (H2A, ex-H3C) : décisions de sanction visant les commissaires aux comptes.

La H2A publie sur h2a-france.org (WordPress, API REST publique et sans compte) :
- les décisions de sa Commission des sanctions (depuis 2024) ;
- les décisions de la formation restreinte du H3C (2018-2023), qui jugeait auparavant ces dossiers ;
- les accords de composition administrative homologués (sanction négociée).

Toutes les publications (environ 700, dont 150 décisions) sont listées en 8 requêtes, mises en cache 24 h,
puis filtrées et croisées localement avec l'investigation (voir services/h2a.py).

Périmètre : la H2A ne sanctionne que les commissaires aux comptes (personnes physiques) et les sociétés de
commissariat aux comptes. Un dirigeant d'entreprise qui n'est pas CAC n'y figurera jamais : ne rien trouver
n'est pas une absence de condamnation."""
from __future__ import annotations

import html
import json
import re
from datetime import date
from urllib.parse import urlencode

from ..services.http import request
from .base import Connector, ConnectorResult

H2A_BASE = "https://h2a-france.org"
API = f"{H2A_BASE}/wp-json/wp/v2"
DAY = 24 * 3600
# Catégories WordPress (taxonomie « type_publication ») : formation restreinte, commission des sanctions, accords
TAX_FORMATION_RESTREINTE, TAX_COMMISSION, TAX_ACCORD = 70, 118, 119
DECISION_TAX = {TAX_FORMATION_RESTREINTE, TAX_COMMISSION, TAX_ACCORD}

PAGES = {
    "commission": f"{H2A_BASE}/commission-des-sanctions/decisions-de-la-commission-des-sanctions/",
    "formation_restreinte": f"{H2A_BASE}/commission-des-sanctions/decisions-de-la-formation-restreinte/",
    "accords": f"{H2A_BASE}/commission-des-sanctions/accords-de-compositions-administratives/",
}

MONTHS = {m: i for i, m in enumerate(("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
                                      "septembre", "octobre", "novembre", "decembre"), 1)}


def search_url(name: str) -> str:
    """Recherche préremplie sur le site de la H2A (résultats affichés par le navigateur)."""
    return f"{H2A_BASE}/?" + urlencode({"s": name})


def _clean(text: str | None) -> str:
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or "")).replace("\xa0", " ").replace("’", "'")
    return re.sub(r"\s+", " ", text).strip()


def _fold(text: str) -> str:
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", text.lower()) if not unicodedata.combining(c))


def is_decision(pub: dict) -> bool:
    title = _clean((pub.get("title") or {}).get("rendered"))
    t = _fold(title)
    if any(w in t for w in ("publicite", "amenageant", "reunion", "colloque", "reglement interieur", "vademecum", "nomination")):
        return False
    if DECISION_TAX & set(pub.get("type_publication") or []):
        return True
    return bool(re.match(r"^(decision de la (formation restreinte|commission des sanctions)|decision a l'egard|accord de composition)", t))


def instance_of(pub: dict, title: str) -> str:
    t, taxes = _fold(title), set(pub.get("type_publication") or [])
    if TAX_ACCORD in taxes or t.startswith("accord de composition"):
        return "Accord de composition administrative homologué (H2A)"
    if "formation restreinte" in t or TAX_FORMATION_RESTREINTE in taxes or (pub.get("date") or "") < "2024":
        return "Formation restreinte du H3C"
    return "Commission des sanctions de la H2A"


_PERSON_START = r"(?:de |d')?(?:M\.|Mme|Mlle|MM\.|Monsieur|Madame|la soci[ée]t[ée]|les soci[ée]t[ée]s|soci[ée]t[ée])"


def visees(title: str) -> list[str]:
    """Personnes et cabinets nommés dans le titre (« à l'égard de M. X et la société Y »)."""
    m = re.search(r"(?:[àa] l'[ée]gard (?:de |d')|conclu avec )(.+)$", title, flags=re.I)
    if not m:
        return []
    rest = m.group(1).strip(" .")
    if re.match(r"(un|une|deux|trois|des) (commissaire|soci)", rest, flags=re.I):
        return []  # décision anonymisée
    # « et » ne sépare deux visés que s'il précède une civilité ou « la société » (« Léo Jégard et Associés » reste entier)
    parts = re.split(rf",\s*|\s+et\s+(?={_PERSON_START})", rest)
    out = []
    for p in parts:
        p = re.sub(r"^(de |d')", "", p.strip(" ,."), flags=re.I).strip()
        if p and not re.fullmatch(r"(et )?autres?", p, flags=re.I):
            out.append(p)
    return out


def decision_date(description: str) -> str | None:
    m = re.search(r"\b[Ll]e (\d{1,2})(?:er)? ([a-zéèûô]+) (\d{4})", description)
    if m and _fold(m.group(2)) in MONTHS:
        try:
            return date(int(m.group(3)), MONTHS[_fold(m.group(2))], int(m.group(1))).isoformat()
        except ValueError:
            return None
    return None


def reference(pdfs: list[str]) -> str | None:
    for url in pdfs:
        name = url.rsplit("/", 1)[-1]
        m = re.search(r"\b(CS|FR)[-_ ]?(\d{4})[-_ ](\d{2})(?:[-_ ]?(S)\b)?", name, flags=re.I)
        if m:
            return f"{m.group(1).upper()} {m.group(2)}-{m.group(3)}" + (" S" if m.group(4) else "")
        m = re.search(r"ref[_ -]?(\d{4})[-_](\d{2})", name, flags=re.I)
        if m:
            return f"{m.group(1)}-{m.group(2)}"
    return None


NATURES = [
    ("radiation", r"radiation"),
    ("interdiction d'exercer", r"interdiction (?:temporaire )?d'exercer|interdiction pour une dur[ée]e"),
    ("suspension", r"suspension"),
    ("blâme", r"bl[âa]me"),
    ("avertissement", r"avertissement"),
    ("sanction pécuniaire", r"sanction p[ée]cuniaire"),
    ("sursis", r"assortie? du sursis|int[ée]gralement assortie"),
    ("mise hors de cause", r"hors de cause"),
    ("faute sans sanction", r"ne pas lui infliger|aucune sanction"),
    ("sursis à statuer", r"surs[e]?oir [àa] statuer"),
]
PUNITIVE = {"radiation", "interdiction d'exercer", "suspension", "blâme", "avertissement", "sanction pécuniaire"}


def natures(text: str) -> list[str]:
    return [label for label, rx in NATURES if re.search(rx, text, flags=re.I)]


def amounts(text: str) -> list[str]:
    return [re.sub(r"\s+", " ", m).strip() for m in re.findall(r"(\d{1,3}(?:[ .\u202f]\d{3})+|\d+)\s*(?:€|euros)", text)]


def summary_of(description: str) -> str:
    """Résumé publié par la H2A, sans la mention standard des voies de recours."""
    return re.split(r"\s*Conform[ée]ment aux articles", description)[0].strip()


def parse_publications(pubs: list[dict], media: list[dict]) -> list[dict]:
    pdfs: dict[int, list[str]] = {}
    for m in media:
        if m.get("source_url"):
            pdfs.setdefault(m.get("post"), []).append(m["source_url"])
    out = []
    for pub in pubs:
        if not is_decision(pub):
            continue
        title = _clean((pub.get("title") or {}).get("rendered"))
        desc = _clean((pub.get("yoast_head_json") or {}).get("description"))
        files = sorted(set(pdfs.get(pub.get("id"), [])), key=len)
        noms = visees(title)
        nat = natures(desc)
        out.append({
            "id": pub.get("id"),
            "titre": title,
            "instance": instance_of(pub, title),
            "date_decision": decision_date(desc),
            "date_publication": (pub.get("date") or "")[:10] or None,
            "reference": reference(files),
            "personnes_visees": noms,
            "anonyme": not noms,
            "resume": summary_of(desc),
            "natures": nat,
            "sanction_prononcee": bool(PUNITIVE & set(nat)) or ("accord" in _fold(title) and "homologu" in _fold(desc)),
            "montants": amounts(desc),
            "recours_conseil_etat": "a formé un recours" in desc or "recours formé" in desc,
            "url": pub.get("link"),
            "pdf": files[0] if files else None,
        })
    return out


def _json_list(res) -> bool:
    return res.text.lstrip().startswith("[")


class H2aSanctionsConnector(Connector):
    id = "h2a"
    name = "H2A – sanctions des commissaires aux comptes (ex-H3C)"
    description = ("Décisions de la Commission des sanctions de la Haute autorité de l'audit, de la formation restreinte "
                   "du H3C (2018-2023) et accords de composition administrative. Ne concerne que les commissaires aux "
                   "comptes et leurs cabinets, pas les dirigeants d'entreprise en général.")
    homepage = PAGES["commission"]
    access = "libre"
    limits = ("API publique du site h2a-france.org, liste chargée une fois par jour. Décisions anonymisées (environ 1 sur 10) "
              "impossibles à rattacher à un nom ; aucune date de naissance publiée : homonymie possible.")
    categories = ("sanctions",)

    async def _get(self, path: str, params: dict):
        return await request("GET", f"{API}/{path}", params=params, ttl=DAY, retries=3,
                             headers={"Accept": "application/json"}, validate=_json_list)

    async def decisions(self) -> ConnectorResult:
        fields = "id,date,link,title,type_publication,yoast_head_json.description"
        first = await self._get("publications", {"per_page": 100, "page": 1, "_fields": fields})
        pubs = json.loads(first.text)
        page = 2
        while len(pubs) == 100 * (page - 1) and page <= 15:  # environ 700 publications au total
            res = await self._get("publications", {"per_page": 100, "page": page, "_fields": fields})
            batch = json.loads(res.text)
            pubs += batch
            if len(batch) < 100:
                break
            page += 1
        ids = [p["id"] for p in pubs if is_decision(p)]
        media: list[dict] = []
        for i in range(0, len(ids), 50):  # PDF des décisions (pièces jointes rattachées à chaque publication)
            chunk = ids[i:i + 50]
            try:
                res = await self._get("media", {"parent": ",".join(map(str, chunk)), "mime_type": "application/pdf",
                                                "per_page": 100, "_fields": "post,source_url"})
                media += json.loads(res.text)
            except Exception:  # sans PDF, la page de la décision reste disponible
                pass
        items = parse_publications(pubs, media)
        return ConnectorResult.from_http(self, first, items, payload={"publications": len(pubs), "decisions": len(items)},
                                         public_url=self.homepage)
