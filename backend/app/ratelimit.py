"""Limitation de débit par adresse IP (accès public sans compte).

Fenêtre glissante en mémoire : suffisant pour une instance unique (Render Free).
Protège les quotas des API tierces (INSEE, INPI, Groq) et la mémoire du serveur.
"""
import re
import time
from collections import defaultdict, deque

from fastapi import Request

from .config import get_settings

# (méthode, motif de chemin, nom de règle)
RULES = [
    ("POST", re.compile(r"^/api/investigations/?$"), "investigation"),
    ("POST", re.compile(r"^/api/investigations/[^/]+/rerun$"), "investigation"),
    ("GET", re.compile(r"^/api/search$"), "search"),
    ("POST", re.compile(r"^/api/investigations/[^/]+/(ask|summary)$"), "ai"),
    ("POST", re.compile(r"^/api/ai/"), "ai"),
]

_hits: dict[tuple[str, str], deque] = defaultdict(deque)


def limits() -> dict[str, tuple[int, int]]:
    s = get_settings()
    return {
        "investigation": (s.rate_investigations_per_hour, 3600),
        "search": (s.rate_search_per_minute, 60),
        "ai": (s.rate_ai_per_hour, 3600),
    }


MESSAGES = {
    "investigation": "Limite atteinte : {n} lancements ou relances d'investigation par heure et par adresse IP (réglable via RATE_INVESTIGATIONS_PER_HOUR).",
    "search": "Limite atteinte : {n} recherches par minute et par adresse IP.",
    "ai": "Limite atteinte : {n} requêtes d'IA par heure et par adresse IP.",
}


def client_ip(request: Request, trusted: bool) -> str:
    """IP du visiteur. L'en-tête x-osint-client-ip (posé par le proxy du frontend) n'est cru
    que si la requête porte la clé d'API partagée, sinon il serait falsifiable."""
    if trusted:
        h = request.headers.get("x-osint-client-ip")
        if h:
            return h.strip()[:64]
    xff = request.headers.get("x-forwarded-for")
    if xff:
        # Dernière entrée : celle ajoutée par le répartiteur de charge de l'hébergeur.
        return xff.split(",")[-1].strip()[:64]
    return request.client.host if request.client else "inconnu"


def rule_for(request: Request) -> str | None:
    for method, pattern, name in RULES:
        if request.method == method and pattern.match(request.url.path):
            return name
    return None


def check(request: Request, trusted: bool) -> tuple[str, int] | None:
    """Retourne (message, retry_after_s) si la limite est dépassée, sinon enregistre l'appel."""
    name = rule_for(request)
    if not name:
        return None
    n, window = limits()[name]
    if n <= 0:
        return None
    now = time.monotonic()
    q = _hits[(name, client_ip(request, trusted))]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= n:
        return MESSAGES[name].format(n=n), int(window - (now - q[0])) + 1
    q.append(now)
    if len(_hits) > 5000:  # borne mémoire
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 3600]:
            _hits.pop(k, None)
    return None


def reset():
    _hits.clear()
