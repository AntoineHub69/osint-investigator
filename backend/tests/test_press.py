"""Recherche presse et web, à partir de flux Google Actualités RÉELS enregistrés le 20/12/2026."""
import asyncio
from datetime import date
from pathlib import Path

import httpx
import respx

from app.connectors.press import parse_google_news
from app.db import init_db
from app.services import press_search
from app.services.press_search import PressTarget, assess, merge, queries_for

FIX = Path(__file__).parent / "fixtures"
ROSARIO = (FIX / "gnews_rosario.xml").read_text()
CHABASSOL = (FIX / "gnews_chabassol.xml").read_text()


def test_parse_google_news():
    arts = parse_google_news(ROSARIO)
    assert len(arts) == 10
    a = arts[0]
    assert a["title"] and a["url"].startswith("https://news.google.com/") and a["publisher"]
    assert not a["title"].endswith(a["publisher"])  # « - Média » retiré du titre
    assert all(len(x["date"]) == 10 for x in arts)
    assert any(x["publisher"] == "Radio-Canada" for x in arts)


def test_queries_include_siren_and_context():
    t = PressTarget(None, "company", "MATIALGO", ["Alix GIBELIN"], siren="820648632", is_root=True)
    qs = [q["q"] for q in queries_for(t)]
    assert '"MATIALGO"' in qs
    assert '"820648632" OR "820 648 632"' in qs
    assert '"MATIALGO" "Alix GIBELIN"' in qs


def test_assess_homonym_levels():
    t = PressTarget(None, "person", "Christophe CHABASSOL", ["FINANCIERE DE ROSARIO"], surname="CHABASSOL")
    today = date(2026, 12, 20)
    linked = assess(t, {"title": "Christophe Chabassol quitte la Financière de Rosario", "date": "2026-01-01", "keywords": []}, [], today)
    exact = assess(t, {"title": "Chabassol Christophe nommé directeur", "date": "2010-01-01", "keywords": []}, [], today)
    body = assess(t, {"title": "La justice enquête sur la maison du trésorier", "date": "2017-03-20", "keywords": ["enquête"]}, [], today)
    surname = assess(t, {"title": "Marion Chabassol change de vie", "date": "2026-02-14", "keywords": []}, [], today)
    assert linked["homonym_risk"] == "faible" and exact["homonym_risk"] == "moyen"
    assert body["homonym_risk"] == "eleve" and surname["homonym_risk"] == "eleve"
    assert linked["score"] > exact["score"] > surname["score"] > body["score"] - 15
    assert any("non vérifié" in m for m in body["motifs"])
    # Une requête « nom + société » seule ne suffit pas : Google n'applique pas strictement les guillemets
    ctx_only = assess(t, {"title": "Vincent Bolloré se rapproche de Pierre-Édouard Stérin", "date": None, "keywords": []},
                      ["FINANCIERE DE ROSARIO"], today)
    assert ctx_only["homonym_risk"] == "eleve"


def test_merge_deduplicates_across_queries():
    a = {"title": "Même article", "url": "u1", "date": None}
    b = {"title": "Même  ARTICLE", "url": "u2", "date": "2025-01-01"}
    out = merge([({"q": "x", "source": "google_news", "contextual": None, "source_id": "s1"}, [a]),
                 ({"q": "y", "source": "gdelt", "contextual": "ACME", "source_id": "s2"}, [b])])
    assert len(out) == 1
    m = out[0]
    assert m["requetes"] == ["x", "y"] and m["sources"] == ["google_news", "gdelt"]
    assert m["contextual"] == ["ACME"] and m["source_ids"] == ["s1", "s2"] and m["date"] == "2025-01-01"


class FakeRun:
    """Runner minimal : exécute les requêtes et trace les sources comme le moteur d'investigation."""

    def __init__(self):
        self.recorded = []
        self.db = type("DB", (), {"commit": lambda self: None})()

    async def safe(self, label, coro, timeout=60):
        try:
            return await coro
        except Exception:
            return None

    def record(self, res):
        self.recorded.append(res.url)
        return f"src{len(self.recorded)}"


def test_search_target_ranks_and_flags_homonyms():
    init_db()

    def gnews(request: httpx.Request):
        q = request.url.params.get("q", "")
        body = CHABASSOL if q == '"Christophe CHABASSOL"' else '<rss version="2.0"><channel></channel></rss>'
        return httpx.Response(200, text=body)

    run = FakeRun()
    t = PressTarget(None, "person", "Christophe CHABASSOL", ["FINANCIERE DE ROSARIO"], is_root=True, surname="CHABASSOL")
    with respx.mock(assert_all_called=False) as router:
        router.get(url__regex=r"https://news\.google\.com/rss/search.*").mock(side_effect=gnews)
        router.get(url__regex=r"https://api\.gdeltproject\.org/.*").mock(return_value=httpx.Response(200, json={}))
        arts = asyncio.run(press_search.search_target(run, t))
    assert len(run.recorded) == 3  # Google nom seul, GDELT, Google nom + société
    assert arts and all(a["url"] and a["publisher"] and a["date"] for a in arts)
    # Le nom complet n'est dans aucun titre : rien n'est présenté comme rattaché à la personne
    assert {a["homonym_risk"] for a in arts} == {"eleve"}
    assert [a["score"] for a in arts] == sorted((a["score"] for a in arts), reverse=True)
    links = press_search.web_links(t)
    assert any(link["label"] == "LinkedIn" for link in links)
