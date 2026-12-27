"""Surveillance des entreprises : alerte en cas de changement de dirigeant, de capital, de siège, de dénomination,
de procédure collective, de dépôt de comptes, de radiation ou de nouvelle annonce BODACC.

Chaque vérification relève l'état actuel (Annuaire des entreprises + BODACC, sans cache) et le confie au
journal des changements (services/history.py), qui le compare au dernier état connu de la société, que celui-ci
vienne d'une vérification précédente ou d'une investigation. Les vérifications sont lancées :
- à la demande (bouton « Vérifier maintenant ») ;
- chaque jour par une tâche planifiée gratuite (GitHub Actions, .github/workflows/surveillance.yml), car
  l'offre gratuite de Render met le serveur en veille et ne permet pas de tâche de fond fiable.
Alertes affichées dans l'application et, si SMTP_* est configuré, envoyées par e-mail."""
from __future__ import annotations

import logging
import smtplib
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..connectors.bodacc import BASE as BODACC_BASE, parse_announcement
from ..models import Alert, Watch
from . import history
from .history import PROCEDURE_FAMILIES, officer_set  # noqa: F401  (réexportés)
from .http import get_json, request

log = logging.getLogger(__name__)
# Familles déjà suivies par le journal des changements (history) : pas d'alerte « annonce BODACC » en double
HANDLED_FAMILIES = {"collective", "conciliation", "retablissement_professionnel", "radiation", "dpc"}


def snapshot_from_company(company: dict) -> dict:
    return {"dirigeants": officer_set(company.get("dirigeants") or []), "etat": company.get("etat_administratif"),
            "label": company.get("nom_complet")}


def bodacc_alerts(annonces: list[dict], seen_ids: set[str]) -> list[dict]:
    out = []
    for a in annonces:
        if a["id"] in seen_ids:
            continue
        fam = a.get("famille")
        if fam in PROCEDURE_FAMILIES:
            kind, sev, title = "procedure", "high", f"Procédure : {(a.get('jugement') or {}).get('nature') or a.get('famille_lib')}"
        elif fam == "radiation":
            kind, sev, title = "radiation", "high", "Radiation publiée au BODACC"
        else:
            kind, sev, title = "bodacc", "low", f"Annonce BODACC : {a.get('famille_lib')}"
        out.append({"kind": kind, "severity": sev, "title": f"{title} ({a.get('date')})",
                    "detail": (a.get("descriptif") or "")[:800], "url": a.get("url")})
    return out


async def fetch_bodacc_recent(siren: str, since: date) -> list[dict]:
    res = await request("GET", BODACC_BASE, params={
        "where": f'registre like "{siren}" and dateparution >= date\'{since.isoformat()}\'',
        "order_by": "dateparution desc", "limit": 50}, use_cache=False)
    return [parse_announcement(r) for r in res.json().get("results", []) if siren in (r.get("registre") or [])]


async def fetch_company_fresh(siren: str) -> dict | None:
    from ..connectors.annuaire import BASE

    _, payload = await get_json(f"{BASE}/search", params={"q": siren, "per_page": 5}, use_cache=False)
    return next((r for r in payload.get("results", []) if r.get("siren") == siren), None)


async def fetch_bodacc_full(siren: str) -> list[dict]:
    from ..connectors import registry

    return (await registry.bodacc.announcements(siren, max_records=500)).data


async def check_watch(db: Session, w: Watch) -> list[Alert]:
    now = datetime.now(timezone.utc)
    created: list[Alert] = []
    try:
        db.commit()  # pas de transaction ouverte pendant les appels réseau
        company = await fetch_company_fresh(w.siren)
        ref, _ = history.reference_for(db, w.siren)
        db.commit()
        if "procedures" in (ref.get("complet") or []):
            since = (w.last_checked_at or w.created_at or now).date() - timedelta(days=3)
            annonces, scope = await fetch_bodacc_recent(w.siren, since), "recent"
        else:  # aucune lecture complète du BODACC connue : on lit tout l'historique pour fixer la référence
            annonces, scope = await fetch_bodacc_full(w.siren), "complet"
        base = w.baseline or {}
        seen = set(base.get("bodacc_ids") or [])
        if company or annonces:
            state = history.build_state(company, annonces, scope)
            changes = history.record(db, w.siren, state, "surveillance", w.investigation_id,
                                     label=(company or {}).get("nom_complet") or w.label, alert_watch=False)
            for c in changes:
                a = Alert(watch_id=w.id, kind=c.kind, severity=c.severity, title=c.title, detail=c.detail, url=c.url)
                db.add(a)
                created.append(a)
        if base:  # autres annonces BODACC (modifications, ventes…) : la première vérification fixe la référence
            others = [a for a in annonces if a.get("famille") not in HANDLED_FAMILIES]
            for it in bodacc_alerts(others, seen):
                a = Alert(watch_id=w.id, **it)
                db.add(a)
                created.append(a)
        ids = sorted(seen | {a["id"] for a in annonces if a.get("id")})[-300:]
        w.baseline = {**(snapshot_from_company(company) if company else base), "bodacc_ids": ids, "checked": now.isoformat()}
        if company and company.get("nom_complet"):
            w.label = company["nom_complet"]
        w.last_checked_at, w.last_error = now, None
    except Exception as exc:  # une source indisponible ne doit pas bloquer les autres entreprises
        db.rollback()
        log.exception("Surveillance %s", w.siren)
        w = db.get(Watch, w.id)
        w.last_error = f"{type(exc).__name__}: {exc}"[:500]
        created = []
    db.commit()
    if created:
        sent = send_alert_email(w, created)
        for a in created:
            a.emailed = sent
        db.commit()
    return created


async def run_all(db: Session) -> dict:
    watches = list(db.scalars(select(Watch).order_by(Watch.last_checked_at.asc().nulls_first())))
    total = 0
    for w in watches:
        total += len(await check_watch(db, w))
    return {"entreprises": len(watches), "alertes": total}


def send_alert_email(w: Watch, alerts: list[Alert]) -> bool:
    s = get_settings()
    to = [e.strip() for e in (w.emails or "").split(",") if e.strip()]
    if not (s.smtp_host and to):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"[OSINT Investigator] {len(alerts)} alerte(s) : {w.label}"
    msg["From"] = s.smtp_from or s.smtp_user
    msg["To"] = ", ".join(to)
    lines = [f"Surveillance de {w.label} (SIREN {w.siren}) :", ""]
    for a in alerts:
        lines += [f"- {a.title}", f"  {a.detail or ''}", f"  {a.url or ''}", ""]
    if s.public_web_url:
        lines.append(f"Voir dans l'application : {s.public_web_url.rstrip('/')}/surveillance")
    msg.set_content("\n".join(lines))
    try:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as smtp:
            smtp.starttls()
            if s.smtp_user:
                smtp.login(s.smtp_user, s.smtp_password or "")
            smtp.send_message(msg)
        return True
    except Exception:
        log.exception("Envoi de l'e-mail d'alerte impossible")
        return False
