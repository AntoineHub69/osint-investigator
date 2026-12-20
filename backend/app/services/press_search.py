"""Recherche presse et web : ce qui est déjà paru sur l'entreprise, son SIREN, ses dirigeants ou la personne étudiée.

Sources ouvertes et gratuites :
- Google Actualités (flux RSS) : presse française sur plusieurs années ;
- GDELT : presse en ligne mondiale, environ trois derniers mois.

Pour chaque cible, plusieurs requêtes sont lancées : le nom seul, le nom associé à une société
liée (requête « contextualisée » : les deux termes figurent dans l'article), et pour une société
son numéro SIREN. Google Actualités n'appliquant pas strictement les guillemets, seul le titre sert
au rattachement. Les articles sont dédoublonnés, notés par pertinence et classés par risque
d'homonymie. Un article reste une MENTION MÉDIATIQUE : il n'établit aucun fait.

Risque d'homonymie (presse) :
- faible : le nom exact est dans le titre, avec un élément de contexte (société liée, dirigeant, SIREN)
           dans le titre ou dans la requête qui a trouvé l'article ;
- moyen  : le nom exact figure dans le titre, sans contexte : même nom, personne non confirmée ;
- eleve  : le nom n'apparaît pas dans le titre (correspondance dans le corps de l'article ou
           approximative) : rien ne permet de rattacher l'article à la cible sans le lire."""
import re
from dataclasses import dataclass, field
from datetime import date

from ..connectors import registry
from .qualify import normalize

MAX_ARTICLES_PER_TARGET = 40


@dataclass
class PressTarget:
    entity: object  # Entity
    kind: str  # company | person
    name: str
    context: list[str] = field(default_factory=list)  # sociétés liées, ville…
    siren: str | None = None
    is_root: bool = False
    surname: str | None = None  # nom de famille d'une personne


def queries_for(t: PressTarget, max_context_queries: int = 2) -> list[dict]:
    """Requêtes à lancer pour une cible. `contextual` = l'article contient forcément le nom ET le contexte."""
    qs = [{"source": "google_news", "q": f'"{t.name}"', "contextual": None},
          {"source": "gdelt", "q": t.name, "contextual": None}]
    if t.kind == "company" and t.siren:
        s = t.siren
        qs.append({"source": "google_news", "q": f'"{s}" OR "{s[:3]} {s[3:6]} {s[6:]}"', "contextual": s})
    for c in [c for c in t.context if c and normalize(c) != normalize(t.name)][:max_context_queries]:
        qs.append({"source": "google_news", "q": f'"{t.name}" "{c}"', "contextual": c})
    return qs


def name_variants(t: PressTarget) -> list[str]:
    """Formes du nom à rechercher dans un titre (ordre « Prénom NOM » et « NOM Prénom »)."""
    n = normalize(t.name)
    out = [n]
    if t.kind == "person":
        parts = n.split()
        if len(parts) >= 2:
            out.append(" ".join(parts[1:] + parts[:1]))
            out.append(" ".join(parts[-1:] + parts[:-1]))
    return list(dict.fromkeys(out))


def assess(t: PressTarget, art: dict, contextual_hits: list[str], today: date | None = None) -> dict:
    """Note de pertinence (0-100), risque d'homonymie et motifs lisibles pour un article."""
    today = today or date.today()
    title = normalize(art.get("title"))
    motifs, score = [], 0
    name_in_title = any(v and v in title for v in name_variants(t))
    surname = (t.surname or (t.name.split()[-1] if len(t.name.split()) >= 2 else None)) if t.kind == "person" else None
    if name_in_title:
        score += 45
        motifs.append("nom exact dans le titre")
    elif surname and normalize(surname) in re.findall(r"[\w-]+", title):
        score += 15
        motifs.append("nom de famille seul dans le titre")
    ctx_in_title = [c for c in t.context + ([t.siren] if t.siren else []) if c and normalize(c) in title]
    if ctx_in_title:
        score += 25 + 10 * (len(ctx_in_title) > 1)
        motifs.append("contexte dans le titre : " + ", ".join(ctx_in_title[:3]))
    if contextual_hits:
        score += 10
        motifs.append("trouvé en recherchant avec : " + ", ".join(contextual_hits[:3]))
    if art.get("keywords"):
        score += 10
        motifs.append("vocabulaire contentieux : " + ", ".join(art["keywords"][:4]))
    try:
        age = (today - date.fromisoformat(art["date"])).days / 365.25 if art.get("date") else None
    except ValueError:
        age = None
    if age is not None:
        score += 10 if age <= 2 else 5 if age <= 5 else 0
    if t.is_root:
        score += 5
    if len(art.get("sources") or []) > 1:
        score += 5
        motifs.append("relevé par plusieurs sources")
    # Google Actualités n'applique pas strictement les guillemets : une requête « nom + société » ne garantit
    # pas que l'article cite les deux. Seul le titre, lisible ici, permet un rattachement.
    if name_in_title and (ctx_in_title or contextual_hits):
        risk = "faible"
    elif name_in_title:
        risk = "moyen"
    else:
        risk = "eleve"
        motifs.append("nom complet absent du titre : rattachement à la cible non vérifié")
    return {"score": min(score, 100), "homonym_risk": risk, "motifs": motifs}


def _key(art: dict) -> str:
    return normalize(art.get("title"))[:120] or (art.get("url") or "")


def merge(results: list[tuple[dict, list[dict]]]) -> list[dict]:
    """Fusionne les articles de plusieurs requêtes : un article = une entrée, requêtes et sources cumulées."""
    by_key: dict[str, dict] = {}
    for query, articles in results:
        for a in articles:
            if not a.get("title"):
                continue
            k = _key(a)
            cur = by_key.get(k)
            if cur is None:
                cur = by_key[k] = {**a, "requetes": [], "sources": [], "contextual": [], "source_ids": []}
            elif not cur.get("date") and a.get("date"):
                cur["date"] = a["date"]
            if query["q"] not in cur["requetes"]:
                cur["requetes"].append(query["q"])
            if query["source"] not in cur["sources"]:
                cur["sources"].append(query["source"])
            if query.get("contextual") and query["contextual"] not in cur["contextual"]:
                cur["contextual"].append(query["contextual"])
            if query.get("source_id") and query["source_id"] not in cur["source_ids"]:
                cur["source_ids"].append(query["source_id"])
    return list(by_key.values())


async def search_target(run, t: PressTarget) -> list[dict]:
    """Lance les requêtes d'une cible (via le runner d'investigation : traçabilité et tolérance aux pannes)."""
    results = []
    for q in queries_for(t):
        if q["source"] == "google_news":
            coro = registry.google_news.search(q["q"])
        else:
            coro = registry.gdelt.search(q["q"], max_records=30)
        res = await run.safe(f"Presse « {q['q']} »", coro, timeout=60)
        if not res:
            continue
        q["source_id"] = run.record(res)
        run.db.commit()  # libère l'écriture avant la requête suivante (cache HTTP dans une autre session)
        results.append((q, res.data))
    arts = merge(results)
    for a in arts:
        a.update(assess(t, a, a["contextual"]))
    arts.sort(key=lambda a: (a["score"], a.get("date") or ""), reverse=True)
    return arts[:MAX_ARTICLES_PER_TARGET]


def web_links(t: PressTarget) -> list[dict]:
    """Recherches web à ouvrir manuellement (aucun moteur généraliste gratuit n'autorise l'interrogation automatique)."""
    from urllib.parse import quote_plus

    q = f'"{t.name}"' + (f' "{t.context[0]}"' if t.context else "")
    out = [
        {"label": "Google", "url": f"https://www.google.com/search?q={quote_plus(q)}"},
        {"label": "DuckDuckGo", "url": f"https://duckduckgo.com/?q={quote_plus(q)}"},
        {"label": "Bing", "url": f"https://www.bing.com/search?q={quote_plus(q)}"},
        {"label": "Google Actualités", "url": f"https://news.google.com/search?q={quote_plus(chr(34) + t.name + chr(34))}&hl=fr&gl=FR&ceid=FR:fr"},
    ]
    if t.siren:
        out.append({"label": "SIREN sur le web", "url": f"https://www.google.com/search?q={quote_plus(chr(34) + t.siren + chr(34))}"})
    if t.kind == "person":
        out.append({"label": "LinkedIn", "url": f"https://www.google.com/search?q={quote_plus(q + ' site:linkedin.com')}"})
    return out
