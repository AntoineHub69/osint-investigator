"""Index local des sociétés et personnes citées dans les actes déjà lus, commun à toutes les investigations.

Il répond à la question inverse d'une investigation : quels actes citent telle société ? Il ne connaît que les
documents que la plateforme a lus, pas tout le registre. Il survit à la relance ou à la suppression d'une
investigation : un acte déposé est public et son contenu ne change pas."""
from __future__ import annotations

import re

from sqlalchemy import and_, delete, func, or_, select

from ..models import ActCitation, Document
from .act_links import name_key
from .normalize import split_prenoms
from .qualify import normalize


def person_name_key(nom: str | None, prenoms: str | None) -> str:
    """Nom + premier prénom : l'état civil complet n'est pas répété dans tous les actes."""
    return re.sub(r"[^a-z]+", " ", normalize(f"{split_prenoms(prenoms)} {nom or ''}")).strip()


def citations(facts: dict, owner_siren: str | None) -> list[dict]:
    out: dict[tuple, dict] = {}

    def add(p: dict | None, role: str, statut: str, page: int | None):
        if not p or not p.get("label"):
            return
        soc = p["type"] == "societe"
        siren = p.get("siren") if soc else None
        key = name_key(p["label"]) if soc else person_name_key(p.get("nom"), p.get("prenoms"))
        if not key or (siren and siren == owner_siren):
            return
        row = {"type": p["type"], "label": p["label"][:300], "name_key": key[:200], "siren": siren, "naissance": p.get("naissance"),
               "role": role[:200], "statut": statut, "page": page}
        prev = out.get((key, role))
        if prev is None or (prev["statut"] != "lu" and statut == "lu"):
            out[(key, role)] = {**row, "siren": siren or (prev or {}).get("siren")}

    for t in facts.get("repartitions") or []:
        for a in t["associes"]:
            pct = f" ({a['pourcentage']:g} %)" if a.get("pourcentage") else ""
            add(a, f"associé, {a['nombre']} {a['nature']}(s){pct}", a["statut"], a.get("page"))
    for p in facts.get("associes_presents") or []:
        add(p, "associé présent à l'assemblée", p["statut"], p.get("page"))
        add(p.get("represente_par"), f"représentant de {p['label']}", p["statut"], p.get("page"))
    for c in facts.get("cessions") or []:
        add(c["cedant"], f"cède {c['nombre']} {c['nature']}(s) à {c['cessionnaire']['label']}", c["statut"], c["page"])
        add(c["cessionnaire"], f"acquiert {c['nombre']} {c['nature']}(s) de {c['cedant']['label']}", c["statut"], c["page"])
    for m in facts.get("mandats") or []:
        add(m["qui"], ", ".join(x for x in (m["action"], m.get("fonction")) if x), m["statut"], m.get("page"))
    for m in facts.get("autres_mandats") or []:
        add(m["qui"], f"{m['fonction']} de {m['societe']}", m["statut"], m.get("page"))
        add({"type": "societe", "label": m["societe"]}, f"société où {m['qui']['label']} est {m['fonction']}", m["statut"], m.get("page"))
    for f in facts.get("filiales") or []:
        add({"type": "societe", "label": " ".join(x for x in (f.get("forme"), f["nom"]) if x)}, f"filiale ou participation ({f['pourcentage']:g} %)",
            f["statut"], f.get("page"))
    for c in facts.get("societes_citees") or []:
        add({"type": "societe", "label": c.get("nom") or f"SIREN {c['siren']}", "siren": c["siren"]}, c.get("role") or "société citée",
            c["statut"], (c.get("pages") or [None])[0])
    return list(out.values())


def index_reading(db, ent, doc: dict, facts: dict | None) -> int:
    """Remplace les citations de ce document. Sans faits relevés (lecture échouée), l'index est laissé tel quel."""
    if not facts or not doc.get("url"):
        return 0
    db.execute(delete(ActCitation).where(ActCitation.doc_url == doc["url"]))
    rows = citations(facts, ent.siren)
    db.add_all([ActCitation(doc_url=doc["url"], doc_kind=doc.get("kind") or "acte", doc_title=(doc.get("title") or "Document")[:500],
                            doc_date=doc.get("date") or doc.get("date_cloture"), owner_siren=ent.siren, owner_label=ent.label[:300], **r)
                for r in rows])
    db.flush()
    return len(rows)


def citation_out(c: ActCitation) -> dict:
    return {"id": c.id, "type": c.type, "label": c.label, "siren": c.siren, "naissance": c.naissance, "role": c.role, "statut": c.statut,
            "page": c.page, "document": c.doc_title, "date_document": c.doc_date, "societe": c.owner_label, "siren_societe": c.owner_siren,
            "pdf": f"/api/actes/citations/{c.id}/pdf" + (f"#page={c.page}" if c.page else "")}


def _rows(db, cond, limit: int) -> list[ActCitation]:
    return list(db.scalars(select(ActCitation).where(cond).order_by(ActCitation.doc_date.desc(), ActCitation.id).limit(limit)))


def search(db, q: str, limit: int = 200) -> dict:
    """Recherche inverse par SIREN (ou SIRET) ou par nom."""
    digits = re.sub(r"\s", "", q)
    stats = {"citations": db.scalar(select(func.count()).select_from(ActCitation)) or 0,
             "documents": db.scalar(select(func.count(func.distinct(ActCitation.doc_url)))) or 0}
    if re.fullmatch(r"\d{9}|\d{14}", digits):
        siren = digits[:9]
        names = set(db.scalars(select(ActCitation.name_key).where(ActCitation.siren == siren)))
        names |= {name_key(x) for x in db.scalars(select(ActCitation.owner_label).where(ActCitation.owner_siren == siren).distinct())}
        names = {n for n in names if len(n) >= 3 and not n.startswith("siren ")}
        exact = _rows(db, ActCitation.siren == siren, limit)
        near = _rows(db, and_(ActCitation.type == "societe", ActCitation.siren.is_(None), ActCitation.name_key.in_(names)), limit) if names else []
        found = [{**citation_out(c), "rapprochement": "siren"} for c in exact] + [{**citation_out(c), "rapprochement": "nom"} for c in near]
    else:
        words = [w for w in re.split(r"[^a-z0-9]+", name_key(q) or normalize(q)) if w]
        found = [{**citation_out(c), "rapprochement": "nom"} for c in
                 _rows(db, and_(*(ActCitation.name_key.contains(w, autoescape=True) for w in words)), limit)] if words else []
    return {"resultats": found[:limit], "tronque": len(found) >= limit, "index": stats}


def cross_check(engine, root) -> list[dict]:
    """Actes lus lors d'autres investigations qui citent une société ou une personne du réseau.

    Un SIREN identique (ou un nom avec le même mois de naissance) vaut identité. Un nom seul est signalé, sans créer de lien."""
    db = engine.db
    read = {d["document_id"] for b in engine.lectures.values() for d in b["documents"]}
    mine = set(db.scalars(select(Document.url).where(Document.id.in_(read))))
    ents = sorted((e for e in engine.entities.values() if e.kind in ("company", "person")), key=lambda e: e.depth)
    by_siren = {e.siren: e for e in ents if e.kind == "company" and e.siren}
    by_name: dict[tuple, list] = {}
    for e in ents:
        d = e.data or {}
        k = name_key(e.label) if e.kind == "company" else person_name_key(d.get("nom"), d.get("prenoms")) if d.get("nom") else ""
        # Au-delà du premier cercle, un nom sans SIREN ne donnerait que des homonymes
        if len(k) >= 4 and e.depth <= 1:
            by_name.setdefault(("societe" if e.kind == "company" else "personne", k), []).append(e)
    rows = _rows(db, or_(ActCitation.siren.in_(list(by_siren)), ActCitation.name_key.in_({k for _, k in by_name})), 500)
    out = []
    for c in rows:
        if c.doc_url in mine:
            continue
        ent, sure = by_siren.get(c.siren) if c.siren else None, True
        if ent is None:
            same = by_name.get((c.type, c.name_key)) or []
            if c.siren or not same:
                continue
            births = [((e.data or {}).get("date_de_naissance") or "")[:7] for e in same]
            if c.naissance and c.naissance in births:
                ent = same[births.index(c.naissance)]
            elif c.naissance and all(births):
                continue  # mois de naissance différents : homonyme
            else:
                ent, sure = same[0], False
        if ent.siren and ent.siren == c.owner_siren:
            continue
        out.append({**citation_out(c), "entity_id": ent.id, "entite": ent.label, "certain": sure and c.statut == "lu"})
    out.sort(key=lambda x: not x["certain"])
    return out[:100]
