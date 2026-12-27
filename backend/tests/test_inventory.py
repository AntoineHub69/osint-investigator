"""Zéro perte de capacité : tout ce que l'application savait faire après la PR 21 (règles, grille de contrôle, textes,
sources, routes) doit toujours exister. On ajoute librement ; retirer un élément impose de modifier cet inventaire."""
import json
import re
from pathlib import Path

import pytest

from app.connectors import registry
from app.main import app
from app.services.legal import ARTICLES, GRID, RULE_LEGAL
from app.services.redflags import RULES_DOC

INVENTORY = json.loads((Path(__file__).parent / "fixtures" / "inventaire_pr21.json").read_text())
SERVICES = Path(__file__).resolve().parents[1] / "app" / "services"


@pytest.mark.parametrize("name, current", [
    ("regles", lambda: set(RULES_DOC)),
    ("grille", lambda: {f"{g[0]} {g[1]}" for g in GRID}),
    ("textes_par_regle", lambda: set(RULE_LEGAL)),
    ("articles", lambda: set(ARTICLES)),
    ("connecteurs", lambda: {c.id for c in registry.ALL}),
    ("routes", lambda: {f"{m.upper()} {p}" for p, ops in app.openapi()["paths"].items() for m in ops}),
])
def test_nothing_was_lost(name, current):
    assert not set(INVENTORY[name]) - current()


def test_every_rule_is_still_emitted():
    """Une règle documentée mais que plus aucun code ne produit serait une perte silencieuse."""
    source = "\n".join(p.read_text() for p in SERVICES.glob("*.py"))
    # Une fois dans la documentation des règles, au moins une autre fois dans le code qui la produit ou l'exploite
    orphans = [r for r in INVENTORY["regles"] if len(re.findall(rf"[\"']{r}[\"']", source)) < 2]
    assert not orphans
