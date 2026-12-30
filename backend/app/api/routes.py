from collections import Counter
from datetime import datetime

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..connectors import registry
from ..db import get_db
from ..models import ActCitation, Document, Entity, Event, Financial, Investigation, InvestigationCheckpoint, RedFlag, Relation, SourceRecord
from ..services import act_reading, ai, financial, jobs, sources as source_policy
from ..services.http import HttpError
from ..services.legal import control_grid, flag_legal
from ..services.cross_rules import neighbours, refresh
from ..services.global_index import remove
from ..services import executive
from ..services.balance_reading import reading
from ..services.redflags import RULES_DOC, detect_red_flags

router = APIRouter(prefix="/api")
BIRTH_HELP = ("Date de naissance non reconnue. Écrivez par exemple « juillet 1959 », « 07/1959 » ou « 1959 », "
              "ou laissez le champ vide.")
SEV_ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}


# ------------------------------------------------------------------ schémas
MIN_ENTITIES = 50


class InvestigationCreate(BaseModel):
    query: str = Field(min_length=2, max_length=300, description="SIREN, SIRET ou dénomination")
    depth: int = Field(default=2, ge=0, le=3)
    options: dict = Field(default_factory=dict, description="press, judicial… et max_entities, le plafond de sociétés et de personnes")

    @field_validator("options")
    @classmethod
    def check_cap(cls, v: dict) -> dict:
        cap, limit = v.get("max_entities"), get_settings().max_entities_limit
        if cap is not None and (type(cap) is not int or not MIN_ENTITIES <= cap <= limit):
            raise ValueError(f"Plafond d'entités entre {MIN_ENTITIES} et {limit}")
        return v


class AskBody(BaseModel):
    question: str = Field(min_length=3, max_length=2000)


class AnalyzeBody(BaseModel):
    text: str = Field(min_length=20, max_length=60000)


# ------------------------------------------------------------------ sérialisation
def inv_out(inv: Investigation, counts: dict | None = None) -> dict:
    return {
        "id": inv.id, "title": inv.title, "query": inv.query, "root_siren": inv.root_siren, "status": inv.status,
        "depth": inv.depth, "options": inv.options, "progress": inv.progress, "error": inv.error,
        "summary": inv.summary, "summary_engine": inv.summary_engine,
        "created_at": inv.created_at, "updated_at": inv.updated_at, "finished_at": inv.finished_at,
        "risk_score": inv.risk_score, "risk_niveau": (inv.risk_detail or {}).get("niveau"),
        "risk_incomplet": (inv.risk_detail or {}).get("incomplet"),
        **({"counts": counts} if counts is not None else {}),
    }


def entity_out(e: Entity, full: bool = False) -> dict:
    data = e.data or {}
    out = {
        "id": e.id, "kind": e.kind, "label": e.label, "siren": e.siren, "depth": e.depth, "is_root": e.is_root,
        "risk_score": e.risk_score, "expanded": e.expanded,
        "etat_administratif": (data.get("identite") or {}).get("etat_administratif") or data.get("etat_administratif"),
        "source_ids": e.source_ids,
    }
    if full:
        out["data"] = data
    return out


def rel_out(r: Relation) -> dict:
    return {"id": r.id, "source": r.source_id, "target": r.target_id, "kind": r.kind, "role": r.role,
            "data": r.data, "source_ids": r.source_ids}


def flag_out(f: RedFlag, ent: Entity | None = None) -> dict:
    return {**flag_legal(f, ent), "id": f.id, "entity_id": f.entity_id, "code": f.code, "category": f.category, "severity": f.severity,
            "confidence": f.confidence, "title": f.title, "description": f.description, "evidence": f.evidence,
            "source_ids": f.source_ids, "rule": RULES_DOC.get(f.code)}


def event_out(e: Event) -> dict:
    return {"id": e.id, "entity_id": e.entity_id, "date": e.date, "category": e.category, "title": e.title,
            "description": e.description, "url": e.url, "source_id": e.source_id, "data": e.data}


def doc_out(d: Document) -> dict:
    return {"id": d.id, "entity_id": d.entity_id, "kind": d.kind, "title": d.title, "url": d.url, "date": d.date,
            "publisher": d.publisher, "excerpt": d.excerpt, "qualification": d.qualification,
            "homonym_risk": d.homonym_risk, "data": d.data, "source_id": d.source_id}


def source_out(s: SourceRecord, payload: bool = False) -> dict:
    out = {"id": s.id, "connector": s.connector, "source_name": s.source_name, "url": s.url,
           "public_url": s.public_url, "fetched_at": s.fetched_at, "status_code": s.status_code, "sha256": s.sha256}
    if payload:
        out["payload"] = s.payload
    return out


def get_inv(db: Session, inv_id: str) -> Investigation:
    inv = db.get(Investigation, inv_id)
    if not inv:
        raise HTTPException(404, "Investigation introuvable")
    return inv


def reading_state(db: Session, inv: Investigation) -> dict | None:
    """Avancement de la lecture des actes, si l'investigation est déjà consultable pendant qu'elle se poursuit."""
    return jobs.reading_progress(db, [inv.id]).get(inv.id) if inv.status in ("running", "pending") else None


def ensure_idle(inv: Investigation) -> None:
    """L'investigation en cours réécrit ses résultats au fil de l'eau : une modification simultanée serait perdue."""
    if inv.status in ("running", "pending"):
        raise HTTPException(409, "Possible une fois la lecture des actes terminée, ou l'investigation arrêtée")


# ------------------------------------------------------------------ routes générales
@router.get("/health")
def health(db: Session = Depends(get_db)):
    db.execute(select(1))
    return {"status": "ok", "app": get_settings().app_name, "time": datetime.utcnow().isoformat() + "Z",
            "ai": ai.llm_configured()}


@router.get("/connectors")
def connectors(db: Session = Depends(get_db)):
    from ..services.referentials import all_status

    return {"connectors": [c.describe() for c in registry.ALL], "planned": registry.PLANNED, "referentiels": all_status(db),
            "ai": {"configured": ai.llm_configured(), "model": ai.llm_model() if ai.llm_configured() else None,
                   "fallback": "Synthèse déterministe par règles"}}


@router.get("/referentiels")
def referentials(db: Session = Depends(get_db)):
    from ..services.referentials import all_status

    return all_status(db)


@router.post("/referentiels/refresh", status_code=202)
async def refresh_referentials(force: bool = False):
    """Recharge les élus et les représentants d'intérêts en tâche de fond (sans effet s'ils ont moins de 30 jours,
    sauf force=true). Appelé chaque jour par la surveillance planifiée."""
    from ..services.referentials import start_background

    start_background(force)
    return {"lance": True, "force": force}


@router.get("/search")
async def quick_search(q: str = Query(min_length=2, max_length=200), page: int = 1):
    try:
        res = await registry.annuaire.search(q, page=page, per_page=10)
    except HttpError as exc:
        raise HTTPException(502, f"Annuaire des entreprises indisponible : {exc}")
    return {
        "results": [
            {"siren": r.get("siren"), "nom_complet": r.get("nom_complet"), "etat_administratif": r.get("etat_administratif"),
             "activite_principale": r.get("activite_principale"), "date_creation": r.get("date_creation"),
             "nature_juridique": r.get("nature_juridique"),
             "adresse": (r.get("siege") or {}).get("adresse"),
             "dirigeants": [
                 (d.get("denomination") or f"{d.get('prenoms', '')} {d.get('nom', '')}".strip())
                 for d in (r.get("dirigeants") or [])[:3]
             ]}
            for r in res.data
        ],
        "source": {"name": res.source_name, "url": res.url},
    }


@router.get("/persons/search")
async def person_search(nom: str = Query(min_length=2, max_length=100), prenom: str | None = Query(default=None, max_length=100),
                        date_naissance: str | None = Query(default=None, max_length=40)):
    """Identités correspondant à un nom (et prénom), regroupées par mois de naissance publié au RNE.
    Plusieurs identités = homonymes : l'utilisateur choisit la bonne avant de lancer l'investigation."""
    from ..services.person import identities, parse_birth

    try:
        date_naissance = parse_birth(date_naissance)
    except ValueError:
        raise HTTPException(422, BIRTH_HELP)
    birth = date_naissance if date_naissance and len(date_naissance) == 7 else None
    try:
        res = await registry.annuaire.search_person_all(nom.strip(), (prenom or "").strip() or None, birth, max_pages=3)
    except HttpError as exc:
        raise HTTPException(502, f"Annuaire des entreprises indisponible : {exc}")
    groups = identities(res.data, nom.strip(), (prenom or "").strip() or None)
    if date_naissance and len(date_naissance) == 4:  # année seule : filtre sur l'année
        groups = [g for g in groups if (g["date_de_naissance"] or "").startswith(date_naissance)]
    return {"identites": groups, "total_societes": len(res.data),
            "source": {"name": "Registre national des entreprises (INPI), via l'API Recherche d'entreprises", "url": res.url}}


@router.get("/stats")
def stats(db: Session = Depends(get_db)):
    invs = list(db.scalars(select(Investigation).order_by(Investigation.created_at.desc())))
    flags = db.execute(select(RedFlag.severity, func.count()).group_by(RedFlag.severity)).all()
    return {
        "investigations": len(invs),
        "par_statut": dict(Counter(i.status for i in invs)),
        "entites": db.scalar(select(func.count()).select_from(Entity)) or 0,
        "red_flags": {k: v for k, v in flags},
        "sources_consultees": db.scalar(select(func.count()).select_from(SourceRecord)) or 0,
        "recentes": [inv_out(i) for i in invs[:8]],
    }


@router.get("/compare")
def compare_investigations(a: str | None = None, b: str | None = None, ids: str | None = None, db: Session = Depends(get_db)):
    """`ids` : 2 à 5 investigations séparées par des virgules, superposées. `a` et `b` : comparaison détaillée de deux réseaux."""
    from ..services.compare import MAX_TARGETS, compare, compare_many

    if ids:
        wanted = [x for x in ids.split(",") if x]
        if len(set(wanted)) != len(wanted) or not 2 <= len(wanted) <= MAX_TARGETS:
            raise HTTPException(400, f"Choisissez de 2 à {MAX_TARGETS} investigations différentes")
        return compare_many(db, [get_inv(db, x) for x in wanted])
    if not (a and b):
        raise HTTPException(422, "Paramètre ids, ou a et b, requis")

    if a == b:
        raise HTTPException(400, "Choisissez deux investigations différentes")
    return compare(db, get_inv(db, a), get_inv(db, b))


# ------------------------------------------------------------------ investigations
@router.get("/investigations")
def list_investigations(db: Session = Depends(get_db)):
    invs = list(db.scalars(select(Investigation).order_by(Investigation.created_at.desc())))
    flag_counts = dict(db.execute(select(RedFlag.investigation_id, func.count()).group_by(RedFlag.investigation_id)).all())
    ent_counts = dict(db.execute(select(Entity.investigation_id, func.count()).group_by(Entity.investigation_id)).all())
    reading = jobs.reading_progress(db, [i.id for i in invs if i.status in ("running", "pending")])
    return [{**inv_out(i, {"red_flags": flag_counts.get(i.id, 0), "entities": ent_counts.get(i.id, 0)}), "lecture": reading.get(i.id)} for i in invs]


@router.post("/investigations", status_code=201)
async def create_investigation(body: InvestigationCreate, db: Session = Depends(get_db)):
    if body.options.get("mode") == "person":
        person = body.options.get("person") or {}
        if len((person.get("nom") or "").strip()) < 2:
            raise HTTPException(422, "Nom de la personne obligatoire")
        from ..services.person import parse_birth

        try:
            birth = parse_birth(person.get("date_naissance"))
        except ValueError:
            raise HTTPException(422, BIRTH_HELP)
        # Seul le mois et l'année permettent d'écarter les homonymes ; une année seule n'est pas retenue
        body.options = {**body.options, "person": {**person, "date_naissance": birth if birth and len(birth) == 7 else None}}
    inv = Investigation(title=body.query, query=body.query.strip(), depth=body.depth, options=body.options, status="pending")
    db.add(inv)
    db.flush()
    jobs.enqueue(db, inv)
    jobs.kick()
    db.refresh(inv)
    return inv_out(inv)


@router.post("/investigations/{inv_id}/rerun")
async def rerun(inv_id: str, max_entities: int | None = Query(default=None, ge=MIN_ENTITIES), db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    if inv.status in ("running", "pending"):
        raise HTTPException(409, "Investigation déjà en cours : arrêtez-la d'abord")
    inv.options = {k: v for k, v in (inv.options or {}).items() if not k.startswith("_")}  # clés internes d'anciennes versions
    if max_entities:
        inv.options = {**inv.options, "max_entities": min(max_entities, get_settings().max_entities_limit)}
    jobs.enqueue(db, inv)
    jobs.kick()
    db.refresh(inv)
    return inv_out(inv)


@router.post("/investigations/{inv_id}/resume")
async def resume(inv_id: str, db: Session = Depends(get_db)):
    """Reprend une investigation arrêtée ou en erreur à sa première étape inachevée, sans refaire les précédentes."""
    inv = get_inv(db, inv_id)
    if not jobs.resumable(db, inv):
        raise HTTPException(409, "Aucun point de reprise pour cette investigation : relancez-la")
    jobs.enqueue(db, inv, fresh=False)
    jobs.kick()
    db.refresh(inv)
    return inv_out(inv)


@router.post("/investigations/{inv_id}/stop")
async def stop_investigation(inv_id: str, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    if inv.status not in ("running", "pending"):
        raise HTTPException(409, "Cette investigation n'est pas en cours")
    await jobs.stop(db, inv)
    return inv_out(get_inv(db, inv_id))


@router.post("/investigations/stop-all")
async def stop_all(db: Session = Depends(get_db)):
    running = list(db.scalars(select(Investigation).where(Investigation.status.in_(("running", "pending")))))
    for inv in running:
        await jobs.stop(db, inv)
    return {"stopped": len(running)}


@router.delete("/investigations/{inv_id}", status_code=204)
async def delete_investigation(inv_id: str, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    if inv.status in ("running", "pending"):
        await jobs.stop(db, inv)
        inv = get_inv(db, inv_id)
    near = neighbours(db, inv_id)
    for model in (RedFlag, Document, Event, Financial, Relation, Entity, SourceRecord, InvestigationCheckpoint):
        db.query(model).filter(model.investigation_id == inv_id).delete()
    remove(db, inv_id)
    db.delete(inv)
    db.commit()
    refresh(db, near)  # les dossiers voisins ne citent plus celui-ci
    return Response(status_code=204)


@router.get("/investigations/{inv_id}")
def get_investigation(inv_id: str, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv_id)))
    root = next((e for e in ents if e.is_root), None)
    flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)))
    counts = {
        "companies": sum(1 for e in ents if e.kind == "company"),
        "persons": sum(1 for e in ents if e.kind == "person"),
        "relations": db.scalar(select(func.count()).select_from(Relation).where(Relation.investigation_id == inv_id)),
        "events": db.scalar(select(func.count()).select_from(Event).where(Event.investigation_id == inv_id)),
        "documents": db.scalar(select(func.count()).select_from(Document).where(Document.investigation_id == inv_id)),
        "sources": db.scalar(select(func.count()).select_from(SourceRecord).where(SourceRecord.investigation_id == inv_id)),
        "red_flags": dict(Counter(f.severity for f in flags)),
    }
    out = inv_out(inv, counts)
    out["lecture"] = reading = reading_state(db, inv)
    out["log"] = inv.log
    out["risk_detail"] = inv.risk_detail
    out["synthese"] = executive.build(flags, {e.id: e for e in ents}, inv.risk_detail) if inv.status == "done" or reading else None
    out["sources_etat"] = source_policy.report(inv.sources_state)
    out["reprenable"] = jobs.resumable(db, inv)
    out["position"] = jobs.position(db, inv)
    out["root"] = entity_out(root, full=True) if root else None
    if root:  # plusieurs Mo quand tous les actes sont lus : servi à part, à l'ouverture de l'onglet Actes
        out["root"]["data"] = {k: v for k, v in out["root"]["data"].items() if k != "lecture_actes"}
    return out


@router.get("/investigations/{inv_id}/suivi")
def follow(inv_id: str, db: Session = Depends(get_db)):
    """Avancement seul, léger : l'interface le demande toutes les quelques secondes, parfois pendant des heures."""
    inv = get_inv(db, inv_id)
    return {"status": inv.status, "progress": inv.progress, "position": jobs.position(db, inv), "lecture": reading_state(db, inv),
            "log": (inv.log or [])[-5:]}


@router.get("/investigations/{inv_id}/actes")
def acts(inv_id: str, db: Session = Depends(get_db)):
    """Lecture des actes et comptes : résultats complets, enrichis au fil de la lecture."""
    get_inv(db, inv_id)
    root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
    data = (root.data or {}) if root else {}
    return {"lecture": data.get("lecture_actes"), "recoupements": data.get("recoupements_actes")}


@router.get("/investigations/{inv_id}/graph")
def graph(inv_id: str, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv_id)))
    rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv_id)))
    flagged = Counter(f.entity_id for f in db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)))
    nodes = []
    for e in ents:
        n = entity_out(e)
        n["flags"] = flagged.get(e.id, 0)
        ident = (e.data or {}).get("identite") or {}
        n["subtype"] = (
            "root" if e.is_root else
            "person" if e.kind == "person" else
            "holding" if any(r.source_id == e.id and r.kind in ("dirigeant_pm", "participation") for r in rels) else
            "company"
        )
        n["naf"] = ident.get("activite_principale")
        nodes.append(n)
    from ..services.network import graph_extras

    extras = graph_extras(ents, rels)
    levels = extras["chains"]["niveaux"]
    for n in nodes:
        n["niveau_controle"] = levels.get(n["id"])
    return {"nodes": nodes + extras["nodes"], "edges": [rel_out(r) for r in rels] + extras["edges"],
            "chains": extras["chains"], "domiciliations": extras["domiciliations"]}


@router.get("/investigations/{inv_id}/graph/explore")
def graph_explore(inv_id: str, db: Session = Depends(get_db)):
    """Écosystème de la cible pour l'onglet Graphe : actes, marchés, flux, alertes et ponts, avec la source de chaque lien."""
    from ..services.graph_view import explore

    return explore(db, get_inv(db, inv_id))


@router.get("/investigations/{inv_id}/entities/{entity_id}")
def entity_detail(inv_id: str, entity_id: str, db: Session = Depends(get_db)):
    e = db.get(Entity, entity_id)
    if not e or e.investigation_id != inv_id:
        raise HTTPException(404, "Entité introuvable")
    rels = list(db.scalars(select(Relation).where(
        Relation.investigation_id == inv_id, (Relation.source_id == entity_id) | (Relation.target_id == entity_id))))
    other_ids = {r.source_id for r in rels} | {r.target_id for r in rels}
    others = {o.id: o for o in db.scalars(select(Entity).where(Entity.id.in_(other_ids)))}
    fins = list(db.scalars(select(Financial).where(Financial.entity_id == entity_id)))
    source_ids = set(e.source_ids or [])
    for r in rels:
        source_ids |= set(r.source_ids)
    return {
        "entity": entity_out(e, full=True),
        "relations": [
            {**rel_out(r), "other": entity_out(others[r.target_id if r.source_id == entity_id else r.source_id]),
             "direction": "out" if r.source_id == entity_id else "in"}
            for r in rels if (r.target_id if r.source_id == entity_id else r.source_id) in others
        ],
        "events": [event_out(x) for x in db.scalars(select(Event).where(Event.entity_id == entity_id).order_by(Event.date.desc()))],
        "red_flags": [flag_out(x, e) for x in db.scalars(select(RedFlag).where(RedFlag.entity_id == entity_id))],
        "documents": [doc_out(x) for x in db.scalars(select(Document).where(Document.entity_id == entity_id).order_by(Document.date.desc()))],
        "financials": financial.analyze(fins, (e.data or {}).get("identite")) if fins else None,
        "sources": [source_out(s) for s in db.scalars(select(SourceRecord).where(SourceRecord.id.in_(source_ids)))],
    }


@router.get("/investigations/{inv_id}/financials")
def financials(inv_id: str, entity_id: str | None = None, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    if entity_id is None:
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        if not root:
            raise HTTPException(404, "Entreprise racine absente")
        entity_id = root.id
    e = db.get(Entity, entity_id)
    fins = list(db.scalars(select(Financial).where(Financial.entity_id == entity_id)))
    inpi = (e.data or {}).get("comptes_inpi") or {}
    # Comparaison : sociétés liées disposant de comptes publics
    peers = db.execute(
        select(Entity.id, Entity.label, func.count(Financial.id)).join(Financial, Financial.entity_id == Entity.id)
        .where(Entity.investigation_id == inv_id).group_by(Entity.id, Entity.label)
    ).all()
    return {"entity": entity_out(e), "analysis": financial.analyze(fins, (e.data or {}).get("identite")),
            "lecture_bilan": reading(inpi.get("bilans_saisis"), inpi.get("source_id")),
            "benchmark": (e.data or {}).get("benchmark"),
            "entities_with_financials": [{"id": p[0], "label": p[1], "exercices": p[2]} for p in peers]}


@router.post("/investigations/{inv_id}/benchmark")
async def compute_benchmark(inv_id: str, entity_id: str | None = None, db: Session = Depends(get_db)):
    from ..services.benchmark import benchmark_entity

    ensure_idle(get_inv(db, inv_id))
    e = db.get(Entity, entity_id) if entity_id else db.scalar(
        select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
    if not e or e.investigation_id != inv_id or e.kind != "company":
        raise HTTPException(404, "Société introuvable")
    try:
        bench = await benchmark_entity(db, e)
    except HttpError as exc:
        raise HTTPException(502, f"Source indisponible : {exc}")
    if not bench:
        raise HTTPException(422, "Comparaison impossible : code NAF ou comptes publics absents")
    return bench


@router.get("/investigations/{inv_id}/timeline")
def timeline(inv_id: str, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    ents = {e.id: e.label for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
    evs = db.scalars(select(Event).where(Event.investigation_id == inv_id).order_by(Event.date.desc().nulls_last()))
    return [{**event_out(e), "entity_label": ents.get(e.entity_id)} for e in evs]


@router.get("/investigations/{inv_id}/redflags")
def redflags(inv_id: str, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    ents = {e.id: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
    flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)))
    flags.sort(key=lambda f: (-SEV_ORDER.get(f.severity, 0), -f.confidence))
    return [{**flag_out(f, ents.get(f.entity_id)), "entity_label": ents[f.entity_id].label if f.entity_id in ents else None} for f in flags]


@router.get("/investigations/{inv_id}/legality")
def legality(inv_id: str, db: Session = Depends(get_db)):
    """Grille de contrôle : état de chaque point (signal, rien relevé, données manquantes, contrôle manuel) et textes à vérifier."""
    inv = get_inv(db, inv_id)
    ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv_id)))
    flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)))
    ratios = set(db.scalars(select(Financial.entity_id).where(Financial.investigation_id == inv_id)))
    return control_grid(inv, ents, flags, ratios)


@router.post("/investigations/{inv_id}/legality")
def legality_refresh(inv_id: str, db: Session = Depends(get_db)):
    """Applique les règles actuelles aux données déjà collectées, sans interroger de nouveau les sources."""
    inv = get_inv(db, inv_id)
    if inv.status != "done":
        raise HTTPException(409, "Investigation non terminée")
    detect_red_flags(db, inv)
    return legality(inv_id, db)


@router.get("/investigations/{inv_id}/red-flags/{flag_id}/preuve")
def red_flag_proof(inv_id: str, flag_id: str, db: Session = Depends(get_db)):
    """Extrait, ligne de comptes ou annonce qui a déclenché le signal, avec l'adresse de la source et la date de consultation."""
    from ..services.proof import Proofs

    f = db.get(RedFlag, flag_id)
    if not f or f.investigation_id != inv_id:
        raise HTTPException(404, "Signal recalculé entre-temps : actualisez la page")
    return Proofs(db, inv_id).of(f)


@router.get("/investigations/{inv_id}/documents")
def documents(inv_id: str, kind: str | None = None, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    q = select(Document).where(Document.investigation_id == inv_id)
    if kind:
        q = q.where(Document.kind == kind)
    ents = {e.id: e.label for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
    return [{**doc_out(d), "entity_label": ents.get(d.entity_id)} for d in db.scalars(q.order_by(Document.date.desc().nulls_last()))]


@router.get("/investigations/{inv_id}/press")
def press(inv_id: str, db: Session = Depends(get_db)):
    """Presse et web par cible : articles classés par pertinence et séparés selon le risque d'homonymie."""
    get_inv(db, inv_id)
    ents = {e.id: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
    docs = list(db.scalars(select(Document).where(Document.investigation_id == inv_id, Document.kind == "presse")))
    targets: dict[str, dict] = {}
    for e in ents.values():
        if (e.data or {}).get("recherches_web"):
            targets[e.id] = {"entity_id": e.id, "label": e.label, "kind": e.kind, "is_root": e.is_root,
                             "recherches_web": e.data["recherches_web"], "faible": [], "moyen": [], "eleve": []}
    for d in docs:
        e = ents.get(d.entity_id)
        t = targets.setdefault(d.entity_id, {"entity_id": d.entity_id, "label": e.label if e else "?", "kind": e.kind if e else None,
                                             "is_root": bool(e and e.is_root), "recherches_web": [], "faible": [], "moyen": [], "eleve": []})
        t[d.homonym_risk if d.homonym_risk in ("faible", "moyen", "eleve") else "eleve"].append(doc_out(d))
    for t in targets.values():
        for k in ("faible", "moyen", "eleve"):
            t[k].sort(key=lambda d: ((d["data"] or {}).get("score", 0), str(d["date"] or "")), reverse=True)
    out = sorted(targets.values(), key=lambda t: (not t["is_root"], t["kind"] != "company", t["label"]))
    return {"cibles": out, "total": len(docs)}

@router.get("/investigations/{inv_id}/public-contracts")
def public_contracts(inv_id: str, db: Session = Depends(get_db)):
    """Marchés publics (DECP) de la cible et des sociétés liées, acheteurs identifiés et alertes de conflit d'intérêts."""
    inv = get_inv(db, inv_id)
    ents = {e.id: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
    root = next((e for e in ents.values() if e.is_root), None)
    summary = (root.data or {}).get("commande_publique") if root else None
    if summary is None:  # investigation antérieure : marchés de la cible seulement, s'ils ont été lus
        decp = ((root.data or {}).get("decp") if root else None)
        if not decp:
            return {"disponible": False}
        summary = {"societes": [{"entity_id": root.id, "label": root.label, "siren": root.siren, "cible": True,
                                 "lien": "Société enquêtée", "total": decp.get("total"), "source_id": decp.get("source_id")}],
                   "acheteurs": {}, "ancien_format": True}
    buyers = summary.get("acheteurs") or {}
    societes = []
    for s in summary.get("societes") or []:
        e = ents.get(s["entity_id"])
        decp = ((e.data or {}).get("decp") if e else None) or {}
        societes.append({**s, "montant_total": decp.get("montant_total", s.get("montant_total")),
                         "par_nature": decp.get("par_nature") or [], "tronque": decp.get("tronque"),
                         "principaux_acheteurs": [{**b, "niveau": (buyers.get(b.get("siren")) or {}).get("niveau"),
                                                   "commune": (buyers.get(b.get("siren")) or {}).get("libelle_commune")}
                                                  for b in decp.get("principaux_acheteurs") or []][:15],
                         "marches": decp.get("marches") or [], "sous_traitances": decp.get("sous_traitances") or []})
    codes = ("ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS", "ELU_LIE_ATTRIBUTAIRE", "LOBBY_MARCHES_PUBLICS")
    flags = [{**flag_out(f, ents.get(f.entity_id)), "entity_label": ents[f.entity_id].label if f.entity_id in ents else None}
             for f in db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv.id, RedFlag.code.in_(codes)))]
    flags.sort(key=lambda f: (-SEV_ORDER.get(f["severity"], 0), -f["confidence"]))
    return {"disponible": True, **{k: v for k, v in summary.items() if k not in ("societes", "acheteurs")},
            "societes": societes, "acheteurs_identifies": len(buyers), "alertes": flags}


def inpi_document(db: Session, inv_id: str, doc_id: str) -> Document:
    get_inv(db, inv_id)
    d = db.get(Document, doc_id)
    if not d or d.investigation_id != inv_id:
        raise HTTPException(404, "Document introuvable")
    check_inpi(d.url)
    return d


def check_inpi(url: str | None) -> None:
    from ..connectors.inpi import BASE as INPI_BASE

    if not (url or "").startswith(INPI_BASE + "/"):
        raise HTTPException(400, "Seuls les actes et comptes déposés à l'INPI sont servis ici")
    if not registry.inpi.is_configured():
        raise HTTPException(503, "Identifiants INPI non configurés (INPI_USERNAME et INPI_PASSWORD)")


@router.get("/investigations/{inv_id}/documents/{doc_id}/pdf")
async def document_pdf(inv_id: str, doc_id: str, db: Session = Depends(get_db)):
    """PDF d'origine (acte ou comptes INPI) : téléchargé avec les identifiants du serveur et affiché tel quel."""
    d = inpi_document(db, inv_id, doc_id)
    db.commit()  # pas de transaction ouverte pendant le téléchargement
    return await inpi_pdf(d.url, (d.data or {}).get("id") or d.id)


@router.get("/actes/citations")
def act_citations(q: str = Query(min_length=2, max_length=200), db: Session = Depends(get_db)):
    """Recherche inverse : quels actes déjà lus citent cette société (SIREN ou nom) ou cette personne."""
    from ..services.act_index import search

    return search(db, q)


@router.get("/actes/citations/{citation_id}/pdf")
async def act_citation_pdf(citation_id: str, db: Session = Depends(get_db)):
    c = db.get(ActCitation, citation_id)
    if not c:
        raise HTTPException(404, "Acte relu ou retiré de l'index : relancez la recherche")
    check_inpi(c.doc_url)
    db.commit()  # pas de transaction ouverte pendant le téléchargement
    return await inpi_pdf(c.doc_url, c.id)


async def inpi_pdf(url: str, name: str) -> FileResponse:
    import os
    import tempfile

    from starlette.background import BackgroundTask

    fd, path = tempfile.mkstemp(suffix=".pdf")
    os.close(fd)
    try:
        await registry.inpi.download_pdf(url, path)
    except HttpError as exc:
        os.unlink(path)
        raise HTTPException(502, f"INPI : {exc}")
    except Exception:
        os.unlink(path)
        raise
    return FileResponse(path, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}.pdf"'},
                        background=BackgroundTask(os.unlink, path))


@router.post("/investigations/{inv_id}/documents/{doc_id}/read", status_code=202)
def document_read(inv_id: str, doc_id: str, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Lit un acte ou des comptes à la demande (texte natif ou OCR) ; résultat dans l'onglet Actes."""
    ensure_idle(get_inv(db, inv_id))
    d = inpi_document(db, inv_id, doc_id)
    d.data = {**(d.data or {}), "lecture": {"en_cours": True}}
    db.commit()
    background.add_task(act_reading.read_one_document, inv_id, doc_id)
    return {"statut": "en_cours"}


@router.get("/investigations/{inv_id}/sources")
def sources(inv_id: str, db: Session = Depends(get_db)):
    get_inv(db, inv_id)
    return [source_out(s) for s in db.scalars(select(SourceRecord).where(SourceRecord.investigation_id == inv_id).order_by(SourceRecord.fetched_at))]


@router.get("/investigations/{inv_id}/sources/{source_id}")
def source_detail(inv_id: str, source_id: str, db: Session = Depends(get_db)):
    s = db.get(SourceRecord, source_id)
    if not s or s.investigation_id != inv_id:
        raise HTTPException(404, "Source introuvable")
    return source_out(s, payload=True)


@router.get("/investigations/{inv_id}/hypotheses")
def hypotheses(inv_id: str, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    from ..services.leads import build_leads

    return {"hypotheses": ai.deterministic_hypotheses(ai.build_context(db, inv)), "pistes": build_leads(db, inv),
            "engine": "règles"}


@router.post("/investigations/{inv_id}/ask")
async def ask(inv_id: str, body: AskBody, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    try:
        return await ai.ask(db, inv, body.question)
    except Exception as exc:
        raise HTTPException(502, f"Fournisseur d'IA indisponible : {exc}")


@router.post("/investigations/{inv_id}/summary")
async def regenerate_summary(inv_id: str, db: Session = Depends(get_db)):
    inv = get_inv(db, inv_id)
    ensure_idle(inv)
    inv.summary, inv.summary_engine = await ai.summarize_investigation(db, inv)
    db.commit()
    return {"summary": inv.summary, "engine": inv.summary_engine}


@router.post("/ai/analyze")
async def analyze(body: AnalyzeBody):
    try:
        return await ai.analyze_text(body.text)
    except Exception as exc:
        raise HTTPException(502, f"Fournisseur d'IA indisponible : {exc}")


@router.get("/investigations/{inv_id}/report.pdf")
def report_pdf(inv_id: str, db: Session = Depends(get_db)):
    from ..services.memory import Busy
    from ..services.report import render_pdf, render_pdf_isolated

    inv = get_inv(db, inv_id)
    if inv.status != "done" and reading_state(db, inv) is None:
        raise HTTPException(409, "Le rapport est disponible une fois l'investigation terminée")
    if get_settings().worker_process:
        db.commit()  # aucune transaction ouverte pendant la mise en page
        try:
            pdf = render_pdf_isolated(inv_id)
        except Busy as exc:
            raise HTTPException(503, str(exc))
    else:
        pdf = render_pdf(db, inv)
    name = f"rapport-{inv.root_siren or inv.id[:8]}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/investigations/{inv_id}/report.html")
def report_html(inv_id: str, db: Session = Depends(get_db)):
    from ..services.report import render_html

    inv = get_inv(db, inv_id)
    return Response(render_html(db, inv), media_type="text/html")
