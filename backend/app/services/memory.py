"""Partage de la mémoire de l'instance (512 Mo sur l'hébergement gratuit) entre l'API et les processus qu'elle lance.

Trois traitements pèsent à eux seuls 100 à 200 Mo : l'investigation, la lecture d'un document, le rapport PDF.
- heavy() : un seul document lu ou rapport mis en page à la fois, tous processus confondus ;
- ask_turn() : un rapport demandé pendant une longue lecture passe à la fin de la page en cours ;
- wait_for_room() : un rapport ne démarre que s'il tient dans la mémoire restante."""
from __future__ import annotations

import asyncio
import contextlib
import ctypes
import fcntl
import gc
import os
import tempfile
import time

LOCK_FILE = os.path.join(tempfile.gettempdir(), "osint-lecture-ou-rapport.lock")


class Busy(RuntimeError):
    """Le serveur n'a pas la mémoire nécessaire pour l'instant. Le message est destiné à l'utilisateur."""


def release() -> None:
    """Rend au système la mémoire libérée, que l'allocateur garderait sinon pour ce processus."""
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):  # autre système que Linux/glibc
        pass


@contextlib.contextmanager
def heavy(timeout: float | None = None):
    """Réserve la place d'un traitement lourd. Le verrou appartient au système : il est rendu même si le processus est tué."""
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if deadline is not None and time.monotonic() > deadline:
                    raise Busy("Un document est en cours de lecture ou un autre rapport en préparation. Réessayez dans une minute.") from None
                time.sleep(0.2)
        yield
    finally:
        os.close(fd)


@contextlib.asynccontextmanager
async def heavy_async():
    """heavy() sans bloquer la boucle d'événements. Laisse passer d'abord un rapport qui attend."""
    fd = os.open(LOCK_FILE, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while True:
            if not someone_waits():
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    pass
            await asyncio.sleep(0.2)
        yield
    finally:
        os.close(fd)


TURN_FILE = LOCK_FILE + ".attente"
TURN = 90   # secondes : au-delà, la demande est abandonnée et la lecture reprend


def someone_waits() -> bool:
    """Vrai si un rapport attend que la lecture en cours lui laisse la place."""
    try:
        return time.time() - os.stat(TURN_FILE).st_mtime < TURN
    except OSError:
        return False


@contextlib.contextmanager
def ask_turn(timeout: float):
    """heavy() prioritaire. En cas d'échec la demande reste valable jusqu'à TURN : un nouvel essai aussitôt après aboutit."""
    with open(TURN_FILE, "w"):
        pass
    with heavy(timeout):
        with contextlib.suppress(OSError):
            os.unlink(TURN_FILE)
        yield


def _status(pid: int) -> tuple[int, int] | None:
    """(processus parent, mémoire résidente en Ko)"""
    try:
        with open(f"/proc/{pid}/status") as f:
            values = dict(line.split(":", 1) for line in f if line.startswith(("PPid", "VmRSS")))
        return int(values["PPid"]), int(values.get("VmRSS", "0 kB").split()[0])
    except (OSError, KeyError, ValueError):  # processus terminé entre-temps
        return None


def used_mb() -> int | None:
    """Mémoire de ce processus et de tous ceux qu'il a lancés. None hors Linux."""
    try:
        pids = [int(p) for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return None
    table = {pid: s for pid in pids if (s := _status(pid))}
    if os.getpid() not in table:
        return None
    family, added = {os.getpid()}, True
    while added:
        new = {pid for pid, (parent, _) in table.items() if parent in family} - family
        family |= new
        added = bool(new)
    return sum(table[pid][1] for pid in family) // 1024


def wait_for_room(need_mb: int, timeout: float) -> None:
    from ..config import get_settings  # les processus de lecture n'en ont pas besoin

    limit = get_settings().memory_limit_mb
    deadline = time.monotonic() + timeout
    while limit and (used := used_mb()) is not None and used + need_mb > limit:
        if time.monotonic() > deadline:
            raise Busy("Une investigation occupe la mémoire du serveur. Le rapport pourra être préparé dès qu'elle sera terminée.")
        time.sleep(1)
