"""Actes et comptes déjà lus, communs à toutes les investigations et identifiés par leur empreinte SHA-256.

Un document déposé ne change jamais. Une fois ses pages lues, il n'est plus ni téléchargé ni soumis à l'OCR, même s'il est
retrouvé sous une autre adresse. Le volume est plafonné : les documents les plus anciennement utilisés sont retirés."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import delete, func, select

from ..config import get_settings
from ..connectors import registry
from ..db import SessionLocal
from ..models import DocumentFile, DocumentPages
from .page_store import ENGINE, SUFFIX, PageStore

log = logging.getLogger(__name__)
DOWNLOAD_MAX = 900  # secondes, nouveaux essais compris : un serveur qui répond au compte-gouttes ne bloque pas la suite


@dataclass
class Deposit:
    path: str                  # PDF local (absent si les pages connues suffisent) ; pages connues dans path + SUFFIX
    sha256: str
    size: int
    fetched_at: datetime       # téléchargement du PDF
    cached: bool = False       # vrai si le document n'a pas été téléchargé de nouveau

    def keep(self) -> None:
        """Enregistre en base les pages lues jusqu'ici : une coupure pendant un long document ne les perd pas."""
        try:
            _save(self)
        except Exception:
            log.exception("Cache des documents : écriture impossible")


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _restore(db, sha: str, path: str) -> bool:
    row = db.get(DocumentPages, (sha, ENGINE))
    if row is None:
        return False
    with open(path + SUFFIX, "wb") as f:
        f.write(row.body)
    row.used_at = datetime.now(timezone.utc)
    return True


def _find(url: str, path: str) -> Deposit | None:
    with SessionLocal() as db:
        known = db.get(DocumentFile, url)
        if known is None or not _restore(db, known.sha256, path):
            return None
        out = Deposit(path, known.sha256, known.size, _aware(known.fetched_at), cached=True)
        db.commit()
        return out


def fully_read(url: str, accounts: bool = False) -> bool:
    """Vrai si ce document peut être analysé sans téléchargement ni OCR."""
    with SessionLocal() as db:
        known = db.get(DocumentFile, url)
        row = db.get(DocumentPages, (known.sha256, ENGINE)) if known else None
        return bool(row and (row.complete_accounts if accounts else row.complete))


def _register(url: str, dep: Deposit) -> None:
    with SessionLocal() as db:
        db.merge(DocumentFile(url=url, sha256=dep.sha256, size=dep.size, fetched_at=dep.fetched_at))
        _restore(db, dep.sha256, dep.path)
        db.commit()


def _save(dep: Deposit) -> None:
    pages = dep.path + SUFFIX
    if not os.path.exists(pages):
        return
    store = PageStore(pages)
    if store.total is None:
        return
    with open(pages, "rb") as f:
        body = f.read()
    with SessionLocal() as db:
        db.merge(DocumentPages(sha256=dep.sha256, engine=ENGINE, pages_total=store.total, complete=store.complete(),
                               complete_accounts=store.complete(accounts=True), body=body, size=len(body),
                               used_at=datetime.now(timezone.utc)))
        db.commit()


@contextlib.asynccontextmanager
async def deposit(url: str, accounts: bool = False):
    """Ouvre un acte ou des comptes de l'INPI. Les pages lues pendant le bloc sont conservées, même s'il échoue.
    Le cache est un confort : s'il est inaccessible, le document est simplement téléchargé et lu."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "document.pdf")
        pages = path + SUFFIX
        dep = None
        try:
            dep = _find(url, path)
        except Exception:
            log.exception("Cache des documents illisible")
        if dep is None or not PageStore(pages).complete(accounts):
            size = await asyncio.wait_for(registry.inpi.download_pdf(url, path), DOWNLOAD_MAX)
            with open(path, "rb") as f:
                sha = hashlib.file_digest(f, "sha256").hexdigest()
            if dep is not None and dep.sha256 != sha:
                os.unlink(pages)  # contenu remplacé à la même adresse : les pages connues sont celles d'un autre document
            dep = Deposit(path, sha, size, datetime.now(timezone.utc))
            try:
                _register(url, dep)
            except Exception:
                log.exception("Cache des documents : écriture impossible")
        before = os.stat(pages).st_mtime_ns if os.path.exists(pages) else None
        try:
            yield dep
        finally:
            if os.path.exists(pages) and os.stat(pages).st_mtime_ns != before:
                dep.keep()


def purge(max_mb: int | None = None) -> int:
    """Retire les documents les plus anciennement utilisés au-delà du volume autorisé, et les lectures d'un ancien moteur."""
    budget = (get_settings().document_cache_max_mb if max_mb is None else max_mb) * 1_000_000
    with SessionLocal() as db:
        n = db.execute(delete(DocumentPages).where(DocumentPages.engine != ENGINE)).rowcount
        total = func.sum(DocumentPages.size).over(order_by=(DocumentPages.used_at.desc(), DocumentPages.sha256))
        ranked = select(DocumentPages.sha256, total.label("total")).subquery()
        n += db.execute(delete(DocumentPages).where(DocumentPages.sha256.in_(select(ranked.c.sha256).where(ranked.c.total > budget)))
                        .execution_options(synchronize_session=False)).rowcount
        db.execute(delete(DocumentFile).where(DocumentFile.sha256.not_in(select(DocumentPages.sha256)))
                   .execution_options(synchronize_session=False))
        db.commit()
    return n
