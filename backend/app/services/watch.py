"""Surveillance des entreprises : alerte en cas de changement de dirigeant, de procédure collective,
de radiation ou de nouvelle annonce BODACC.

Chaque vérification compare l'état actuel (Annuaire des entreprises + BODACC, sans cache) à l'état de
référence enregistré à la vérification précédente. Les vérifications sont lancées :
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
from .http import get_json, request
from .qualify import normalize

log = logging.getLogger(__name__)
PROCEDURE_FAMILIES = {"collective", "conciliation", "retablissement_professionnel"}


def officer_set(dirigeants: list[dict]) -> dict[str, str]:
    """Clé stable par dirigeant -> libellé lisible (nom, prénom, qualité)."""
    out = {}
    for d in dirigeants or []:
        if d.get("type_dirigeant") == "personne morale":
            name = d.get("denomination") or d.get("siren") or "?"
            key = f"pm:{d.get('siren') or normalize(name)}"
        else:
            name = f"{(d.get('prenoms') or '').split(' ')[0]} {d.get('nom') or ''}".strip()
            key = f"pp:{normalize(d.get('nom'))}|{normalize((d.get('prenoms') or '').split(' ')[0])}|{(d.get('date_de_naissance') or '')[:7]}"
        out[key] = f"{name} ({d.get('qualite') or 'dirigeant'})"
    return out


def snapshot_from_company(company: dict) -> dict:
    return {"dirigeants": officer_set(company.get("dirigeants") or []), "etat": company.get("etat_administratif"),
            "label": company.get("nom_complet")}


def diff(baseline: dict, current: dict) -> list[dict]:
    """Alertes déduites de la comparaison de deux instantanés (fonction pure, testée)."""
    alerts = []
    old, new = baseline.get("dirigeants") or {}, current.get("dirigeants") or {}
    if baseline:  # pas d'alerte à la première vérification (simple référence)
        gone = [old[k] for k in old if k not in new]
        came = [new[k] for k in new if k not in old]
        if gone or came:
            parts = ([f"arrivée : {', '.join(came)}"] if came else []) + ([f"départ : {', '.join(gone)}"] if gone else [])
            alerts.append({"kind": "dirigeants", "severity": "medium", "title": "Changement de dirigeants",
                           "detail": " ; ".join(parts)})
        if baseline.get("etat") and current.get("etat") and baseline["etat"] != current["etat"]:
            alerts.append({"kind": "etat", "severity": "high",
                           "title": "Entreprise cessée" if current["etat"] == "C" else "Changement d'état administratif",
                           "detail": f"{baseline['etat']} → {current['etat']}"})
    return alerts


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


async def check_watch(db: Session, w: Watch) -> list[Alert]:
    now = datetime.now(timezone.utc)
    created = []
    try:
        company = await fetch_company_fresh(w.siren)
        current = snapshot_from_company(company) if company else {}
        since = (w.last_checked_at or w.created_at or now).date() - timedelta(days=3)
        if not w.last_checked_at:
            since = now.date() - timedelta(days=30)  # première vérification : annonces du dernier mois en référence
        annonces = await fetch_bodacc_recent(w.siren, since)
        base = w.baseline or {}
        seen = set(base.get("bodacc_ids") or [])
        items = diff(base, current) if company else []
        items += bodacc_alerts(annonces, seen) if base else []  # la première vérification fixe la référence
        for it in items:
            a = Alert(watch_id=w.id, **it)
            db.add(a)
            created.append(a)
        w.baseline = {**current, "bodacc_ids": sorted(seen | {a["id"] for a in annonces})[-300:],
                      "checked": now.isoformat()} if company else {**base, "bodacc_ids": sorted(seen | {a["id"] for a in annonces})[-300:]}
        if company and company.get("nom_complet"):
            w.label = company["nom_complet"]
        w.last_checked_at, w.last_error = now, None
    except Exception as exc:  # une source indisponible ne doit pas bloquer les autres entreprises
        log.exception("Surveillance %s", w.siren)
        w.last_error = f"{type(exc).__name__}: {exc}"[:500]
    db.commit()
    if created:
        send_alert_email(w, created)
        for a in created:
            a.emailed = bool(w.emails and get_settings().smtp_host)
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
