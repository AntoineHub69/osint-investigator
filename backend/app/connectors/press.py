"""Presse : GDELT DOC 2.0 API (gratuite, sans compte, 1 requête / 5 s) et flux RSS Google Actualités.

Les résultats sont des MENTIONS MÉDIATIQUES : ils ne valent ni preuve ni décision de
justice. Chaque article est qualifié et un risque d'homonymie est calculé."""
from datetime import datetime
from email.utils import parsedate_to_datetime
from xml.etree import ElementTree

from .base import Connector, ConnectorResult
from ..services.http import HttpError, request
from ..services.qualify import qualify_text

BASE = "https://api.gdeltproject.org/api/v2/doc/doc"


class GdeltPressConnector(Connector):
    id = "gdelt"
    name = "GDELT – presse en ligne"
    description = "Articles de presse en ligne mentionnant l'entreprise ou un dirigeant (monde entier, filtrable en français)."
    homepage = "https://www.gdeltproject.org"
    access = "libre"
    limits = "1 requête toutes les 5 secondes ; 250 articles max par requête ; couverture glissante."
    categories = ("presse",)

    async def search(self, terms: str, max_records: int = 50, french_only: bool = True) -> ConnectorResult:
        query = f'"{terms}"' + (" sourcelang:french" if french_only else "")
        res = await request(
            "GET",
            BASE,
            params={"query": query, "mode": "artlist", "maxrecords": max_records, "format": "json", "sort": "datedesc"},
            ttl=6 * 3600,
            retries=3,
            validate=lambda r: r.text.lstrip().startswith("{") or not r.text.strip(),
        )
        payload = _safe_json(res)
        if not payload and res.text.strip() and not res.text.strip().startswith("{"):
            raise HttpError(f"GDELT : {res.text.strip()[:150]}", res.status_code, res.url)
        articles = []
        for a in payload.get("articles", []) or []:
            seen = a.get("seendate")
            try:
                d = datetime.strptime(seen, "%Y%m%dT%H%M%SZ").date().isoformat() if seen else None
            except ValueError:
                d = None
            q = qualify_text(a.get("title") or "")
            articles.append(
                {
                    "title": a.get("title"),
                    "url": a.get("url"),
                    "date": d,
                    "publisher": a.get("domain"),
                    "publisher_url": f"https://{a['domain']}" if a.get("domain") else None,
                    "language": a.get("language"),
                    "qualification": q["qualification"],
                    "keywords": q["keywords"],
                }
            )
        return ConnectorResult.from_http(self, res, articles, payload={"query": query, "count": len(articles)})


def _safe_json(res):
    try:
        return res.json()
    except ValueError:
        return {}


GNEWS = "https://news.google.com/rss/search"


class GoogleNewsConnector(Connector):
    """Flux RSS de recherche Google Actualités (gratuit, sans compte).

    Couvre la presse française sur plusieurs années (là où GDELT se limite à environ trois mois).
    Le flux ne renvoie que le titre, le média, la date et un lien de redirection Google vers l'article."""

    id = "google_news"
    name = "Google Actualités (flux RSS)"
    description = ("Articles de presse française déjà parus sur l'entreprise, son SIREN ou la personne étudiée "
                   "(plusieurs années d'archives).")
    homepage = "https://news.google.com"
    access = "libre"
    limits = ("100 articles max par requête ; pas de quota publié (1 requête / 1,5 s ici). "
              "Conditions Google : flux destiné à un usage personnel et non commercial.")
    categories = ("presse",)

    async def search(self, query: str, max_records: int = 60) -> ConnectorResult:
        res = await request(
            "GET", GNEWS, params={"q": query, "hl": "fr", "gl": "FR", "ceid": "FR:fr"},
            ttl=6 * 3600, retries=3, validate=lambda r: "<rss" in r.text[:500],
        )
        articles = parse_google_news(res.text)[:max_records]
        return ConnectorResult.from_http(self, res, articles, payload={"query": query, "count": len(articles)},
                                         public_url=res.url.replace("/rss/search", "/search"))


def parse_google_news(xml_text: str) -> list[dict]:
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as exc:
        raise HttpError(f"Google Actualités : flux illisible ({exc})") from exc
    out = []
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        src = item.find("source")
        publisher = (src.text or "").strip() if src is not None else None
        # Le titre se termine par « - Nom du média » : on le retire pour garder le titre seul.
        if publisher and title.endswith(f" - {publisher}"):
            title = title[: -len(publisher) - 3].strip()
        try:
            d = parsedate_to_datetime(item.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            d = None
        q = qualify_text(title)
        out.append({
            "title": title, "url": (item.findtext("link") or "").strip() or None, "date": d,
            "publisher": publisher, "publisher_url": src.get("url") if src is not None else None,
            "language": "french", "qualification": q["qualification"], "keywords": q["keywords"],
        })
    return out
