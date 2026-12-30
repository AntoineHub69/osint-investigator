"""Politique d'appel et état de santé de chaque source externe.

Une politique par source (nouveaux essais, attente exponentielle, durée de cache, mise en pause d'une source en panne,
ancienneté maximale d'une copie de secours) appliquée par le client HTTP commun (services/http.py). Les durées de cache
se règlent sans toucher au code : SOURCE_TTL='{"bodacc": 3600, "annuaire": 43200}' (secondes).

Pendant une investigation, chaque appel est noté dans un journal de santé (Health). Il dit pour chaque source si les
données sont à jour, tirées d'une copie datée ou manquantes : une source en panne n'est jamais présentée comme vérifiée."""
from __future__ import annotations

import random
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone

HOUR, DAY = 3600, 86400


@dataclass(frozen=True)
class Policy:
    id: str
    name: str
    prefixes: tuple[str, ...]        # débuts d'adresse (sans https://) rattachés à cette source
    ttl: int = DAY                   # durée de validité d'une réponse en cache
    retries: int = 5
    base: float = 2.0                # attente avant le 2e essai, doublée à chaque échec
    cap: float = 20.0                # attente maximale entre deux essais
    pause_after: int = 4             # échecs complets consécutifs avant mise en pause
    pause: float = 120.0             # durée de la pause (secondes)
    max_copy_age: int = 30 * DAY     # copie de secours la plus ancienne acceptée quand la source est en panne
    timeout: float | None = None     # attente maximale d'une réponse (HTTP_TIMEOUT par défaut)
    expects: str | None = None       # clé présente dans toute réponse JSON valable, même sans résultat

    def delay(self, attempt: int) -> float:
        """Attente après l'essai n° attempt (0 = premier) : exponentielle, avec 20 % d'aléa pour ne pas
        renvoyer toutes les requêtes au même instant vers une source qui se rétablit."""
        return min(self.cap, self.base * 2 ** attempt) * random.uniform(0.8, 1.2)


POLICIES = [
    Policy("annuaire", "Annuaire des entreprises", ("recherche-entreprises.api.gouv.fr",),
           timeout=12, expects="results"),
    Policy("bodacc", "BODACC", ("bodacc-datadila.opendatasoft.com",), expects="results"),
    Policy("boamp", "BOAMP (marchés publics)", ("boamp-datadila.opendatasoft.com",), expects="results"),
    Policy("ratios_inpi_bce", "Ratios financiers INPI/BCE", ("data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/ratios_inpi_bce",), expects="results"),
    Policy("decp", "Marchés publics (DECP)", ("data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/decp",), expects="results"),
    Policy("gels_avoirs", "Registre des gels des avoirs", ("data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/registre-national-des-gels",), retries=3),
    Policy("sanctions_ue", "Sanctions de l'Union européenne", ("webgate.ec.europa.eu",)),
    Policy("amf", "AMF", ("www.amf-france.org",)),
    Policy("h2a", "H2A (commissaires aux comptes)", ("h2a-france.org",), retries=3),
    Policy("offshore_leaks", "Offshore Leaks (ICIJ)", ("offshoreleaks.icij.org",), ttl=7 * DAY, retries=3),
    Policy("insee_sirene", "INSEE Sirene", ("api.insee.fr",)),
    Policy("inpi_rne", "INPI (registre national des entreprises)", ("registre-national-entreprises.inpi.fr",)),
    Policy("judilibre", "Judilibre", ("api.piste.gouv.fr", "oauth.piste.gouv.fr")),
    Policy("google_news", "Google Actualités", ("news.google.com",), ttl=6 * HOUR, retries=3, max_copy_age=7 * DAY),
    Policy("gdelt", "GDELT (presse)", ("api.gdeltproject.org",), ttl=6 * HOUR, retries=3, max_copy_age=7 * DAY),
    Policy("pappers", "Pappers", ("api.pappers.fr",)),
]
DEFAULT = Policy("autre", "Autre source", (), pause_after=10**9)
_BY_ID = {p.id: p for p in POLICIES}


def policy_for(url: str) -> Policy:
    rest = url.split("://", 1)[-1]
    return next((p for p in POLICIES if rest.startswith(p.prefixes)), DEFAULT)


def ttl_for(policy: Policy) -> int:
    from ..config import get_settings

    s = get_settings()
    if policy.id in s.source_ttl:
        return s.source_ttl[policy.id]
    # HTTP_CACHE_TTL reste la durée générale ; les sources qui ont leur propre durée la gardent
    return policy.ttl if policy.ttl != DAY else s.http_cache_ttl


# ------------------------------------------------------------------ mise en pause d'une source en panne
_failures: dict[str, int] = {}
_paused_until: dict[str, float] = {}


def paused(policy: Policy) -> float:
    """Secondes de pause restantes (0 : la source peut être appelée)."""
    return max(0.0, _paused_until.get(policy.id, 0.0) - time.monotonic())


def pause(policy: Policy, seconds: float) -> None:
    if policy is not DEFAULT:
        _paused_until[policy.id] = max(_paused_until.get(policy.id, 0.0), time.monotonic() + seconds)


def reset() -> None:
    _failures.clear()
    _paused_until.clear()


# ------------------------------------------------------------------ état des sources d'une investigation
class Health:
    def __init__(self, state: dict | None = None):
        # Reprise après une coupure : l'état des sources déjà interrogées est conservé
        self.state: dict[str, dict] = {k: dict(v) for k, v in (state or {}).items()}

    def note(self, policy: Policy, outcome: str, error: str | None = None, copy_date: datetime | None = None) -> None:
        if policy is DEFAULT:
            return
        s = self.state.setdefault(policy.id, {"nom": policy.name, "ok": 0, "copies": 0, "echecs": 0})
        s[{"ok": "ok", "copie": "copies", "echec": "echecs"}[outcome]] += 1
        if error:
            s["erreur"] = error[:300]
            s["derniere_erreur"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if copy_date:
            s["copie_du"] = min(s.get("copie_du") or "9999", copy_date.date().isoformat())


_health: ContextVar[Health | None] = ContextVar("health", default=None)


def track(health: Health | None):
    """Journal de santé des appels faits dans le contexte courant (une investigation, et les tâches qu'elle crée)."""
    return _health.set(health)


def note_success(policy: Policy, cached: bool = False) -> None:
    if not cached:
        _failures.pop(policy.id, None)
        _paused_until.pop(policy.id, None)
    if h := _health.get():
        h.note(policy, "ok")


def note_failure(policy: Policy, error: str, copy_date: datetime | None = None, counts: bool = True) -> None:
    """Échec après tous les essais. counts=False : la requête n'a pas été envoyée (source déjà en pause)."""
    if counts:
        n = _failures[policy.id] = _failures.get(policy.id, 0) + 1
        if n >= policy.pause_after:
            _paused_until[policy.id] = time.monotonic() + policy.pause
    if h := _health.get():
        h.note(policy, "copie" if copy_date else "echec", error, copy_date)


def note_copy(policy: Policy, copy_date: datetime) -> None:
    """Le connecteur a trouvé lui-même une copie de secours après un échec déjà noté : l'échec devient une copie."""
    if (h := _health.get()) and h.state.get(policy.id, {}).get("echecs"):
        h.state[policy.id]["echecs"] -= 1
        h.note(policy, "copie", copy_date=copy_date)


def status_of(s: dict) -> str:
    """a_jour | copie | partiel | indisponible"""
    if s.get("echecs"):
        return "partiel" if s.get("ok") or s.get("copies") else "indisponible"
    return "copie" if s.get("copies") else "a_jour"


# Sources dont l'absence laisse un pan entier de l'analyse sans vérification : le score est alors dit incomplet
ESSENTIAL = {"annuaire", "bodacc", "ratios_inpi_bce", "inpi_rne", "amf", "gels_avoirs", "sanctions_ue"}
ORDER = {"indisponible": 0, "partiel": 1, "copie": 2, "non_configure": 3, "a_jour": 4}


def report(state: dict | None) -> list[dict]:
    """État de chaque source pour l'interface et le rapport, les problèmes d'abord. Vide si l'investigation est antérieure
    à ce suivi : on ne sait pas, et on ne prétend pas que tout allait bien."""
    from ..connectors import registry

    if state is None:
        return []
    out = [{"id": k, "statut": status_of(s), "essentielle": k in ESSENTIAL, **s} for k, s in state.items()]
    out += [{"id": c.id, "nom": _BY_ID[c.id].name if c.id in _BY_ID else c.name, "statut": "non_configure", "essentielle": c.id in ESSENTIAL}
            for c in registry.ALL if c.id not in state and c.access == "compte_gratuit" and not c.is_configured()]
    return sorted(out, key=lambda s: (ORDER[s["statut"]], s["nom"]))


def missing(state: dict | None) -> list[dict]:
    """Sources essentielles dont les données manquent ou sont incomplètes."""
    return [s for s in report(state) if s["essentielle"] and s["statut"] in ("indisponible", "partiel", "non_configure")]
