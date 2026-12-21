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

from ..config import get_settings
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
    "sanction_administrative": "Sanction AMF", "transaction_homologuee": "Transaction AMF", "gel_avoirs": "Gel des avoirs", "sanction_ue": "Sanction UE (liste consolidée)",
    "sanction_h2a": "Sanction H2A (commissaire aux comptes)", "decision_h2a_sans_sanction": "Décision H2A sans sanction",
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


def _esc(t: str) -> str:
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def select_graph_nodes(ents: list[Entity], rels: list[Relation], limit: int = 90) -> list[Entity]:
    """Nœuds affichés : la cible, puis par ordre de proximité, de risque et de nombre de liens."""
    degree = defaultdict(int)
    for r in rels:
        degree[r.source_id] += 1
        degree[r.target_id] += 1
    ranked = sorted(ents, key=lambda e: (not e.is_root, e.depth, -(e.risk_score or 0), -degree[e.id]))
    return ranked[:limit]


def force_layout(node_ids: list[str], edges: list[tuple[str, str]], root_id: str | None, width: float, height: float,
                 iterations: int = 220) -> dict[str, tuple[float, float]]:
    """Disposition par forces (Fruchterman-Reingold), déterministe : positions initiales en spirale,
    cible fixée au centre. Assez rapide pour une centaine de nœuds sans dépendance supplémentaire."""
    n = len(node_ids)
    if not n:
        return {}
    k = math.sqrt(width * height / n) * 0.75
    pos = {}
    for i, nid in enumerate(node_ids):
        a, r = i * 2.39996, 18 * math.sqrt(i + 1)
        pos[nid] = [width / 2 + r * math.cos(a), height / 2 + r * math.sin(a)]
    if root_id in pos:
        pos[root_id] = [width / 2, height / 2]
    temp = width / 8
    for _ in range(iterations):
        disp = {nid: [0.0, 0.0] for nid in node_ids}
        for i, a in enumerate(node_ids):
            ax, ay = pos[a]
            for b in node_ids[i + 1:]:
                dx, dy = ax - pos[b][0], ay - pos[b][1]
                d2 = dx * dx + dy * dy or 0.01
                f = k * k / d2
                disp[a][0] += dx * f
                disp[a][1] += dy * f
                disp[b][0] -= dx * f
                disp[b][1] -= dy * f
        for a, b in edges:
            dx, dy = pos[a][0] - pos[b][0], pos[a][1] - pos[b][1]
            d = math.sqrt(dx * dx + dy * dy) or 0.01
            f = d / k
            disp[a][0] -= dx * f
            disp[a][1] -= dy * f
            disp[b][0] += dx * f
            disp[b][1] += dy * f
        for nid in node_ids:
            if nid == root_id:
                continue
            # gravité vers le centre : évite que les nœuds isolés s'entassent sur les bords
            gx, gy = pos[nid][0] - width / 2, pos[nid][1] - height / 2
            disp[nid][0] -= gx * 0.9 * k / (width / 2)
            disp[nid][1] -= gy * 0.9 * k / (height / 2) * 1.6
            dx, dy = disp[nid]
            d = math.sqrt(dx * dx + dy * dy) or 0.01
            step = min(d, temp)
            x = pos[nid][0] + dx / d * step
            y = pos[nid][1] + dy / d * step
            pos[nid] = [min(width - 60, max(60, x)), min(height - 25, max(20, y))]
        temp = max(temp * 0.97, 1.0)
    return {nid: (p[0], p[1]) for nid, p in pos.items()}


EDGE_STYLE = {"dirigeant": ("#64748b", ""), "dirigeant_pm": ("#7c3aed", ""), "ancien_dirigeant": ("#9ca3af", "4,3"),
              "adresse_partagee": ("#b45309", "2,3"), "commissaire_aux_comptes": ("#cbd5e1", "1,3")}


def graph_svg(ents: list[Entity], rels: list[Relation], width=1000, height=540, limit: int = 90) -> str:
    """Cartographie vectorielle du réseau (page paysage du rapport)."""
    root = next((e for e in ents if e.is_root), None)
    if not root:
        return ""
    show = select_graph_nodes(ents, rels, limit)
    ids = {e.id for e in show}
    edges = [r for r in rels if r.source_id in ids and r.target_id in ids and r.source_id != r.target_id]
    pos = force_layout([e.id for e in show], [(r.source_id, r.target_id) for r in edges], root.id, width, height)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">']
    for r in edges:
        (x1, y1), (x2, y2) = pos[r.source_id], pos[r.target_id]
        color, dash = EDGE_STYLE.get(r.kind, ("#64748b", ""))
        parts.append(f'<line x1="{x1:.0f}" y1="{y1:.0f}" x2="{x2:.0f}" y2="{y2:.0f}" stroke="{color}" stroke-width="0.8"'
                     + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")
    for e in show:
        x, y = pos[e.id]
        ceased = ((e.data or {}).get("identite") or {}).get("etat_administratif") == "C" or (e.data or {}).get("etat_administratif") == "C"
        fill = "#0f172a" if e.is_root else ("#2563eb" if e.kind == "person" else ("#94a3b8" if ceased else "#0d9488"))
        if (e.risk_score or 0) >= 30:
            fill = "#dc2626"
        r = 12 if e.is_root else (6 if e.depth >= 2 else 8)
        shape = (f'<rect x="{x - r:.0f}" y="{y - r:.0f}" width="{2 * r}" height="{2 * r}" rx="2" fill="{fill}"/>'
                 if e.kind == "company" else f'<circle cx="{x:.0f}" cy="{y:.0f}" r="{r}" fill="{fill}"/>')
        label = _esc((e.label or "")[:30])
        weight = ' font-weight="bold"' if e.is_root else ""
        parts.append(shape + f'<text x="{x:.0f}" y="{y + r + 8:.0f}" font-size="7" text-anchor="middle" fill="#111827"{weight}>{label}</text>')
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
        "docs_press": sorted((d for d in docs if d.kind == "presse" and d.homonym_risk in ("faible", "moyen")),
                             key=lambda d: (d.homonym_risk != "faible", -((d.data or {}).get("score") or 0)))[:40],
        "docs_press_unverified": sum(1 for d in docs if d.kind == "presse" and d.homonym_risk not in ("faible", "moyen")),
        "docs_judiciaires": [d for d in docs if d.kind == "decision"],
        "docs_registre": [d for d in docs if d.kind in ("acte", "comptes")],
        "lecture_actes": (root.data or {}).get("lecture_actes") if root else None,
        "web_url": (get_settings().public_web_url or "").rstrip("/"),
        "qualif": QUALIF,
        "hypotheses": ai.deterministic_hypotheses(ctx),
        "pistes": __import__("app.services.leads", fromlist=["build_leads"]).build_leads(db, inv),
        "sources": sources,
        "ref": ref,
        "graph_svg": graph_svg(ents, rels),
        "graph_shown": min(len(ents), 90),
        "graph_total": len(ents),
        "benchmark": (root.data or {}).get("benchmark") if root else None,
        "h2a": (root.data or {}).get("h2a") if root else None,
        "commande": contracts_context(root, by_id),
        "bilan_sanctions": (root.data or {}).get("sanctions") if root else None,
        "sanctions": sorted((d for d in docs if d.kind == "sanction"), key=lambda d: (d.homonym_risk != "faible", str(d.date or "")))[:30],
        "generated_at": datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC"),
        "counts": {"companies": sum(1 for e in ents if e.kind == "company"), "persons": sum(1 for e in ents if e.kind == "person"),
                   "relations": len(rels), "sources": len(sources)},
    }


def contracts_context(root, by_id: dict) -> dict | None:
    """Marchés publics de la cible et des sociétés liées (DECP), avec leurs principaux acheteurs."""
    summary = (root.data or {}).get("commande_publique") if root else None
    if not summary:
        return None
    rows = []
    for s in summary.get("societes") or []:
        e = by_id.get(s["entity_id"])
        decp = ((e.data or {}).get("decp") if e else None) or {}
        rows.append({**s, "acheteurs": (decp.get("principaux_acheteurs") or [])[:4], "marches": (decp.get("marches") or [])[:8]})
    return {**summary, "societes": rows}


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
