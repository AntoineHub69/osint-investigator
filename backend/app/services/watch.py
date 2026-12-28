"""Surveillance des entreprises : alerte en cas de changement de dirigeant, de capital, de siège, de dénomination,
de procédure collective, de dépôt de comptes, de radiation ou de nouvelle annonce BODACC.

Chaque vérification relève l'état actuel (Annuaire des entreprises + BODACC, sans cache) et le confie au
journal des changements (services/history.py), qui le compare au dernier état connu de la société, que celui-ci
vienne d'une vérification précédente ou d'une investigation. Les vérifications sont lancées :
- à la demande (bouton « Vérifier maintenant ») ;
- chaque jour par une tâche planifiée gratuite (GitHub Actions, .github/workflows/surveillance.yml), car
  l'offre gratuite de Render met le serveur en veille et ne permet pas de tâche de fond fiable ;
- par l'API elle-même dès qu'elle est éveillée, pour les entreprises non vérifiées depuis 20 heures (start_auto).
Une vérification avance par lots limités en temps : une coupure ou une longue liste reprend là où elle s'est arrêtée.
Si l'INPI est configuré, les actes et comptes déposés sont comparés à la liste déjà connue.
Alertes affichées dans l'application et, si SMTP_* est configuré, envoyées par e-mail."""
from __future__ import annotations

import asyncio
import logging
import re
import smtplib
import time
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage

from sqlalchemy import and_, func, or_, select, update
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


async def fetch_inpi_documents(siren: str) -> list[dict] | None:
    """Actes et comptes déposés à l'INPI, ou None si le compte INPI n'est pas configuré."""
    from ..connectors import registry

    if not registry.inpi.is_configured():
        return None
    return (await registry.inpi.attachments(siren)).data["documents"]


def _fr(day) -> str:
    d = str(day or "")[:10]
    return "/".join(reversed(d.split("-"))) if len(d) == 10 else "date inconnue"


def inpi_alerts(siren: str, docs: list[dict], known: set[str], closings: set[str]) -> list[dict]:
    """Documents apparus depuis la dernière vérification. Des comptes déjà signalés par le BODACC ne le sont pas deux fois."""
    out = []
    for d in docs:
        if not d.get("id") or f"{d['kind']}:{d['id']}" in known:
            continue
        url = f"https://data.inpi.fr/entreprises/{siren}"
        if d["kind"] == "acte":
            out.append({"kind": "acte_inpi", "severity": "medium", "title": f"Nouvel acte à l'INPI : {d.get('title') or 'Acte'}"[:500],
                        "detail": f"Déposé le {_fr(d.get('date'))}. Relancer l'investigation pour le lire.", "url": url})
        elif str(d.get("date_cloture") or "")[:10] not in closings:
            out.append({"kind": "comptes_inpi", "severity": "low", "title": f"Nouveau dépôt à l'INPI : {d.get('title') or 'Comptes annuels'}"[:500],
                        "detail": f"Déposé le {_fr(d.get('date'))}.", "url": url})
    return out


async def check_watch(db: Session, w: Watch) -> list[Alert]:
    now = datetime.now(timezone.utc)
    created: list[Alert] = []
    w.last_attempt_at = now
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
        docs, inpi_error = None, None
        try:
            docs = await fetch_inpi_documents(w.siren)
        except Exception as exc:  # l'INPI en panne ne fait pas perdre la vérification du registre et du BODACC
            log.warning("Surveillance %s : INPI indisponible (%s)", w.siren, exc)
            inpi_error = f"{type(exc).__name__}: {exc}"[:300]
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
        known_docs = base.get("inpi_ids")
        if docs is not None:
            if known_docs is not None:  # première lecture de l'INPI : elle sert de référence
                closings = {str(x)[:10] for x in (history.reference_for(db, w.siren)[0].get("depots_comptes") or [])}
                for it in inpi_alerts(w.siren, docs, set(known_docs), closings):
                    a = Alert(watch_id=w.id, **it)
                    db.add(a)
                    created.append(a)
            known_docs = sorted(set(known_docs or []) | {f"{d['kind']}:{d['id']}" for d in docs if d.get("id")})
        ids = sorted(seen | {a["id"] for a in annonces if a.get("id")})[-300:]
        w.baseline = {**(snapshot_from_company(company) if company else base), "bodacc_ids": ids, "checked": now.isoformat(),
                      "trouvee": bool(company or annonces), "inpi": "erreur" if inpi_error else "non_configure" if docs is None else "ok"}
        if known_docs is not None:
            w.baseline = {**w.baseline, "inpi_ids": known_docs}
        if company and company.get("nom_complet"):
            w.label = company["nom_complet"]
        w.last_checked_at, w.last_error = now, None
    except Exception as exc:  # une source indisponible ne doit pas bloquer les autres entreprises
        db.rollback()
        log.exception("Surveillance %s", w.siren)
        w = db.get(Watch, w.id)
        w.last_attempt_at, w.last_error = now, f"{type(exc).__name__}: {exc}"[:500]
        created = []
    db.commit()
    if created:
        sent = send_alert_email(w, created)
        for a in created:
            a.emailed = sent
        db.commit()
    return created


async def run_all(db: Session, since: datetime | None = None, budget: float = 480, only=None) -> dict:
    """Vérifie les entreprises dont la dernière tentative est antérieure à `since`, les plus anciennes d'abord, pendant `budget`
    secondes au plus. Rappeler avec la même date tant qu'il en reste : rien n'est vérifié deux fois."""
    since = since or datetime.now(timezone.utc)
    if since.tzinfo is None:
        since = since.replace(tzinfo=timezone.utc)
    due = or_(Watch.last_attempt_at.is_(None), Watch.last_attempt_at < since)
    if only is not None:
        due = and_(due, only)
    started, done, total, errors = time.monotonic(), 0, 0, 0
    while done == 0 or time.monotonic() - started < budget:
        wid = db.scalar(select(Watch.id).where(due).order_by(Watch.last_attempt_at.asc().nulls_first(), Watch.created_at, Watch.id).limit(1))
        if wid is None:
            break
        # réservation : un second passage lancé en même temps prend l'entreprise suivante
        took = db.execute(update(Watch).where(Watch.id == wid, due).values(last_attempt_at=datetime.now(timezone.utc))
                          .execution_options(synchronize_session=False)).rowcount
        db.commit()
        w = db.get(Watch, wid)
        if not took or w is None:
            continue
        db.refresh(w)
        total += len(await check_watch(db, w))
        done += 1
        w = db.get(Watch, wid)
        errors += bool(w and w.last_error)
    left = db.scalar(select(func.count()).select_from(Watch).where(due)) or 0
    return {"entreprises": done, "alertes": total, "erreurs": errors, "restantes": left, "depuis": since.isoformat()}


# ------------------------------------------------------------------ vérification automatique
STALE = timedelta(hours=20)
RETRY = timedelta(hours=3)
_auto: asyncio.Task | None = None


async def auto_pass() -> dict | None:
    """Vérifie les entreprises en retard. Laisse la place aux investigations, prioritaires pour la mémoire."""
    from ..db import SessionLocal
    from . import jobs

    if jobs.RUNNING:
        return None
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        r = await run_all(db, since=now - RETRY, budget=300, only=or_(Watch.last_checked_at.is_(None), Watch.last_checked_at < now - STALE))
        return r if r["entreprises"] else None


async def _auto_loop() -> None:
    await asyncio.sleep(90)  # laisser le service démarrer
    while True:
        try:
            r = await auto_pass()
        except Exception:
            log.exception("Vérification automatique de la surveillance")
            r = None
        await asyncio.sleep(30 if r and r["restantes"] else RETRY.total_seconds())


def start_auto() -> None:
    global _auto
    if _auto is None or _auto.done():
        _auto = asyncio.get_running_loop().create_task(_auto_loop())


def stop_auto() -> None:
    if _auto is not None:
        _auto.cancel()


# ------------------------------------------------------------------ import d'une liste
MAX_IMPORT = 200


async def resolve_lines(db: Session, text: str) -> dict:
    """Une entreprise par ligne : SIREN, SIRET ou dénomination. Un nom ambigu n'est jamais choisi à la place de l'utilisateur."""
    from ..connectors import registry
    from .act_links import name_key
    from .ocr import luhn_ok

    raw = [x.strip(" \t;,\"'\ufeff") for x in text.splitlines()]
    lines = list(dict.fromkeys(x for x in raw if x))
    cut, lines = len(lines) - MAX_IMPORT, lines[:MAX_IMPORT]
    known = set(db.scalars(select(Watch.siren)))
    db.commit()  # pas de transaction ouverte pendant les recherches
    sem = asyncio.Semaphore(3)

    def hit(c: dict) -> dict:
        siege = c.get("siege") or {}
        return {"siren": c.get("siren"), "label": c.get("nom_complet") or c.get("siren"), "commune": siege.get("libelle_commune"),
                "fermee": c.get("etat_administratif") == "C"}

    async def one(line: str) -> dict:
        # un tableur collé donne « 552032534;DANONE » : le numéro l'emporte sur le reste de la ligne
        found = re.search(r"(?<!\d)\d{3}[ .\u00a0]?\d{3}[ .\u00a0]?\d{3}(?:[ .\u00a0]?\d{5})?(?!\d)", line)
        if found:
            siren = re.sub(r"\D", "", found.group())[:9]
            rest = (line[:found.start()] + line[found.end():]).strip(" \t;,|-")
            if not luhn_ok(siren):
                return {"saisie": line, "statut": "invalide", "choix": []}
            return {"saisie": line, "statut": "ok", "siren": siren, "label": rest[:300] or siren, "choix": []}
        if sum(ch.isalpha() for ch in line) < 2:
            return {"saisie": line, "statut": "invalide", "choix": []}
        async with sem:
            try:
                res = await registry.annuaire.search(line[:200], per_page=10)
            except Exception as exc:
                log.warning("Import de surveillance, recherche impossible : %s", exc)
                return {"saisie": line, "statut": "erreur", "choix": []}
        exact = [c for c in res.data if name_key(line) in (name_key(c.get("nom_complet")), name_key(c.get("nom_raison_sociale")))]
        if len(exact) == 1:
            return {"saisie": line, "statut": "ok", **{k: v for k, v in hit(exact[0]).items() if k in ("siren", "label")}, "choix": []}
        choices = [hit(c) for c in (exact or res.data)[:6]]
        return {"saisie": line, "statut": "a_choisir" if choices else "introuvable", "choix": choices}

    items = await asyncio.gather(*(one(x) for x in lines))
    seen: set[str] = set()
    for it in items:
        s = it.get("siren")
        if s and it["statut"] == "ok":
            it["statut"] = "deja_suivie" if s in known else "doublon" if s in seen else "ok"
            seen.add(s)
        it["choix"] = [{**c, "suivie": c["siren"] in known} for c in it["choix"]]
    return {"lignes": items, "ignorees": max(0, cut), "maximum": MAX_IMPORT}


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
