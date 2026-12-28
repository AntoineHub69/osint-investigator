"""Croisement avec les décisions de sanction de la H2A (ex-H3C).

Qui est cherché :
- la personne ou la société enquêtée ;
- les dirigeants personnes physiques de la société enquêtée ;
- ses commissaires aux comptes (cabinets et personnes physiques déclarés au registre).
En mode personne, les « sociétés cibles » sont celles que la personne dirige.

Le résultat (racine.data["h2a"]) dit toujours ce que la source couvre et ne couvre pas : la H2A ne sanctionne
que les commissaires aux comptes et leurs cabinets. Ne rien y trouver ne prouve donc pas l'absence de
condamnation, et l'interface ne doit jamais présenter un résultat vide comme un casier vierge.
Si le site est inaccessible, chaque cible reçoit un lien de recherche prérempli."""
from __future__ import annotations

import re

from sqlalchemy import select

from ..connectors import registry
from ..connectors.bodacc import to_date
from ..connectors.h2a import PAGES, natures, search_url
from ..models import Document, Entity, Relation
from .qualify import normalize
from .sanctions import company_match_level, company_matches, person_matches

COUVERTURE = {
    "couvre": [
        "Décisions de la Commission des sanctions de la H2A (depuis 2024).",
        "Décisions de la formation restreinte du H3C, qui jugeait ces dossiers de 2018 à 2023.",
        "Accords de composition administrative homologués (sanction négociée avec le commissaire aux comptes).",
        "Uniquement les commissaires aux comptes (personnes physiques) et les sociétés de commissariat aux comptes.",
    ],
    "ne_couvre_pas": [
        "Les dirigeants d'entreprise qui ne sont pas commissaires aux comptes : la H2A n'a aucun pouvoir sur eux.",
        "Les condamnations pénales, civiles ou commerciales (casier judiciaire, tribunaux) et les interdictions de gérer.",
        "Les sanctions d'autres autorités : AMF, ACPR, Autorité de la concurrence, ordre des experts-comptables.",
        "Les décisions publiées sous forme anonyme, et celles antérieures à 2018 ou retirées du site après leur délai de publication.",
    ],
    "avertissement": ("Aucune décision trouvée ne signifie pas absence de condamnation : seulement qu'aucune décision "
                      "publiée et nominative de la H2A ou du H3C ne cite ce nom."),
}

CAC_ROLE = "commissaire"


def targets(inv_engine, root: Entity) -> list[dict]:
    """Personnes et sociétés à rechercher, avec leur rôle dans le dossier."""
    db, inv = inv_engine.db, inv_engine.inv
    by_id = {e.id: e for e in inv_engine.entities.values()}
    rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
    out: list[dict] = []
    seen: set[str] = set()

    def add(ent: Entity | None, role: str):
        if ent is None or ent.id in seen or not ent.label or ent.label.startswith(("SIREN ", "Entreprise non diffusible")):
            return
        if ent.kind == "person" and not (ent.data or {}).get("nom"):
            return
        seen.add(ent.id)
        out.append({"entity": ent, "role": role})

    if root.kind == "company":
        add(root, "Société enquêtée")
        cibles = [root]
    else:
        add(root, "Personne enquêtée")
        cibles = [by_id[r.target_id] for r in rels if r.source_id == root.id and r.kind in ("dirigeant", "ancien_dirigeant")
                  and by_id.get(r.target_id) and by_id[r.target_id].kind == "company"][:10]
    cible_ids = {c.id: c for c in cibles}
    # Commissaires aux comptes des sociétés cibles
    for r in rels:
        c = cible_ids.get(r.target_id)
        if c is None:
            continue
        is_cac = r.kind == "commissaire_aux_comptes" or CAC_ROLE in normalize(r.role)
        if is_cac:
            qual = (r.role or "commissaire aux comptes").strip()
            add(by_id.get(r.source_id), f"{qual[:1].upper()}{qual[1:]} de {c.label}")
    # Dirigeants personnes physiques de la société enquêtée
    if root.kind == "company":
        for r in rels:
            if r.target_id == root.id and r.kind in ("dirigeant", "ancien_dirigeant") and CAC_ROLE not in normalize(r.role):
                p = by_id.get(r.source_id)
                if p and p.kind == "person":
                    add(p, ("Ancien dirigeant" if r.kind == "ancien_dirigeant" else "Dirigeant") + f" de {root.label}"
                        + (f" ({r.role})" if r.role else ""))
    return out[:40]


def _person_extract(summary: str, nom: str) -> str | None:
    """Phrase du résumé qui concerne la personne (pour une décision visant plusieurs personnes)."""
    n = normalize(nom)
    text = summary.replace(", et à l'encontre", ". À l'encontre")
    # coupe aux fins de phrase, pas après une civilité abrégée (« M. Christian Latouche »)
    for sentence in re.split(r"(?<!\bM)(?<!\bMM)(?<!\bMme)\.\s+(?=[A-ZÀ-Ý])", text):
        if n and n in normalize(sentence):
            return sentence.strip().rstrip(".") + "."
    return None


def match(decisions: list[dict], ent: Entity) -> list[tuple[dict, str, str | None]]:
    """(décision, risque d'homonymie, extrait) pour chaque décision qui cite l'entité."""
    hits = []
    d = ent.data or {}
    for dec in decisions:
        if dec["anonyme"]:
            continue
        if ent.kind == "person":
            if any(person_matches(d.get("nom"), d.get("prenoms"), v) for v in dec["personnes_visees"]):
                # aucune date de naissance publiée : homonymie toujours possible
                hits.append((dec, "moyen", _person_extract(dec["resume"], d.get("nom"))))
        else:
            ident = d.get("identite") or {}
            names = [ent.label, ident.get("nom_raison_sociale")]
            levels = [company_match_level(names, v) for v in dec["personnes_visees"]]
            level = "faible" if "faible" in levels else "moyen" if "moyen" in levels else None
            if level is None and any(company_matches(n, dec["resume"]) for n in names if n):
                level = "moyen"  # société citée seulement dans le résumé (ex. mise hors de cause)
            if level:
                core = normalize(ident.get("nom_raison_sociale") or ent.label).split(" ")[0]
                hits.append((dec, level, _person_extract(dec["resume"], core)))
    return hits


def _manual_links(cibles: list[dict]) -> list[dict]:
    return [{"label": f"Rechercher « {c['label']} » sur le site de la H2A", "url": c["recherche_url"]} for c in cibles] + [
        {"label": "Décisions de la Commission des sanctions (H2A)", "url": PAGES["commission"]},
        {"label": "Décisions de la formation restreinte (H3C, 2018-2023)", "url": PAGES["formation_restreinte"]},
        {"label": "Accords de composition administrative", "url": PAGES["accords"]},
    ]


def _search_name(ent: Entity) -> str:
    d = ent.data or {}
    if ent.kind == "person" and d.get("nom"):
        first = (d.get("prenoms") or "").replace(",", " ").split(" ")[0]
        return f"{first} {d['nom']}".strip()
    return (d.get("identite") or {}).get("nom_raison_sociale") or ent.label


async def screen(inv_engine, root: Entity) -> dict:
    """Recherche les cibles dans les décisions H2A et enregistre le résultat sur la racine."""
    db, inv = inv_engine.db, inv_engine.inv
    tg = targets(inv_engine, root)
    cibles = [{"entity_id": t["entity"].id, "label": t["entity"].label, "kind": t["entity"].kind, "role": t["role"],
               "recherche_url": search_url(_search_name(t["entity"])), "correspondances": 0} for t in tg]
    result: dict = {"statut": "ok", "couverture": COUVERTURE, "cibles": cibles, "correspondances": [],
                    "cac_identifies": sum(1 for c in cibles if CAC_ROLE in normalize(c["role"]))}

    res = await inv_engine.safe("H2A (sanctions des commissaires aux comptes)", inv_engine.ahead.take("h2a", registry.h2a.decisions), timeout=90)
    if not res:
        result.update(statut="inaccessible",
                      erreur=("Le site de la H2A n'a pas répondu ou a refusé l'accès automatique. "
                              "Vérifiez chaque nom avec les liens de recherche ci-dessous."),
                      liens_manuels=_manual_links(cibles))
        root.data = {**(root.data or {}), "h2a": result}
        db.commit()
        return result

    sid = inv_engine.record(res)
    decisions = res.data
    if res.copy_reason:
        result["copie_du"] = res.fetched_at.date().isoformat()
    dates = sorted(d["date_decision"] or d["date_publication"] for d in decisions if d["date_decision"] or d["date_publication"])
    result.update(source_id=sid, decisions_total=len(decisions), anonymes=sum(1 for d in decisions if d["anonyme"]),
                  periode={"debut": dates[0] if dates else None, "fin": dates[-1] if dates else None},
                  liens_manuels=_manual_links(cibles)[len(cibles):])
    by_id = {c["entity_id"]: c for c in cibles}
    for t in tg:
        ent = t["entity"]
        for dec, risk, extrait in match(decisions, ent):
            by_id[ent.id]["correspondances"] += 1
            # nature propre à la personne quand le résumé la distingue (décision visant plusieurs personnes)
            own = natures(extrait) if extrait else []
            dec = {**dec, "natures": own or dec["natures"], "natures_decision": dec["natures"]}
            nature = ", ".join(dec["natures"]) or "voir la décision"
            result["correspondances"].append({**dec, "entity_id": ent.id, "entite": ent.label, "role": t["role"],
                                              "homonymie": risk, "extrait": extrait})
            db.add(Document(
                investigation_id=inv.id, entity_id=ent.id, kind="sanction",
                title=f"{dec['instance']} {dec['reference'] or ''} – {dec['titre']}".replace("  ", " ")[:500],
                url=dec["url"] or dec["pdf"], date=to_date(dec["date_decision"] or dec["date_publication"]),
                publisher="Haute autorité de l'audit (H2A)",
                excerpt=f"{nature} : {extrait or dec['resume']}"[:1200],
                qualification="sanction_h2a" if dec["sanction_prononcee"] else "decision_h2a_sans_sanction",
                homonym_risk=risk,
                data={"source": "h2a", **dec, "entite": ent.label, "role": t["role"]}, source_id=sid,
            ))
    db.commit()
    root.data = {**(root.data or {}), "h2a": result}
    db.commit()
    return result
