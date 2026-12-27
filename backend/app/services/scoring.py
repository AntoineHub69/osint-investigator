"""Score de risque global (0 à 100) d'une investigation, entièrement explicable.

Chaque signal a une force = poids de sa gravité × confiance × proximité avec la cible. Les signaux se combinent sans
s'additionner : chacun ne réduit que la marge restant jusqu'à 100. Dix petites anomalies ne valent donc jamais un fait
grave, et le détail (points par signal) retombe exactement sur le score.

Le score classe les dossiers à examiner. Il ne mesure ni une probabilité de fraude ni une culpabilité."""
from __future__ import annotations

from collections.abc import Iterable

from ..models import Entity, RedFlag

WEIGHT = {"critical": 0.60, "high": 0.30, "medium": 0.12, "low": 0.03, "info": 0.0}
# Distance à la cible : un signal sur une société liée compte, mais moins que sur la cible elle-même
PROXIMITY = {0: 1.0, 1: 0.5, 2: 0.25}
FAR = 0.12
REPEAT = 0.5        # même règle sur une autre entité : chaque répétition compte moitié moins que la précédente
CAP_MINOR = 40      # plafond tant qu'aucun signal n'est critique ou élevé
LEVELS = ((75, "critique"), (50, "élevé"), (25, "modéré"), (0, "faible"))


def level_of(score: float) -> str:
    return next(name for floor, name in LEVELS if score >= floor)


def proximity(ent: Entity | None) -> float:
    if ent is None or ent.is_root:
        return 1.0
    # Un dirigeant de la cible est collecté à la profondeur 0, comme elle ; il en reste distinct
    return PROXIMITY.get(max(ent.depth or 0, 1), FAR)


def combine(flags: Iterable[RedFlag], by_id: dict[str, Entity] | None = None) -> tuple[float, list[dict]]:
    """Score non plafonné et points de chaque signal, du plus lourd au plus léger."""
    items = []
    for f in flags:
        near = proximity(by_id.get(f.entity_id)) if by_id is not None else 1.0
        items.append((WEIGHT[f.severity] * f.confidence * near, near, f))
    items.sort(key=lambda x: (-x[0], x[2].code, x[2].title))
    margin, seen, out = 100.0, {}, []
    for force, near, f in items:
        rank = seen[f.code] = seen.get(f.code, -1) + 1
        points = margin * force * REPEAT ** rank
        margin -= points
        out.append({"flag_id": f.id, "code": f.code, "titre": f.title, "gravite": f.severity, "confiance": f.confidence,
                    "entity_id": f.entity_id, "proximite": near, "repetition": rank, "points": points})
    return 100.0 - margin, out


def entity_score(flags: Iterable[RedFlag]) -> float:
    """Score d'une société ou d'une personne prise seule, sur ses propres signaux (même échelle, même plafond)."""
    flags = list(flags)
    score, _ = combine(flags)
    return round(score if any(f.severity in ("critical", "high") for f in flags) else min(score, CAP_MINOR), 1)


def global_score(flags: Iterable[RedFlag], by_id: dict[str, Entity], missing: list[dict] | None = None) -> dict:
    """Score de l'investigation, avec son détail. missing : sources essentielles sans données (le score est alors incomplet)."""
    flags = list(flags)
    raw, items = combine(flags, by_id)
    capped = raw > CAP_MINOR and not any(f.severity in ("critical", "high") for f in flags)
    value = CAP_MINOR if capped else raw
    score = round(value)
    for it in items:  # détail ramené au plafond le cas échéant : la somme reste égale au score
        it["points"] = round(it["points"] * value / raw, 1) if raw else 0.0
        it["entite"] = by_id[it["entity_id"]].label if it["entity_id"] in by_id else None
    return {"score": score, "niveau": level_of(score), "plafonne": capped,
            "incomplet": bool(missing), "sources_manquantes": [s["nom"] for s in missing or []],
            "signaux": [it for it in items if it["points"] > 0], "sans_effet": sum(1 for it in items if not it["points"] > 0)}
