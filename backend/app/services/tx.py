"""Transactions courtes et reprise après une coupure de la base.

Règle : aucune transaction ne reste ouverte pendant une attente longue (réseau, OCR, IA). L'hébergeur de la base coupe
les connexions inactives en cours de transaction (5 min chez Neon), et la session devient alors inutilisable."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import inspect
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, PendingRollbackError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import Entity, Investigation

log = logging.getLogger(__name__)


def connection_lost(exc: Exception) -> bool:
    """Connexion coupée par le serveur (délai d'inactivité, redémarrage de la base) : l'écriture peut être rejouée."""
    return (isinstance(exc, (PendingRollbackError, OperationalError, InterfaceError))
            or (isinstance(exc, DBAPIError) and exc.connection_invalidated))


class Transactions:
    """Écritures d'une investigation. La classe qui en hérite fournit la session, l'investigation et les entités en mémoire."""

    db: Session
    inv: Investigation
    entities: dict[str, Entity]
    active: bool

    def rollback(self):
        """Annule la transaction et oublie les entités qui n'ont jamais été enregistrées."""
        self.db.rollback()
        self.entities = {k: e for k, e in self.entities.items() if inspect(e).persistent}

    def checkpoint(self):
        """Valide les écritures en cours et rend la connexion : à appeler avant toute attente longue.
        Si la session est déjà invalidée, elle est remise en état et la perte éventuelle est inscrite au journal."""
        if not self.db.is_active:  # échec précédent, déjà signalé par l'étape concernée
            self.rollback()
            return
        try:
            if self.active:
                self.save_state(progressed=False)
            self.db.commit()
        except SQLAlchemyError as exc:
            self.rollback()
            if not connection_lost(exc):
                raise
            log.warning("Connexion à la base perdue : %s", exc)
            self._commit_retry(lambda: self._append_log({
                "t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": "warning",
                "msg": "Connexion à la base interrompue puis rétablie : les dernières écritures de l'étape en cours ont pu être perdues"}))

    def write(self, fn):
        """Écriture courte et rejouable : fn modifie la base, le commit suit aussitôt. Si la connexion a été coupée,
        fn est rejouée une fois sur une connexion neuve ; elle ne doit donc modifier que des objets de la base."""
        self.checkpoint()  # les changements antérieurs ne doivent pas être emportés par une annulation
        return self._commit_retry(fn)

    def _commit_retry(self, fn):
        for attempt in (1, 2):
            try:
                out = fn()
                self.db.commit()
                return out
            except SQLAlchemyError as exc:
                self.rollback()
                if attempt == 2 or not connection_lost(exc):
                    raise
                log.warning("Écriture rejouée après une coupure de la base : %s", exc)

    def _append_log(self, entry: dict):
        self.inv.log = [*(self.inv.log or []), entry]

    async def replay(self, fn):
        """Traitement mêlant écritures et attentes, rejoué une fois en entier si la base a coupé la connexion.
        fn doit pouvoir être relancée : les entités et relations déjà enregistrées sont retrouvées, pas recréées."""
        for attempt in (1, 2):
            self.checkpoint()
            try:
                out = await fn()
                self.db.commit()
                return out
            except SQLAlchemyError as exc:
                self.rollback()
                if attempt == 2 or not connection_lost(exc):
                    raise
                self.replayed = True
                log.warning("Traitement rejoué après une coupure de la base : %s", exc)
