"""Client HTTP partagé : cache persistant, limitation de débit par hôte, nouvelles tentatives.

Toutes les requêtes vers les sources publiques passent par ici : cela permet de
respecter les quotas des offres gratuites et de journaliser chaque appel."""
import asyncio
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlparse

import httpx

from ..config import get_settings

log = logging.getLogger(__name__)

# Intervalle minimal entre deux requêtes vers un même hôte (secondes).
# Valeurs prudentes alignées sur les limites publiées par chaque fournisseur.
HOST_MIN_INTERVAL = {
    "recherche-entreprises.api.gouv.fr": 0.15,  # 7 req/s documentées
    "bodacc-datadila.opendatasoft.com": 0.1,
    "data.economie.gouv.fr": 0.1,
    "api.insee.fr": 2.1,  # 30 req/min sur le plan public
    "api.gdeltproject.org": 5.5,  # 1 requête / 5 s
    "news.google.com": 1.5,  # pas de quota publié : rythme prudent
    "registre-national-entreprises.inpi.fr": 0.5,
    "api.piste.gouv.fr": 0.3,
}


@dataclass
class HttpResult:
    url: str
    status_code: int
    text: str
    from_cache: bool = False
    fetched_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def json(self):
        return json.loads(self.text)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


class HttpError(Exception):
    def __init__(self, message: str, status_code: int | None = None, url: str | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.url = url


class ResponseTooLarge(HttpError):
    pass


class RateLimiter:
    def __init__(self):
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def wait(self, host: str):
        lock = self._locks.setdefault(host, asyncio.Lock())
        async with lock:
            interval = HOST_MIN_INTERVAL.get(host, 0.05)
            elapsed = time.monotonic() - self._last.get(host, 0)
            if elapsed < interval:
                await asyncio.sleep(interval - elapsed)
            self._last[host] = time.monotonic()


_limiter = RateLimiter()
_clients: dict[int, httpx.AsyncClient] = {}


def _client() -> httpx.AsyncClient:
    """Client partagé par boucle d'événements : réutilise les connexions TLS (keep-alive)."""
    loop_id = id(asyncio.get_running_loop())
    client = _clients.get(loop_id)
    if client is None or client.is_closed:
        settings = get_settings()
        client = httpx.AsyncClient(
            timeout=settings.http_timeout, follow_redirects=True,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10, keepalive_expiry=60),
        )
        _clients[loop_id] = client
    return client


def _cache_key(method: str, url: str, body: str | None) -> str:
    return hashlib.sha256(f"{method}|{url}|{body or ''}".encode()).hexdigest()


def build_url(base: str, params: dict | None) -> str:
    if not params:
        return base
    clean = {k: v for k, v in params.items() if v is not None}
    return f"{base}?{urlencode(clean, doseq=True)}"


def _cache_get(key: str, ttl: int) -> HttpResult | None:
    from ..db import SessionLocal
    from ..models import HttpCache

    try:
        with SessionLocal() as db:
            row = db.get(HttpCache, key)
            if not row:
                return None
            fetched = row.fetched_at if row.fetched_at.tzinfo else row.fetched_at.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) - fetched > timedelta(seconds=ttl):
                return None
            return HttpResult(url=row.url, status_code=row.status_code, text=row.body, from_cache=True, fetched_at=fetched)
    except Exception:  # le cache ne doit jamais bloquer une investigation
        log.exception("Lecture du cache HTTP impossible")
        return None


MAX_CACHE_BYTES = 1_500_000      # au-delà, la réponse n'est pas mise en cache (RAM et stockage Neon)
MAX_RESPONSE_BYTES = 12_000_000  # garde-fou mémoire (instance gratuite 512 Mo)


def _cache_put(key: str, res: HttpResult) -> None:
    if len(res.text) > MAX_CACHE_BYTES:
        return
    from ..db import SessionLocal
    from ..models import HttpCache

    try:
        with SessionLocal() as db:
            row = db.get(HttpCache, key) or HttpCache(key=key)
            row.url, row.status_code, row.body, row.fetched_at = res.url, res.status_code, res.text, res.fetched_at
            db.merge(row)
            db.commit()
    except Exception:
        log.exception("Écriture du cache HTTP impossible")


def last_copy(url_prefix: str) -> HttpResult | None:
    """Dernière réponse conservée pour une adresse commençant par ce préfixe, même périmée : secours quand la source
    est en panne. L'appelant doit indiquer la date de la copie (fetched_at) à l'utilisateur."""
    from sqlalchemy import select

    from ..db import SessionLocal
    from ..models import HttpCache

    try:
        with SessionLocal() as db:
            row = db.scalar(select(HttpCache).where(HttpCache.url.startswith(url_prefix, autoescape=True))
                            .order_by(HttpCache.fetched_at.desc()).limit(1))
            if not row:
                return None
            fetched = row.fetched_at if row.fetched_at.tzinfo else row.fetched_at.replace(tzinfo=timezone.utc)
            return HttpResult(url=row.url, status_code=row.status_code, text=row.body, from_cache=True, fetched_at=fetched)
    except Exception:
        log.exception("Lecture de la copie de secours impossible")
        return None


async def request(
    method: str,
    url: str,
    *,
    params: dict | None = None,
    headers: dict | None = None,
    data: dict | None = None,
    json_body: dict | None = None,
    use_cache: bool = True,
    ttl: int | None = None,
    retries: int = 6,
    ok_statuses: tuple[int, ...] = (200,),
    validate=None,
    max_bytes: int | None = None,
) -> HttpResult:
    max_bytes = max_bytes or MAX_RESPONSE_BYTES
    settings = get_settings()
    full_url = build_url(url, params)
    body_repr = json.dumps(json_body or data, sort_keys=True) if (json_body or data) else None
    key = _cache_key(method, full_url, body_repr)
    if use_cache:
        cached = _cache_get(key, ttl or settings.http_cache_ttl)
        if cached:
            return cached

    host = urlparse(full_url).hostname or ""
    hdrs = {"User-Agent": settings.user_agent, "Accept": "application/json, text/xml;q=0.9, */*;q=0.8"}
    hdrs.update(headers or {})
    last_exc: Exception | None = None
    client = _client()
    for attempt in range(retries):
        await _limiter.wait(host)
        try:
            async with client.stream(method, full_url, headers=hdrs, data=data, json=json_body) as resp:
                status = resp.status_code
                retry_after = resp.headers.get("Retry-After")
                encoding = resp.encoding or "utf-8"
                declared = int(resp.headers.get("content-length") or 0)
                if declared > max_bytes:
                    raise ResponseTooLarge(f"Réponse trop volumineuse de {host} ({declared // 1_000_000} Mo)", status, full_url)
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > max_bytes:
                        raise ResponseTooLarge(f"Réponse trop volumineuse de {host} (> {max_bytes // 1_000_000} Mo)", status, full_url)
                    chunks.append(chunk)
            text = b"".join(chunks).decode(encoding, errors="replace")
            del chunks
        except httpx.HTTPError as exc:
            last_exc = exc
            await asyncio.sleep(min(1.0 * (attempt + 1), 5))
            continue
        if status == 429 or status >= 500:
            asked = float(retry_after) if retry_after and retry_after.isdigit() else None
            backoff = 2.0 * (attempt + 1)
            # Quota (429) : le délai demandé par la source suffit. Panne (5xx) : l'attente s'allonge à chaque essai.
            delay = backoff if asked is None else asked if status == 429 else max(asked, backoff)
            maintenance = status >= 500 and "maintenance" in text[:5000].lower()
            last_exc = HttpError(f"HTTP {status}" + (" (site en maintenance)" if maintenance else ""), status, full_url)
            if attempt + 1 < retries:
                await asyncio.sleep(min(delay, 20))
            continue
        result = HttpResult(url=full_url, status_code=status, text=text)
        if status not in ok_statuses:
            raise HttpError(f"HTTP {status} sur {host}: {text[:200]}", status, full_url)
        if validate is not None and not validate(result):
            last_exc = HttpError(f"Réponse invalide de {host}: {text[:150]}", status, full_url)
            await asyncio.sleep(HOST_MIN_INTERVAL.get(host, 1.0) + 1)
            continue
        if use_cache:
            _cache_put(key, result)
        return result
    raise HttpError(f"Échec de la requête vers {host} : {last_exc!r}", getattr(last_exc, "status_code", None), full_url)


async def get_json(url: str, **kwargs):
    res = await request("GET", url, **kwargs)
    return res, res.json()


async def download_to_file(url: str, path: str, *, headers: dict | None = None, max_bytes: int = 150_000_000) -> int:
    """Téléchargement en flux vers un fichier (réponses très volumineuses, ex. RNE des grands groupes),
    sans jamais charger le corps en mémoire. Renvoie la taille en octets."""
    settings = get_settings()
    host = urlparse(url).hostname or ""
    hdrs = {"User-Agent": settings.user_agent, "Accept": "application/json"}
    hdrs.update(headers or {})
    last_exc = None
    for attempt in range(4):
        await _limiter.wait(host)
        try:
            async with _client().stream("GET", url, headers=hdrs) as resp:
                if resp.status_code == 429 or resp.status_code >= 500:
                    last_exc = HttpError(f"HTTP {resp.status_code}", resp.status_code, url)
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                if resp.status_code != 200:
                    text = (await resp.aread())[:200].decode(errors="replace")
                    raise HttpError(f"HTTP {resp.status_code} sur {host}: {text}", resp.status_code, url)
                size = 0
                with open(path, "wb") as f:
                    async for chunk in resp.aiter_bytes():
                        size += len(chunk)
                        if size > max_bytes:
                            raise ResponseTooLarge(f"Réponse trop volumineuse de {host}", resp.status_code, url)
                        f.write(chunk)
                return size
        except httpx.HTTPError as exc:
            last_exc = exc
            await asyncio.sleep(min(attempt + 1, 5))
    raise HttpError(f"Échec du téléchargement depuis {host} : {last_exc!r}", getattr(last_exc, "status_code", None), url)
