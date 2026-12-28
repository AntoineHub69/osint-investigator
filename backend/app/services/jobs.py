"""File d'attente des investigations, tenue dans la base (aucun service supplémentaire).

- Une investigation « pending » attend son tour. claim() l'attribue à une instance, qui en prend le bail (LEASE secondes)
  et le renouvelle tant qu'elle travaille.
- Un bail expiré signale une instance disparue (redémarrage, manque de mémoire, mise en veille) : l'investigation est
  reprise à sa première étape inachevée (services/resume.py).
- Après RESUME_MAX_ATTEMPTS reprises sans aucune avancée, elle passe en erreur : pas de boucle de plantages."""
from __future__ import annotations

import asyncio
import gc
import logging
import traceback
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..models import Entity, Investigation, InvestigationCheckpoint
from .resume import checkpoint_row, clear

log = logging.getLogger(__name__)

OWNER = uuid.uuid4().hex   # cette instance de l'API
LEASE = 120                # secondes sans renouvellement => instance considérée comme disparue
HEARTBEAT = 30
POLL = 30                  # attente entre deux examens de la file quand une autre instance y travaille
ORPHAN_AFTER = 300         # investigations « en cours » sans bail (versions antérieures)
STOP = "arret"             # point de reprise signalant un arrêt demandé par l'utilisateur
STOP_REASON = "Investigation arrêtée par l'utilisateur"

RUNNING: dict[str, asyncio.Task] = {}   # investigations exécutées par cette instance
_poller: asyncio.Task | None = None
_closing = False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def add_log(inv: Investigation, msg: str, level: str = "info") -> None:
    inv.log = [*(inv.log or []), {"t": _now().isoformat(timespec="seconds"), "level": level, "msg": msg}]


# ------------------------------------------------------------------ file
def enqueue(db: Session, inv: Investigation, fresh: bool = True) -> None:
    """Met l'investigation en file. fresh=False : elle reprendra à sa première étape inachevée."""
    if fresh:
        clear(db, inv.id)
        inv.progress = 0
    elif stop_row := checkpoint_row(db, inv.id, STOP):
        db.delete(stop_row)
    inv.status, inv.error, inv.finished_at = "pending", None, None
    inv.queued_at, inv.attempts = _now(), 0
    inv.lease_owner = inv.lease_until = None
    db.commit()


def resumable(db: Session, inv: Investigation) -> bool:
    """Vrai si l'investigation est arrêtée avec des étapes enregistrées qu'une reprise n'aura pas à refaire."""
    if inv.status in ("running", "pending"):
        return False
    row = checkpoint_row(db, inv.id)
    return bool(row and (row.value or {}).get("etapes"))


def position(db: Session, inv: Investigation) -> int | None:
    """Rang dans la file (1 = la prochaine)."""
    if inv.status != "pending":
        return None
    ahead = db.scalar(select(func.count()).select_from(Investigation).where(
        Investigation.status == "pending", Investigation.queued_at < inv.queued_at)) if inv.queued_at else 0
    return (ahead or 0) + 1


def _available(now: datetime):
    return or_(
        Investigation.status == "pending",
        and_(Investigation.status == "running", Investigation.lease_until < now),
        and_(Investigation.status == "running", Investigation.lease_until.is_(None),
             Investigation.updated_at < now - timedelta(seconds=ORPHAN_AFTER)),
    )


def claim(only: str | None = None) -> str | None:
    """Attribue à cette instance la prochaine investigation à exécuter, ou None."""
    with SessionLocal() as db:
        while True:
            now = _now()
            q = select(Investigation).where(_available(now))
            if only:
                q = q.where(Investigation.id == only)
            if RUNNING:
                q = q.where(Investigation.id.not_in(list(RUNNING)))
            # Une investigation interrompue garde sa date de mise en file : elle passe donc avant les suivantes
            inv = db.scalar(q.order_by(func.coalesce(Investigation.queued_at, Investigation.created_at))
                            .limit(1).with_for_update(skip_locked=True))
            if inv is None:
                return None
            if inv.status == "running":  # instance disparue
                inv.attempts = (inv.attempts or 0) + 1
                if inv.attempts > get_settings().resume_max_attempts:
                    _give_up(inv, f"Investigation interrompue {inv.attempts} fois de suite au même endroit, probablement par manque "
                                  f"de mémoire{_last_memory(inv)}. Relancez-la avec une profondeur plus faible.")
                    db.commit()
                    continue
                add_log(inv, "Serveur redémarré pendant l'investigation : reprise automatique", "warning")
            inv.status, inv.lease_owner = "running", OWNER
            inv.lease_until = now + timedelta(seconds=LEASE)
            db.commit()
            return inv.id


def _last_memory(inv: Investigation) -> str:
    mem = next((line["mem"] for line in reversed(inv.log or []) if line.get("mem")), None)
    return f" (dernière mesure : {mem} Mo)" if mem else ""


def _give_up(inv: Investigation, msg: str, prefix: str = "") -> None:
    inv.status, inv.error, inv.finished_at = "error", msg, _now()
    inv.lease_owner = inv.lease_until = None
    add_log(inv, prefix + msg, "error")


def _renew(investigation_id: str) -> str:
    """Prolonge le bail. Retourne « ok », « arret » (demandé depuis une autre instance) ou « perdu »."""
    with SessionLocal() as db:
        n = db.execute(update(Investigation).where(
            Investigation.id == investigation_id, Investigation.lease_owner == OWNER, Investigation.status == "running",
        ).values(lease_until=_now() + timedelta(seconds=LEASE))).rowcount
        stop_asked = checkpoint_row(db, investigation_id, STOP) is not None
        db.commit()
    return "arret" if stop_asked else "ok" if n else "perdu"


async def _heartbeat(investigation_id: str, job: asyncio.Task) -> None:
    while True:
        await asyncio.sleep(HEARTBEAT)
        try:
            state = await asyncio.to_thread(_renew, investigation_id)
        except Exception as exc:  # base momentanément injoignable : le bail laisse le temps de réessayer
            log.warning("Bail de %s non renouvelé : %s", investigation_id, exc)
            continue
        if state != "ok":
            job.cancel()
            asyncio.get_running_loop().call_later(1, kick)
            return


# ------------------------------------------------------------------ exécution
def kick() -> None:
    """Démarre autant d'investigations en attente que l'instance peut en exécuter (à appeler depuis la boucle asyncio)."""
    if _closing:
        return
    while len(RUNNING) < max(1, get_settings().max_concurrent_investigations):
        investigation_id = claim()
        if investigation_id is None:
            break
        task = asyncio.create_task(_execute(investigation_id))
        RUNNING[investigation_id] = task
        task.add_done_callback(lambda t, i=investigation_id: _finished(i, t))
    _watch_queue()


def _finished(investigation_id: str, task: asyncio.Task) -> None:
    RUNNING.pop(investigation_id, None)
    if task.cancelled():  # arrêt demandé : stop() ou la fermeture du serveur décide de la suite
        return
    if task.exception():
        log.error("Investigation %s", investigation_id, exc_info=task.exception())
    kick()


def _watch_queue() -> None:
    """Surveille la file tant qu'une autre instance y travaille (déploiement, bail à expirer). Sans travail en attente,
    aucune requête : la base peut se mettre en veille."""
    global _poller
    if _poller and not _poller.done() and _poller.get_loop() is asyncio.get_running_loop():
        return
    if _others_active():
        _poller = asyncio.create_task(_poll())


def _others_active() -> bool:
    with SessionLocal() as db:
        ids = db.scalars(select(Investigation.id).where(Investigation.status.in_(("running", "pending"))))
        return any(i not in RUNNING for i in ids)


async def _poll() -> None:
    while not _closing:
        await asyncio.sleep(POLL)
        try:
            if not _others_active():
                return
            kick()
        except Exception as exc:
            log.warning("Examen de la file impossible : %s", exc)


async def run_investigation(investigation_id: str) -> None:
    """Exécute une investigation précise et attend sa fin."""
    if claim(only=investigation_id):
        await _execute(investigation_id)


async def _execute(investigation_id: str) -> None:
    from .doc_cache import purge as purge_documents
    from .http import purge_cache

    heartbeat = asyncio.create_task(_heartbeat(investigation_id, asyncio.current_task()))
    try:
        if get_settings().worker_process:
            await _run_in_subprocess(investigation_id)
        else:
            await run_here(investigation_id, OWNER)
    except asyncio.CancelledError:
        _settle(investigation_id, OWNER)  # sans effet si le processus fils a conclu lui-même
        raise
    finally:
        heartbeat.cancel()
        gc.collect()
    try:
        await asyncio.to_thread(purge_cache)
        await asyncio.to_thread(purge_documents)
    except Exception as exc:
        log.warning("Purge du cache impossible : %s", exc)


async def run_here(investigation_id: str, owner: str) -> None:
    """Exécute l'investigation dans ce processus (processus fils, ou API si WORKER_PROCESS=false)."""
    from .investigation import Investigator

    with SessionLocal() as db:
        inv = db.get(Investigation, investigation_id)
        if not inv:
            return
        investigator = Investigator(db, inv)
        try:
            await investigator.run()
        except asyncio.CancelledError:
            db.rollback()
            _settle(investigation_id, owner)
            raise
        except Exception as exc:
            log.error("Investigation %s en erreur : %s", investigation_id, traceback.format_exc())
            db.rollback()
            db.expire_all()
            if not investigator.done_steps:  # rien à reprendre : une relance repart de zéro
                clear(db, investigation_id)
            _give_up(db.get(Investigation, investigation_id), str(exc), prefix="Échec : ")
            db.commit()


async def _run_in_subprocess(investigation_id: str) -> None:
    """Exécute l'investigation dans un processus fils. Annulation : SIGTERM au fils, qui conclut (arrêt demandé) ou rend
    l'investigation à la file (fermeture du serveur). Fin anormale (ex. manque de mémoire) : erreur claire, API intacte."""
    import os
    import sys
    from pathlib import Path

    env = {**os.environ, "MALLOC_ARENA_MAX": "2",
           # le processus de l'API occupe ~100 Mo : le fils doit rester sous ~300 Mo sur une instance de 512 Mo
           "MEMORY_SOFT_LIMIT_MB": os.environ.get("WORKER_MEMORY_SOFT_LIMIT_MB", "300")}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.worker", investigation_id, OWNER, cwd=str(Path(__file__).resolve().parents[2]), env=env,
    )
    try:
        code = await proc.wait()
    except asyncio.CancelledError:
        if proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), 20)
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
        raise
    if code == 0:
        return
    log.error("Processus de l'investigation %s terminé avec le code %s", investigation_id, code)
    with SessionLocal() as db:
        inv = db.get(Investigation, investigation_id)
        if inv and inv.status == "running":
            retry = ("Reprenez-la là où elle s'est arrêtée, ou relancez-la avec une profondeur plus faible."
                     if checkpoint_row(db, investigation_id) else "Relancez-la avec une profondeur plus faible.")
            if code in (-9, 137):
                _give_up(inv, f"Investigation arrêtée par manque de mémoire{_last_memory(inv)}. Le serveur reste disponible. {retry}")
            else:
                _give_up(inv, f"Le processus d'analyse s'est arrêté de façon inattendue (code {code}). {retry}")
            db.commit()


# ------------------------------------------------------------------ arrêt
def _settle(investigation_id: str, owner: str) -> None:
    """Après une annulation : conclusion partielle si l'utilisateur a demandé l'arrêt, retour en file sinon."""
    with SessionLocal() as db:
        inv = db.get(Investigation, investigation_id)
        if not inv or inv.status != "running" or inv.lease_owner != owner:
            return
        if checkpoint_row(db, investigation_id, STOP):
            finalize_partial(db, inv, STOP_REASON)
            return
        inv.status = "pending"
        inv.lease_owner = inv.lease_until = None
        add_log(inv, "Arrêt du serveur : l'investigation reprendra automatiquement au redémarrage", "warning")
        db.commit()


async def stop(db: Session, inv: Investigation) -> None:
    """Arrête une investigation ; les données collectées sont conservées et la collecte pourra être reprise."""
    if not checkpoint_row(db, inv.id, STOP):
        db.add(InvestigationCheckpoint(investigation_id=inv.id, key=STOP, value={}))
    db.commit()
    task = RUNNING.get(inv.id)
    if task and not task.done():
        task.cancel()
        await asyncio.wait([task], timeout=25)
    db.expire_all()
    inv = db.get(Investigation, inv.id)
    if inv is None or inv.status not in ("running", "pending"):
        kick()
        return
    lease = inv.lease_until and (inv.lease_until if inv.lease_until.tzinfo else inv.lease_until.replace(tzinfo=timezone.utc))
    if inv.status == "running" and inv.lease_owner != OWNER and lease and lease > _now():
        return  # exécutée par une autre instance, qui verra la demande au prochain renouvellement du bail
    finalize_partial(db, inv, STOP_REASON)
    kick()


async def shutdown() -> None:
    """Fermeture du serveur : les investigations en cours retournent en file avec leur point de reprise."""
    global _closing
    _closing = True
    if _poller:
        _poller.cancel()
    tasks = list(RUNNING.values())
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=25)


def startup() -> None:
    global _closing
    _closing = False
    kick()


def finalize_partial(db: Session, inv: Investigation, reason: str) -> None:
    """Conclut une investigation arrêtée : signaux et synthèse (sans réseau) sur les données déjà collectées."""
    from .ai import build_context, deterministic_summary
    from .redflags import detect_red_flags

    try:
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv.id, Entity.is_root.is_(True)))
        if root:
            detect_red_flags(db, inv)
            if root.kind == "person":
                from .person import build_profile
                root.data = {**(root.data or {}), "profil_personne": build_profile(db, inv, root)}
            inv.summary = deterministic_summary(build_context(db, inv)) + f"\n\nRésultats PARTIELS : {reason}."
            inv.summary_engine = "règles (résultats partiels)"
            inv.status = "done"
        else:
            inv.status, inv.error = "stopped", reason
    except Exception as exc:  # ne jamais laisser l'investigation bloquée « en cours »
        log.exception("Conclusion partielle de %s", inv.id)
        db.rollback()
        inv = db.get(Investigation, inv.id)
        inv.status, inv.error = "stopped", f"{reason} ({exc})"
    inv.finished_at = _now()
    inv.lease_owner = inv.lease_until = None
    if stop_row := checkpoint_row(db, inv.id, STOP):
        db.delete(stop_row)
    add_log(inv, reason, "warning")
    db.commit()
