"""Qualification des contenus judiciaires et médiatiques, et contrôle des homonymes.

Règle de prudence : on distingue strictement
- condamnation_definitive : décision de la Cour de cassation de rejet / arrêt définitif, sanction publiée ;
- procedure_en_cours     : mise en examen, garde à vue, enquête, renvoi, appel, pourvoi, redressement… ;
- mention_mediatique     : simple article de presse (même s'il emploie un vocabulaire pénal) ;
- information            : contenu sans connotation contentieuse.
Un article de presse n'est JAMAIS qualifié de condamnation définitive."""
import re
import unicodedata

from rapidfuzz import fuzz

NEGATIVE_KEYWORDS = {
    "fraude": "fraude", "escroquer": "escroquerie", "blanchi": "blanchiment", "corruption": "corruption",
    "abus de bien": "abus de biens sociaux", "detournement": "détournement", "condamn": "condamnation",
    "mis en examen": "mise en examen", "mise en examen": "mise en examen", "garde a vue": "garde à vue",
    "perquisition": "perquisition", "redressement judiciaire": "redressement judiciaire",
    "liquidation judiciaire": "liquidation judiciaire", "faillite": "faillite", "sanction": "sanction",
    "amende": "amende", "travail dissimule": "travail dissimulé", "evasion fiscale": "évasion fiscale",
    "proces": "procès", "plainte": "plainte", "enquete": "enquête", "tribunal": "tribunal",
    "redressement fiscal": "redressement fiscal", "interdiction de gerer": "interdiction de gérer",
}
ONGOING = ("mis en examen", "mise en examen", "garde a vue", "enquete", "plainte", "perquisition", "proces",
           "redressement judiciaire", "renvoi", "appel", "pourvoi", "tribunal")


def normalize(text: str | None) -> str:
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", text.lower()).strip()


def qualify_text(text: str, is_court_decision: bool = False, solution: str | None = None) -> dict:
    t = normalize(text)
    found = sorted({label for k, label in NEGATIVE_KEYWORDS.items() if k in t})
    if is_court_decision:
        sol = normalize(solution)
        if any(w in sol for w in ("rejet", "irrecevab", "non-lieu a statuer", "decheance")):
            q = "condamnation_definitive" if any(w in t for w in ("condamn", "penal", "coupable")) else "decision_definitive"
        else:
            q = "procedure_en_cours" if any(w in sol for w in ("cassation", "renvoi")) else "decision_publiee"
    elif found:
        q = "mention_mediatique"
    else:
        q = "information"
    return {"qualification": q, "keywords": found, "negative": bool(found)}


def homonym_risk(name: str, text: str, context_terms: list[str] | None = None) -> str:
    """Évalue le risque qu'un document concerne un homonyme.

    faible : nom exact + au moins un élément de contexte (ville, SIREN, dénomination…)
    moyen  : nom exact sans contexte
    eleve  : correspondance approximative seulement"""
    n, t = normalize(name), normalize(text)
    if not n:
        return "eleve"
    exact = n in t
    ctx_hits = sum(1 for c in (context_terms or []) if c and normalize(c) in t)
    if exact and ctx_hits:
        return "faible"
    if exact:
        return "moyen"
    if fuzz.partial_ratio(n, t) >= 90:
        return "eleve"
    return "eleve"
