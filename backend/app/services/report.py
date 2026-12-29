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
from .act_links import fr
from . import ai, balance_reading, executive, financial, legal, network
from . import sources as source_policy
from .accounts_audit import _by_year, bfr_series, flows_series
from .normalize import TRANCHES_EFFECTIFS
from .proof import Proofs

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))

SEV_LABEL = {"critical": "Critique", "high": "Élevé", "medium": "Modéré", "low": "Faible", "info": "Info"}
ETAT_SOURCE = {"indisponible": "indisponible", "partiel": "réponses partielles", "copie": "copie"}
SEV_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
QUALIF = {
    "condamnation_definitive": "Condamnation définitive", "decision_definitive": "Décision définitive",
    "procedure_en_cours": "Procédure en cours", "decision_publiee": "Décision publiée",
    "mention_mediatique": "Mention médiatique", "information": "Information", "procedure_collective": "Procédure collective",
    "sanction_administrative": "Sanction AMF", "transaction_homologuee": "Transaction AMF", "gel_avoirs": "Gel des avoirs", "sanction_ue": "Sanction UE (liste consolidée)",
    "fuite_offshore": "Nom présent dans Offshore Leaks",
    "sanction_h2a": "Sanction H2A (commissaire aux comptes)", "decision_h2a_sans_sanction": "Décision H2A sans sanction",
}
REL_LABEL = {"dirigeant": "Dirigeant", "dirigeant_pm": "Dirigeant personne morale", "ancien_dirigeant": "Ancien dirigeant",
             "participation": "Filiale ou participation (comptes déposés)",
             "adresse_partagee": "Adresse partagée", "commissaire_aux_comptes": "Commissaire aux comptes", "actionnaire": "Associé ou actionnaire", "ancien_actionnaire": "Ancien associé",
             "mandat_declare": "Mandat déclaré dans les comptes", "cite_acte": "Société citée dans un acte", "beneficiaire_effectif": "Bénéficiaire effectif"}


def _eur(v):
    if v is None:
        return "n.c."
    return f"{v:,.0f} €".replace(",", " ")


def _pct(v):
    return "n.c." if v is None else f"{v:.1f} %"


# Postes des comptes saisis (INPI) repris dans le rapport, dans l'ordre d'affichage
POSTES_RAPPORT = [
    ("chiffre_affaires", "Chiffre d'affaires"), ("resultat_net", "Résultat net"),
    ("resultat_exceptionnel", "Résultat exceptionnel"), ("charges_exceptionnelles", "Charges exceptionnelles"),
    ("produits_exceptionnels", "Produits exceptionnels"), ("capitaux_propres", "Capitaux propres"),
    ("subventions_exploitation", "Subventions d'exploitation"), ("subventions_investissement", "Subventions d'investissement"),
    ("distribution_estimee", "Distribution estimée (dividendes…)"), ("produits_participations", "Produits de participations"),
    ("dettes_financieres_diverses", "Dettes financières diverses (comptes courants)"), ("bfr", "BFR d'exploitation"),
    ("dettes_fiscales_sociales", "Dettes fiscales et sociales"), ("total_bilan", "Total du bilan"),
]


def accounts_table(saisis: list[dict], max_years: int = 6) -> dict | None:
    """Postes des comptes déposés (liasse saisie par l'INPI), exercice par exercice, avec les estimations
    de distributions et de BFR. Une ligne n'est affichée que si au moins un exercice la renseigne."""
    if not saisis:
        return None
    years = _by_year(saisis)[-max_years:]
    flows = {r["exercice"]: r for r in flows_series(saisis)}
    bfr = {r["exercice"]: r for r in bfr_series(saisis)}
    cols = []
    for b in years:
        ex = b.get("date_cloture")
        p = dict(b.get("postes") or {})
        p.setdefault("chiffre_affaires", p.get("total_produits_exploitation"))
        f, w = flows.get(ex) or {}, bfr.get(ex) or {}
        p["distribution_estimee"] = f.get("distribution_estimee")
        p["bfr"] = w.get("bfr")
        cols.append({"exercice": ex, "type_bilan": b.get("type_bilan"), "duree_mois": b.get("duree_mois"),
                     "confidentialite": b.get("confidentialite"), "indicative": f.get("distribution_indicative"), "postes": p})
    rows = [{"cle": k, "libelle": lib, "valeurs": [c["postes"].get(k) for c in cols]}
            for k, lib in POSTES_RAPPORT if any(c["postes"].get(k) is not None for c in cols)]
    return {"colonnes": cols, "lignes": rows,
            "confidentialites": [c for c in cols if c["confidentialite"]],
            "indicatives": any(c["indicative"] for c in cols)}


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
              "participation": ("#0e7490", ""), "adresse_partagee": ("#b45309", "2,3"), "commissaire_aux_comptes": ("#cbd5e1", "1,3"),
              "domiciliation": ("#d97706", "1,2"), "actionnaire": ("#00b894", ""), "ancien_actionnaire": ("#00b894", "4,3"),
              "mandat_declare": ("#64748b", "2,2"), "cite_acte": ("#94a3b8", "1,3")}


class _AddressNode:
    """Nœud « adresse de siège commune » ajouté à la cartographie du rapport."""
    kind = "address"
    is_root = False
    depth = 1
    risk_score = 0
    data = None

    def __init__(self, gid: str, label: str):
        self.id, self.label = gid, label


class _Link:
    def __init__(self, source_id: str, target_id: str, kind: str):
        self.source_id, self.target_id, self.kind = source_id, target_id, kind


def graph_svg(ents: list[Entity], rels: list[Relation], width=1000, height=500, limit: int = 90,
              domiciliations: list[dict] | None = None) -> str:
    """Cartographie vectorielle du réseau (page paysage du rapport)."""
    root = next((e for e in ents if e.is_root), None)
    if not root:
        return ""
    show = select_graph_nodes(ents, rels, limit)
    ids = {e.id for e in show}
    rels = list(rels)
    # Adresses de siège communes : un losange relié aux sociétés affichées qui y sont domiciliées
    for g in (domiciliations or []):
        members = [s_["id"] for s_ in g["societes"] if s_["id"] in ids]
        if len(members) >= 2:
            show.append(_AddressNode(g["id"], g["adresse"]))
            ids.add(g["id"])
            rels += [_Link(m, g["id"], "domiciliation") for m in members]
    holdings = {r.source_id for r in rels if r.kind in ("dirigeant_pm", "participation")}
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
        if e.kind == "address":
            label = _esc((e.label or "")[:38])
            parts.append(f'<polygon points="{x:.0f},{y - 7:.0f} {x + 7:.0f},{y:.0f} {x:.0f},{y + 7:.0f} {x - 7:.0f},{y:.0f}" fill="#d97706"/>'
                         f'<text x="{x:.0f}" y="{y + 15:.0f}" font-size="6.5" text-anchor="middle" fill="#92400e">{label}</text>')
            continue
        ceased = ((e.data or {}).get("identite") or {}).get("etat_administratif") == "C" or (e.data or {}).get("etat_administratif") == "C"
        fill = "#0f172a" if e.is_root else ("#2563eb" if e.kind == "person" else ("#94a3b8" if ceased else
                                                                                  "#7c3aed" if e.id in holdings else "#0d9488"))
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
    env.globals["fr"] = fr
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
    proofs = Proofs(db, inv.id)
    chains = network.control_chains(ents, rels)
    doms = network.shared_domiciliations(ents, rels)
    rdata = (root.data or {}) if root else {}
    mandats_publics = sorted((d for d in docs if d.kind == "mandat_public"), key=lambda d: (d.data or {}).get("entite") or "")
    lobbying = sorted((d for d in docs if d.kind == "lobbying"), key=lambda d: (d.homonym_risk != "faible", d.title or ""))
    tranche = TRANCHES_EFFECTIFS.get(ident.get("tranche_effectif_salarie") or "")
    return {
        "inv": inv,
        "root": root,
        "ident": ident,
        "siege": (root.data or {}).get("siege", {}) if root else {},
        "tranche": tranche[2] if tranche else None,
        "flags": flags,
        "legal": {f.id: legal.flag_legal(f, by_id.get(f.entity_id)) for f in flags},
        "grille": legal.control_grid(inv, ents, flags, set(db.scalars(select(Financial.entity_id).where(Financial.investigation_id == inv.id)))),
        "statut_grille": {"signal": "Signal", "rien_releve": "Rien relevé", "donnees_manquantes": "Données manquantes", "manuel": "Contrôle manuel"},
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
        "recoupements_actes": (root.data or {}).get("recoupements_actes") if root else None,
        "lecture_actes": (root.data or {}).get("lecture_actes") if root else None,
        "web_url": (get_settings().public_web_url or "").rstrip("/"),
        "qualif": QUALIF,
        "hypotheses": ai.deterministic_hypotheses(ctx),
        "pistes": __import__("app.services.leads", fromlist=["build_leads"]).build_leads(db, inv),
        "sources": sources,
        "ref": ref,
        "graph_svg": graph_svg(ents, rels, domiciliations=doms),
        "chains": chains,
        "domiciliations": doms,
        "mandats_publics": mandats_publics,
        "lobbying": lobbying,
        "comptes": accounts_table((rdata.get("comptes_inpi") or {}).get("bilans_saisis") or []),
        "lecture_bilan": balance_reading.reading((rdata.get("comptes_inpi") or {}).get("bilans_saisis"), (rdata.get("comptes_inpi") or {}).get("source_id")),
        "offshore": rdata.get("offshore"),
        "audit_documents": rdata.get("audit_documents") or [],
        "participations": [p for p in rdata.get("participations") or [] if p.get("statut") == "lu"],
        "boamp": rdata.get("boamp"),
        "graph_shown": min(len(ents), 90),
        "graph_total": len(ents),
        "benchmark": (root.data or {}).get("benchmark") if root else None,
        "h2a": (root.data or {}).get("h2a") if root else None,
        "commande": contracts_context(root, by_id),
        "bilan_sanctions": (root.data or {}).get("sanctions") if root else None,
        "sanctions": sorted((d for d in docs if d.kind == "sanction"), key=lambda d: (d.homonym_risk != "faible", str(d.date or "")))[:30],
        "score": inv.risk_detail,
        "synthese": executive.build(flags, by_id, inv.risk_detail),
        "preuves": {f.id: proofs.of(f, 6) for f in flags},
        "problemes_sources": [x for x in source_policy.report(inv.sources_state) if x["statut"] in ETAT_SOURCE],
        "etat_source": ETAT_SOURCE,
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
    import tempfile

    from .pdf_parts import render

    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        render(render_html(db, inv), f.name, str(TEMPLATES))
        return Path(f.name).read_bytes()


PDF_MB = 160           # mémoire d'un gros rapport (250 entités), mesurée à 141 Mo
PDF_WAIT = 45          # attente d'une place, en secondes : le navigateur abandonne à 110 s


def render_pdf_isolated(inv_id: str, timeout: int = 240) -> bytes:
    """Rapport PDF préparé par deux processus successifs, pour ne jamais mettre l'API en danger : le premier lit la base et
    écrit le HTML, le second le met en page par parties (services/pdf_parts.py). Lève Busy si la mémoire manque."""
    import os
    import subprocess
    import sys
    import tempfile

    from .memory import ask_turn, wait_for_room

    def run(module: str, *args: str) -> None:
        proc = subprocess.run([sys.executable, "-m", module, *args], capture_output=True, timeout=timeout,
                              cwd=str(Path(__file__).resolve().parents[2]), env={**os.environ, "MALLOC_ARENA_MAX": "2"})
        if proc.returncode != 0:
            raise RuntimeError(f"Génération du PDF impossible (code {proc.returncode}) : "
                               f"{proc.stderr.decode(errors='replace')[-300:]}")

    with tempfile.TemporaryDirectory() as tmp:
        html, pdf = os.path.join(tmp, "rapport.html"), os.path.join(tmp, "rapport.pdf")
        with ask_turn(PDF_WAIT):
            wait_for_room(PDF_MB, PDF_WAIT)
            run("app.services.report", inv_id, html)
            run("app.services.pdf_parts", html, pdf, str(TEMPLATES))
        with open(pdf, "rb") as f:
            return f.read()


if __name__ == "__main__":
    import sys

    from ..db import SessionLocal

    with SessionLocal() as _db:
        Path(sys.argv[2]).write_text(render_html(_db, _db.get(Investigation, sys.argv[1])), encoding="utf-8")
