"""Génération du rapport d'investigation (HTML -> PDF via WeasyPrint).

Chaque affirmation du rapport renvoie à une référence [n] listée en annexe avec
l'URL interrogée, la date de collecte et l'empreinte SHA-256 de la réponse."""
import math
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, Entity, Event, Financial, Investigation, RedFlag, Relation, SourceRecord
from . import ai, financial
from .normalize import TRANCHES_EFFECTIFS

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))

SEV_LABEL = {"critical": "Critique", "high": "Élevé", "medium": "Modéré", "low": "Faible", "info": "Info"}
SEV_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
QUALIF = {
    "condamnation_definitive": "Condamnation définitive", "decision_definitive": "Décision définitive",
    "procedure_en_cours": "Procédure en cours", "decision_publiee": "Décision publiée",
    "mention_mediatique": "Mention médiatique", "information": "Information", "procedure_collective": "Procédure collective",
}
REL_LABEL = {"dirigeant": "Dirigeant", "dirigeant_pm": "Dirigeant personne morale", "ancien_dirigeant": "Ancien dirigeant",
             "adresse_partagee": "Adresse partagée", "commissaire_aux_comptes": "Commissaire aux comptes", "actionnaire": "Actionnaire", "beneficiaire_effectif": "Bénéficiaire effectif"}


def _eur(v):
    if v is None:
        return "n.c."
    return f"{v:,.0f} €".replace(",", " ")


def _pct(v):
    return "n.c." if v is None else f"{v:.1f} %"


env.filters["eur"] = _eur
env.filters["pct"] = _pct


def graph_svg(ents: list[Entity], rels: list[Relation], width=700, height=520) -> str:
    """Disposition radiale simple : racine au centre, niveaux en anneaux."""
    root = next((e for e in ents if e.is_root), None)
    if not root:
        return ""
    show = [e for e in ents if e.depth <= 1][:60]
    ids = {e.id for e in show}
    by_depth = defaultdict(list)
    for e in show:
        by_depth[0 if e.is_root else (1 if e.kind == "person" and e.depth == 0 else 2)].append(e)
    pos = {root.id: (width / 2, height / 2)}
    radii = {1: 140, 2: 235}
    for ring in (1, 2):
        items = [e for e in by_depth[ring] if e.id != root.id]
        for i, e in enumerate(items):
            a = 2 * math.pi * i / max(len(items), 1) + (0.3 if ring == 2 else 0)
            pos[e.id] = (width / 2 + radii[ring] * math.cos(a), height / 2 + radii[ring] * 0.85 * math.sin(a))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">']
    for r in rels:
        if r.source_id in pos and r.target_id in pos and r.source_id in ids and r.target_id in ids:
            (x1, y1), (x2, y2) = pos[r.source_id], pos[r.target_id]
            color = {"adresse_partagee": "#b45309", "ancien_dirigeant": "#9ca3af", "dirigeant_pm": "#7c3aed"}.get(r.kind, "#64748b")
            dash = ' stroke-dasharray="4,3"' if r.kind in ("ancien_dirigeant", "adresse_partagee") else ""
            parts.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}" stroke="{color}" stroke-width="1"{dash}/>')
    for e in show:
        if e.id not in pos:
            continue
        x, y = pos[e.id]
        fill = "#0f172a" if e.is_root else ("#2563eb" if e.kind == "person" else "#0d9488")
        if e.risk_score and e.risk_score >= 30:
            fill = "#dc2626"
        r = 11 if e.is_root else 7
        shape = (f'<rect x="{x - r:.0f}" y="{y - r:.0f}" width="{2 * r}" height="{2 * r}" rx="2" fill="{fill}"/>'
                 if e.kind == "company" else f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="{fill}"/>')
        label = (e.label or "")[:26].replace("&", "&amp;").replace("<", "&lt;")
        parts.append(shape + f'<text x="{x:.0f}" y="{y + r + 10:.0f}" font-size="8" text-anchor="middle" fill="#111827">{label}</text>')
    parts.append("</svg>")
    return "".join(parts)


def build_report_context(db: Session, inv: Investigation) -> dict:
    ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
    by_id = {e.id: e for e in ents}
    root = next((e for e in ents if e.is_root), None)
    rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
    flags = sorted(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv.id)),
                   key=lambda f: (-SEV_ORDER[f.severity], -f.confidence))
    events = sorted(db.scalars(select(Event).where(Event.investigation_id == inv.id)),
                    key=lambda e: (e.date is None, e.date), reverse=True)
    docs = list(db.scalars(select(Document).where(Document.investigation_id == inv.id)))
    sources = list(db.scalars(select(SourceRecord).where(SourceRecord.investigation_id == inv.id).order_by(SourceRecord.fetched_at)))
    ref = {s.id: i + 1 for i, s in enumerate(sources)}

    def refs(ids):
        nums = sorted({ref[i] for i in (ids or []) if i in ref})
        return "[" + ", ".join(map(str, nums)) + "]" if nums else ""

    env.globals["refs"] = refs
    ident = (root.data or {}).get("identite", {}) if root else {}
    fin_rows = [f for f in db.scalars(select(Financial).where(Financial.entity_id == root.id))] if root else []
    fin = financial.analyze(fin_rows, ident) if fin_rows else None

    persons = []
    for p in (e for e in ents if e.kind == "person"):
        prels = [r for r in rels if r.source_id == p.id]
        persons.append({
            "entity": p,
            "mandats": [{"societe": by_id[r.target_id].label, "siren": by_id[r.target_id].siren, "role": r.role,
                         "kind": REL_LABEL.get(r.kind, r.kind), "refs": refs(r.source_ids)} for r in prels if r.target_id in by_id],
        })
    persons.sort(key=lambda x: (x["entity"].depth, -len(x["mandats"])))

    ctx = ai.build_context(db, inv)
    tranche = TRANCHES_EFFECTIFS.get(ident.get("tranche_effectif_salarie") or "")
    return {
        "inv": inv,
        "root": root,
        "ident": ident,
        "siege": (root.data or {}).get("siege", {}) if root else {},
        "tranche": tranche[2] if tranche else None,
        "flags": flags,
        "sev_label": SEV_LABEL,
        "fin": fin,
        "persons": persons[:40],
        "companies": sorted((e for e in ents if e.kind == "company" and not e.is_root), key=lambda e: (e.depth, -e.risk_score))[:80],
        "rels": rels,
        "rel_label": REL_LABEL,
        "by_id": by_id,
        "events": [e for e in events if e.date][:150],
        "bodacc": (root.data or {}).get("bodacc", {}) if root else {},
        "gouvernance": (root.data or {}).get("gouvernance", []) if root else [],
        "docs_press": [d for d in docs if d.kind == "presse"][:40],
        "docs_judiciaires": [d for d in docs if d.kind in ("decision", "sanction")],
        "docs_registre": [d for d in docs if d.kind in ("acte", "comptes")],
        "qualif": QUALIF,
        "hypotheses": ai.deterministic_hypotheses(ctx),
        "pistes": __import__("app.services.leads", fromlist=["build_leads"]).build_leads(db, inv),
        "sources": sources,
        "ref": ref,
        "graph_svg": graph_svg(ents, rels),
        "generated_at": datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC"),
        "counts": {"companies": sum(1 for e in ents if e.kind == "company"), "persons": sum(1 for e in ents if e.kind == "person"),
                   "relations": len(rels), "sources": len(sources)},
    }


def render_html(db: Session, inv: Investigation) -> str:
    return env.get_template("report.html").render(**build_report_context(db, inv))


def render_pdf(db: Session, inv: Investigation) -> bytes:
    from weasyprint import HTML

    return HTML(string=render_html(db, inv), base_url=str(TEMPLATES)).write_pdf()


def render_pdf_isolated(inv_id: str, timeout: int = 240) -> bytes:
    """Rendu PDF (WeasyPrint, jusqu'à ~150 Mo de mémoire pour un gros dossier) dans un processus
    séparé : la mémoire est rendue au système dès la fin du rendu et l'API n'est jamais mise en danger."""
    import os
    import subprocess
    import sys
    import tempfile

    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "app.services.report", inv_id, path], capture_output=True, timeout=timeout,
            cwd=str(Path(__file__).resolve().parents[2]), env={**os.environ, "MALLOC_ARENA_MAX": "2"},
        )
        if proc.returncode != 0:
            raise RuntimeError(f"Génération du PDF impossible (code {proc.returncode}) : "
                               f"{proc.stderr.decode(errors='replace')[-300:]}")
        with open(path, "rb") as f:
            return f.read()
    finally:
        os.unlink(path)


if __name__ == "__main__":
    import sys

    from ..db import SessionLocal

    with SessionLocal() as _db:
        _inv = _db.get(Investigation, sys.argv[1])
        with open(sys.argv[2], "wb") as _f:
            _f.write(render_pdf(_db, _inv))
