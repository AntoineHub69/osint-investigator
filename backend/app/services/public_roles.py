"""Croisement des personnes et sociétés d'une investigation avec les élus et les représentants d'intérêts.

Appelé en fin de cascade, après le criblage des sanctions. Les référentiels sont lus en base (voir
referentials.py) : aucune requête externe ici. Chaque correspondance devient un document traçable et
une donnée de l'entité, exploitée ensuite par les règles d'alerte."""
from __future__ import annotations

from datetime import datetime, timezone

from ..connectors.base import ConnectorResult
from ..models import Document, Entity
from . import referentials as refs


def _source(name: str, label: str, url: str, ref) -> ConnectorResult:
    return ConnectorResult(connector=name, source_name=label, url=url, public_url=url, status_code=200,
                           data=None, payload={"charge_le": ref.loaded_at.isoformat() if ref.loaded_at else None,
                                               "lignes": ref.rows, "details": ref.details},
                           fetched_at=ref.loaded_at or datetime.now(timezone.utc))


def mandate_label(m: dict) -> str:
    title = m["fonction"] if m.get("fonction") and m["mandat"] in ("Maire",) else m["mandat"]
    if m.get("fonction") and m["mandat"] != "Maire":
        title = f"{m['mandat']} ({m['fonction']})"
    return f"{title}" + (f" – {m['territoire']}" if m.get("territoire") else "")


def screen(engine, root: Entity, max_persons: int = 80) -> dict:
    db, inv = engine.db, engine.inv
    ents = list(engine.entities.values())
    persons = sorted([e for e in ents if e.kind == "person" and (e.data or {}).get("nom")], key=lambda e: e.depth)[:max_persons]
    # Sociétés du réseau (dirigeants, participations), pas les simples voisines d'adresse
    from sqlalchemy import select

    from ..models import Relation

    network = {x for r in db.scalars(select(Relation).where(Relation.investigation_id == inv.id, Relation.kind != "adresse_partagee"))
               for x in (r.source_id, r.target_id)}
    companies = [e for e in ents if e.kind == "company" and e.siren and (e.is_root or e.id in network)]
    out = {"elus": 0, "lobbyistes": 0, "personnes_hatvp": 0, "elus_charge": False, "hatvp_charge": False}

    ref_elus = refs.status(db, "elus")
    if ref_elus.status == "ok" or ref_elus.rows:
        out["elus_charge"] = True
        sid = None
        for p in persons:
            d = p.data or {}
            found = refs.elected_mandates(db, d.get("nom"), d.get("prenoms"), d.get("date_de_naissance"))
            if not found:
                continue
            sid = sid or engine.record(_source("elus", "Répertoire national des élus (ministère de l'Intérieur)", refs.ELUS_PAGE, ref_elus))
            p.data = {**d, "mandats_electifs": found}
            p.source_ids = sorted(set(p.source_ids or []) | {sid})
            out["elus"] += 1
            for m in found:
                db.add(Document(
                    investigation_id=inv.id, entity_id=p.id, kind="mandat_public",
                    title=f"Mandat électif – {p.label} : {mandate_label(m)}"[:500], url=refs.ELUS_PAGE, date=None,
                    publisher="Ministère de l'Intérieur – Répertoire national des élus",
                    excerpt=f"Né(e) le {m.get('date_naissance')}, mandat depuis le {m.get('debut_mandat') or '?'}"
                            + (f", {m['profession']}" if m.get("profession") else ""),
                    qualification="information", homonym_risk="faible",
                    data={"source": "elus", **m, "entite": p.label}, source_id=sid,
                ))

    ref_h = refs.status(db, "hatvp")
    if ref_h.status == "ok" or ref_h.rows:
        out["hatvp_charge"] = True
        sid = None
        registered = refs.lobbyist_by_siren(db, [c.siren for c in companies])
        for c in companies:
            hit = registered.get(c.siren)
            if not hit:
                continue
            sid = sid or engine.record(_source("hatvp", "Répertoire des représentants d'intérêts (HATVP)", refs.HATVP_PAGE, ref_h))
            c.data = {**(c.data or {}), "hatvp": hit}
            c.source_ids = sorted(set(c.source_ids or []) | {sid})
            out["lobbyistes"] += 1
            db.add(Document(
                investigation_id=inv.id, entity_id=c.id, kind="lobbying",
                title=(f"Client déclaré de représentant(s) d'intérêts – {c.label}" if hit.get("client_de")
                       else f"Représentant d'intérêts inscrit – {hit['denomination']}")[:500], url=refs.HATVP_PAGE, date=None,
                publisher="Haute Autorité pour la transparence de la vie publique",
                excerpt=(f"Déclarée comme cliente par : {', '.join(hit['clients_de'])}" if hit.get("client_de") else
                         "Inscrit au répertoire des représentants d'intérêts" + (f" ({hit['categorie']})" if hit.get("categorie") else "")
                         + (f" ; également cliente de : {', '.join(hit['clients_de'])}" if hit.get("clients_de") else "")),
                qualification="information", homonym_risk="faible", data={"source": "hatvp", **hit, "entite": c.label}, source_id=sid,
            ))
        for p in persons:
            d = p.data or {}
            found = refs.lobbyist_people(db, d.get("nom"), d.get("prenoms"))
            if not found:
                continue
            sid = sid or engine.record(_source("hatvp", "Répertoire des représentants d'intérêts (HATVP)", refs.HATVP_PAGE, ref_h))
            p.data = {**d, "hatvp_personnes": found}
            p.source_ids = sorted(set(p.source_ids or []) | {sid})
            out["personnes_hatvp"] += 1
            for f in found[:3]:
                db.add(Document(
                    investigation_id=inv.id, entity_id=p.id, kind="lobbying",
                    title=f"{p.label} : {f['role']} de {f['organisation']} (représentant d'intérêts)"[:500], url=refs.HATVP_PAGE,
                    date=None, publisher="Haute Autorité pour la transparence de la vie publique",
                    excerpt=(f"Fonction déclarée : {f['fonction']}. " if f.get("fonction") else "")
                            + "La HATVP ne publie pas de date de naissance : homonymie possible, à vérifier.",
                    qualification="information", homonym_risk="moyen", data={"source": "hatvp", **f, "entite": p.label}, source_id=sid,
                ))
    db.commit()
    return out


def log_summary(engine, out: dict) -> None:
    if not out["elus_charge"]:
        engine.logline("Élus : Répertoire national des élus pas encore chargé (chargement automatique en cours ou à relancer "
                       "depuis la page Sources)", "warning")
    else:
        engine.logline(f"Élus : {out['elus']} personne(s) titulaire(s) d'un mandat électif en cours (nom, prénom et mois de naissance)",
                       "warning" if out["elus"] else "info")
    if not out["hatvp_charge"]:
        engine.logline("Représentants d'intérêts : répertoire de la HATVP pas encore chargé", "warning")
    else:
        engine.logline(f"Représentants d'intérêts (HATVP) : {out['lobbyistes']} société(s) inscrite(s), "
                       f"{out['personnes_hatvp']} personne(s) déclarée(s) comme dirigeant ou collaborateur (homonymie possible)")
