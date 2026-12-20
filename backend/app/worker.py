"""Processus d'exécution d'une investigation, séparé de l'API.

Lancé par l'API (`python -m app.worker <id>`). Si la mémoire vient à manquer, seul ce processus
est arrêté : l'API reste disponible et marque l'investigation en erreur. Un signal SIGTERM
(bouton « Arrêter ») conclut proprement avec les données déjà collectées."""
import asyncio
import logging
import signal
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s[worker]: %(message)s")


async def main(investigation_id: str) -> None:
    from .services.investigation import _run

    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    await _run(investigation_id)


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1]))
    except asyncio.CancelledError:
        pass
