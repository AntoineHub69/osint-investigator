"""Requêtes lancées en avance, pendant que l'investigation avance sur autre chose.

Seules les écritures en base doivent rester séquentielles : une liste qui ne dépend pas de la cible peut être demandée dès
le départ. L'étape qui en a besoin attend alors la réponse déjà en route, ou envoie la requête si rien n'a été lancé
(investigation reprise). Une requête lancée en avance ne doit pas toucher à la session de l'investigation."""
from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable


class Ahead:
    def __init__(self):
        self.tasks: dict[str, asyncio.Task] = {}

    def start(self, key: str, call: Callable[[], Awaitable]) -> None:
        self.tasks[key] = asyncio.ensure_future(call())

    async def take(self, key: str, call: Callable[[], Awaitable]):
        """Résultat (ou erreur) de la requête lancée en avance, une seule fois ; sinon la requête est envoyée maintenant."""
        task = self.tasks.pop(key, None)
        return await (call() if task is None else task)

    async def close(self) -> None:
        """Abandonne les requêtes dont personne n'a lu la réponse."""
        tasks = list(self.tasks.values())
        self.tasks.clear()
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
