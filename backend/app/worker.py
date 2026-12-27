"""Processus d'exécution d'une investigation, séparé de l'API.

Lancé par l'API (`python -m app.worker <id> <instance>`). Si la mémoire vient à manquer, seul ce processus
est arrêté : l'API reste disponible et marque l'investigation en erreur. Un signal SIGTERM
conclut avec les données collectées (bouton « Arrêter ») ou rend l'investigation à la file (arrêt du serveur)."""
import asyncio
import logging
import signal
import sys

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s[worker]: %(message)s")


async def main(investigation_id: str, owner: str) -> None:
    from .services.jobs import run_here

    task = asyncio.current_task()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    await run_here(investigation_id, owner)


if __name__ == "__main__":
    try:
        asyncio.run(main(sys.argv[1], sys.argv[2]))
    except asyncio.CancelledError:
        pass
