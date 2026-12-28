"""Surveillance : entreprises suivies, vérifications et alertes ; historique et journal des changements."""
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Alert, CompanyChange, CompanySnapshot, Investigation, Watch
from ..services import history
from ..services import watch as svc

router = APIRouter(prefix="/api")


class WatchCreate(BaseModel):
    siren: str = Field(pattern=r"^\d{9}$")
    label: str = Field(default="", max_length=300)
    emails: str = Field(default="", max_length=500)
    investigation_id: str | None = None


class WatchLines(BaseModel):
    texte: str = Field(min_length=1, max_length=60_000)


class WatchItem(BaseModel):
    siren: str = Field(pattern=r"^\d{9}$")
    label: str = Field(default="", max_length=300)


class WatchImport(BaseModel):
    entreprises: list[WatchItem] = Field(min_length=1, max_length=svc.MAX_IMPORT)
    emails: str = Field(default="", max_length=500)


class WatchUpdate(BaseModel):
    emails: str = Field(default="", max_length=500)


def _emails(v: str) -> str:
    items = [e.strip() for e in re.split(r"[,;\s]+", v or "") if e.strip()]
    bad = [e for e in items if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e)]
    if bad:
        raise HTTPException(422, f"Adresse e-mail invalide : {bad[0]}")
    return ", ".join(items)


def watch_out(w: Watch, unread: int = 0) -> dict:
    return {"id": w.id, "siren": w.siren, "label": w.label, "emails": w.emails, "investigation_id": w.investigation_id,
            "created_at": w.created_at, "last_checked_at": w.last_checked_at, "last_error": w.last_error,
            "dirigeants": list((w.baseline or {}).get("dirigeants", {}).values()), "unread": unread,
            "inpi": (w.baseline or {}).get("inpi"), "introuvable": (w.baseline or {}).get("trouvee") is False}


def alert_out(a: Alert, label: str | None = None) -> dict:
    return {"id": a.id, "watch_id": a.watch_id, "label": label, "created_at": a.created_at, "kind": a.kind,
            "severity": a.severity, "title": a.title, "detail": a.detail, "url": a.url, "read": a.read, "emailed": a.emailed}


@router.get("/watches")
def list_watches(db: Session = Depends(get_db)):
    unread = dict(db.execute(select(Alert.watch_id, func.count()).where(Alert.read.is_(False)).group_by(Alert.watch_id)).all())
    return [watch_out(w, unread.get(w.id, 0)) for w in db.scalars(select(Watch).order_by(Watch.created_at.desc()))]


@router.post("/watches", status_code=201)
async def create_watch(body: WatchCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Watch).where(Watch.siren == body.siren)):
        raise HTTPException(409, "Cette entreprise est déjà surveillée")
    w = Watch(siren=body.siren, label=body.label or body.siren, emails=_emails(body.emails), investigation_id=body.investigation_id)
    db.add(w)
    db.commit()
    await svc.check_watch(db, w)  # première vérification : fixe l'état de référence
    return watch_out(w)


@router.post("/watches/preview")
async def preview_import(body: WatchLines, db: Session = Depends(get_db)):
    """Reconnaît une liste de SIREN, SIRET ou noms, sans rien enregistrer."""
    return await svc.resolve_lines(db, body.texte)


@router.post("/watches/import", status_code=201)
def import_watches(body: WatchImport, db: Session = Depends(get_db)):
    """Ajoute les entreprises retenues. La première vérification, qui fixe leur référence, se fait par lots via /watches/run."""
    emails = _emails(body.emails)
    known = set(db.scalars(select(Watch.siren)))
    added = 0
    for x in body.entreprises:
        if x.siren in known:
            continue
        known.add(x.siren)
        db.add(Watch(siren=x.siren, label=x.label or x.siren, emails=emails))
        added += 1
    db.commit()
    return {"ajoutees": added, "deja_suivies": len(body.entreprises) - added}


@router.patch("/watches/{watch_id}")
def update_watch(watch_id: str, body: WatchUpdate, db: Session = Depends(get_db)):
    w = db.get(Watch, watch_id) or _404()
    w.emails = _emails(body.emails)
    db.commit()
    return watch_out(w)


@router.delete("/watches/{watch_id}", status_code=204)
def delete_watch(watch_id: str, db: Session = Depends(get_db)):
    w = db.get(Watch, watch_id) or _404()
    db.query(Alert).filter(Alert.watch_id == w.id).delete()
    db.delete(w)
    db.commit()


@router.post("/watches/run")
async def run_watches(depuis: datetime | None = None, budget: int = Query(480, ge=1, le=540), nouvelles: bool = False, db: Session = Depends(get_db)):
    """Vérifie les entreprises surveillées, par lots (appelé chaque jour par la tâche planifiée). Rappeler avec le `depuis` reçu
    tant que `restantes` n'est pas nul. `nouvelles` : seulement celles qui n'ont jamais été vérifiées."""
    return await svc.run_all(db, depuis if not nouvelles else datetime(1970, 1, 1, tzinfo=timezone.utc), budget)


@router.post("/watches/{watch_id}/check")
async def check_one(watch_id: str, db: Session = Depends(get_db)):
    w = db.get(Watch, watch_id) or _404()
    created = await svc.check_watch(db, w)
    return {"alertes": len(created), "watch": watch_out(w), "erreur": w.last_error}


@router.get("/alerts")
def list_alerts(unread: bool = False, limit: int = 200, db: Session = Depends(get_db)):
    labels = dict(db.execute(select(Watch.id, Watch.label)).all())
    q = select(Alert).order_by(Alert.created_at.desc()).limit(min(limit, 500))
    if unread:
        q = q.where(Alert.read.is_(False))
    return [alert_out(a, labels.get(a.watch_id)) for a in db.scalars(q)]


@router.post("/alerts/read-all")
def read_all(db: Session = Depends(get_db)):
    db.query(Alert).filter(Alert.read.is_(False)).update({"read": True})
    db.commit()
    return {"ok": True}


@router.get("/changes")
def list_changes(siren: str | None = None, kind: str | None = None, severity: str | None = None, limit: int = 200,
                 db: Session = Depends(get_db)):
    """Journal des changements de toutes les sociétés déjà passées en revue (investigations et surveillance)."""
    q = select(CompanyChange).order_by(CompanyChange.detected_at.desc()).limit(max(1, min(limit, 1000)))
    if siren:
        q = q.where(CompanyChange.siren == siren)
    if kind:
        q = q.where(CompanyChange.kind == kind)
    if severity:
        q = q.where(CompanyChange.severity == severity)
    watched = set(db.scalars(select(Watch.siren)))
    return [{**history.change_out(c), "watched": c.siren in watched} for c in db.scalars(q)]


@router.get("/companies/{siren}/history")
def company_history(siren: str, db: Session = Depends(get_db)):
    if not re.fullmatch(r"\d{9}", siren):
        raise HTTPException(422, "SIREN invalide")
    snaps = list(db.scalars(select(CompanySnapshot).where(CompanySnapshot.siren == siren)
                            .order_by(CompanySnapshot.taken_at.desc()).limit(200)))
    changes = list(db.scalars(select(CompanyChange).where(CompanyChange.siren == siren)
                              .order_by(CompanyChange.detected_at.desc()).limit(500)))
    ref, _ = history.reference_for(db, siren)
    return {"siren": siren, "label": snaps[0].label if snaps else None,
            "watched": db.scalar(select(Watch.id).where(Watch.siren == siren)) is not None,
            "passages": len(snaps), "premier_passage": snaps[-1].taken_at if snaps else None,
            "etat_connu": history.snapshot_out(CompanySnapshot(siren=siren, label="", origin="", state=ref))["state"] if ref else None,
            "snapshots": [{k: v for k, v in history.snapshot_out(s).items() if k != "state"} for s in snaps],
            "changes": [history.change_out(c) for c in changes]}


@router.get("/investigations/{inv_id}/changes")
def investigation_changes(inv_id: str, db: Session = Depends(get_db)):
    """Historique de la société enquêtée et changements relevés par cette investigation sur les sociétés liées."""
    inv = db.get(Investigation, inv_id) or _404()
    out = company_history(inv.root_siren, db) if inv.root_siren else {"snapshots": [], "changes": [], "passages": 0}
    linked = db.scalars(select(CompanyChange).where(CompanyChange.investigation_id == inv_id,
                                                    CompanyChange.siren != (inv.root_siren or "")).order_by(CompanyChange.detected_at.desc()))
    return {**out, "societes_liees": [history.change_out(c) for c in linked]}


def _404():
    raise HTTPException(404, "Introuvable")
