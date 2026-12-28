"""Commande publique : marchés attribués à la société enquêtée et aux sociétés de ses dirigeants (DECP), acheteurs
publics identifiés (Annuaire des entreprises) et rapprochement avec les élus.

Appelé en fin de cascade, après le croisement élus / représentants d'intérêts (public_roles), pour donner la
priorité aux sociétés dirigées par un élu. Les règles d'alerte (redflags.public_role_flags) exploitent ensuite :

- la liste des élus publiée par l'Annuaire pour chaque collectivité acheteuse (nom, prénoms, mois de naissance) :
  un dirigeant de la société attributaire qui siège dans l'assemblée de l'acheteur est un rapprochement fort ;
- les mandats du Répertoire national des élus (code de commune, d'EPCI, de département ou de région) comparés à
  la localisation de l'acheteur : acheteur = collectivité de l'élu, ou acheteur situé sur son territoire."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from sqlalchemy import select

from ..connectors import registry
from ..models import Entity, Relation

MAX_COMPANIES = 15
MAX_BUYERS = 40

# Paris, Marseille, Lyon : le siège d'un acheteur est codé par arrondissement, le mandat municipal par commune
PLM = {**{f"751{i:02d}": "75056" for i in range(1, 21)}, **{f"132{i:02d}": "13055" for i in range(1, 17)},
       **{f"6938{i}": "69123" for i in range(1, 10)}}
NJ_DEPARTEMENT, NJ_REGION = "7220", "7230"
MUNICIPAL = ("Maire", "Conseiller municipal", "Conseiller d'arrondissement")
DEPARTEMENTAL = ("Conseiller départemental", "Sénateur", "Député")


# ------------------------------------------------------------------ collecte
async def collect(engine, root: Entity, max_companies: int = MAX_COMPANIES, max_buyers: int = MAX_BUYERS) -> dict:
    from .investigation import LINKED_STEP_TIMEOUT, STEP_TIMEOUT
    from .redflags import _public_body

    db, inv = engine.db, engine.inv
    rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id, Relation.kind != "adresse_partagee")))
    by_id = {e.id: e for e in engine.entities.values()}
    companies = pick_companies(root, by_id, rels, max_companies, _public_body)
    sem = asyncio.Semaphore(3)

    async def one(c: Entity):
        async with sem:
            primary = c.id == root.id
            res = await engine.safe(f"Marchés publics (DECP) {c.siren}", registry.decp.marches(c.siren),
                                    timeout=STEP_TIMEOUT if primary else LINKED_STEP_TIMEOUT, breaker=not primary)
            return c, res

    rows = []
    for c, res in await asyncio.gather(*(one(c) for c in companies)):
        if res is None:
            continue
        sid = engine.record(res)
        c.data = {**(c.data or {}), "decp": {**res.data, "source_id": sid}}
        c.source_ids = sorted(set(c.source_ids or []) | {sid})
        rows.append((c, res.data, sid))

    # Acheteurs : les plus gros montants d'abord, toutes sociétés confondues
    weight: dict[str, float] = {}
    for _, d, _ in rows:
        for b in d.get("principaux_acheteurs") or []:
            weight[b["siren"]] = weight.get(b["siren"], 0) + (b.get("total") or 0) + 1
        for s in d.get("sous_traitances") or []:
            if s.get("acheteur_siren"):
                weight[s["acheteur_siren"]] = weight.get(s["acheteur_siren"], 0) + (s.get("montant") or 0)
    wanted = [s for s, _ in sorted(weight.items(), key=lambda kv: -kv[1]) if s and s.isdigit() and len(s) == 9][:max_buyers]
    bsem = asyncio.Semaphore(4)

    async def buyer(siren: str):
        async with bsem:
            return siren, await engine.safe(f"Acheteur public {siren}", registry.annuaire.get_company(siren),
                                            timeout=LINKED_STEP_TIMEOUT, breaker=True)

    buyers: dict[str, dict] = {}
    for siren, res in await asyncio.gather(*(buyer(s) for s in wanted)):
        if res is None:
            continue
        buyers[siren] = {**buyer_profile(res.data), "source_id": engine.record(res)}

    for c, d, _ in rows:  # nom de l'acheteur absent du format 2024 : repris de l'Annuaire
        for m in d.get("marches") or []:
            m["acheteur_nom"] = m.get("acheteur_nom") or (buyers.get(m.get("acheteur_siren") or "") or {}).get("nom")
        for b in d.get("principaux_acheteurs") or []:
            b["nom"] = (buyers.get(b["siren"]) or {}).get("nom") or b.get("nom")
        for s in d.get("sous_traitances") or []:
            s["acheteur_nom"] = (buyers.get(s.get("acheteur_siren") or "") or {}).get("nom")
        c.data = {**c.data, "decp": {**c.data["decp"], "sous_traitances": d.get("sous_traitances"), "marches": d.get("marches"), "principaux_acheteurs": d.get("principaux_acheteurs")}}

    summary = {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "societes_interrogees": len(companies), "societes_en_echec": len(companies) - len(rows),
        "societes": [{"entity_id": c.id, "label": c.label, "siren": c.siren, "cible": c.id == root.id,
                      "lien": company_link(c, root, by_id, rels), "total": d["total"], "montant_total": d["montant_total"],
                      "periode": d.get("periode"), "co_titulaire": d.get("co_titulaire"), "source_id": sid}
                     for c, d, sid in sorted(rows, key=lambda r: (r[0].id != root.id, -(r[1]["montant_total"] or 0)))],
        "acheteurs": buyers,
        "acheteurs_non_identifies": max(0, len(weight) - len(buyers)),
    }
    root.data = {**(root.data or {}), "commande_publique": summary}
    db.flush()
    return summary


def pick_companies(root: Entity, by_id: dict, rels: list[Relation], limit: int, is_public) -> list[Entity]:
    """Cible d'abord, puis sociétés dirigées par un élu, puis sociétés des dirigeants (actives d'abord, les plus proches).
    Les organismes publics et associatifs du réseau sont écartés : ce sont des acheteurs, pas des attributaires."""
    network = {x for r in rels for x in (r.source_id, r.target_id)}
    elected = {e.id for e in by_id.values() if e.kind == "person" and (e.data or {}).get("mandats_electifs")}
    led_by_elected = {r.target_id for r in rels if r.source_id in elected and r.kind in ("dirigeant", "ancien_dirigeant")}

    def active(e):
        ident = (e.data or {}).get("identite") or (e.data or {}).get("profil_mandat") or {}
        return ident.get("etat_administratif") != "C"

    cands = [e for e in by_id.values() if e.kind == "company" and e.siren and e.siren.isdigit() and len(e.siren) == 9
             and (e.id == root.id or e.id in network) and (e.id == root.id or not is_public(e))]
    cands.sort(key=lambda e: (e.id != root.id, e.id not in led_by_elected, not active(e), e.depth, e.label))
    return cands[:limit]


def company_link(c: Entity, root: Entity, by_id: dict, rels: list[Relation]) -> str:
    if c.id == root.id:
        return "Société enquêtée" if root.kind == "company" else "—"
    people = [by_id[r.source_id].label for r in rels if r.target_id == c.id and r.source_id in by_id
              and by_id[r.source_id].kind == "person" and r.kind in ("dirigeant", "ancien_dirigeant")]
    if root.kind == "person" and any(r.source_id == root.id and r.target_id == c.id for r in rels):
        return f"Mandat de {root.label}"
    return ("Dirigée par " + ", ".join(sorted(set(people))[:3])) if people else "Société liée"


def buyer_profile(r: dict) -> dict:
    siege = r.get("siege") or {}
    coll = (r.get("complements") or {}).get("collectivite_territoriale") or {}
    return {
        "siren": r.get("siren"), "nom": r.get("nom_complet") or r.get("nom_raison_sociale"),
        "nature_juridique": r.get("nature_juridique"), "niveau": coll.get("niveau"),
        "code_collectivite": coll.get("code_insee") or coll.get("code"),
        "commune": siege.get("commune"), "libelle_commune": siege.get("libelle_commune"),
        "departement": siege.get("departement"), "region": siege.get("region"), "epci": siege.get("epci"),
        "elus": [{k: e.get(k) for k in ("nom", "prenoms", "annee_de_naissance", "fonction")} for e in coll.get("elus") or []][:400],
    }


# ------------------------------------------------------------------ rapprochements (fonctions pures, testées)
def _code(v) -> str:
    return str(v or "").strip().upper().lstrip("0")


def _same_person(nom_a, prenoms_a, birth_a, nom_b, prenoms_b, birth_b) -> bool:
    from .referentials import person_match_key

    if not (birth_a and birth_b and len(birth_a) >= 7 and len(birth_b) >= 7):
        return False  # sans mois de naissance, trop d'homonymes pour conclure
    return person_match_key(nom_a, prenoms_a, birth_a) == person_match_key(nom_b, prenoms_b, birth_b)


def seat_in_buyer(person: dict, buyer: dict) -> dict | None:
    """La personne figure-t-elle parmi les élus de la collectivité acheteuse (liste publiée par l'Annuaire) ?"""
    for e in buyer.get("elus") or []:
        if _same_person(person.get("nom"), person.get("prenoms"), person.get("date_de_naissance"),
                        e.get("nom"), e.get("prenoms"), e.get("annee_de_naissance")):
            return e
    return None


def territory_match(m: dict, buyer: dict) -> str | None:
    """« collectivite » si l'acheteur est la collectivité même de l'élu, « territoire » s'il est situé sur son
    territoire, None sinon. Comparaison sur les codes officiels (commune, SIREN d'EPCI, département, région)."""
    code = _code(m.get("code_territoire"))
    if not code:
        return None
    mandat = m.get("mandat") or ""
    commune = _code(buyer.get("commune"))
    commune = _code(PLM.get(buyer.get("commune") or "", commune))
    nj = str(buyer.get("nature_juridique") or "")
    if mandat in MUNICIPAL:
        if _code(buyer.get("code_collectivite")) == code and (buyer.get("niveau") or "").lower() == "commune":
            return "collectivite"
        return "territoire" if commune == code else None
    if mandat == "Conseiller communautaire":
        if _code(buyer.get("siren")) == code:
            return "collectivite"
        return "territoire" if _code(buyer.get("epci")) == code else None
    if mandat in DEPARTEMENTAL:
        if _code(buyer.get("departement")) != code:
            return None
        return "collectivite" if mandat == "Conseiller départemental" and nj == NJ_DEPARTEMENT else "territoire"
    if mandat == "Conseiller régional":
        if _code(buyer.get("region")) != code:
            return None
        return "collectivite" if nj == NJ_REGION else "territoire"
    return None


def contracts_by_buyer(company: Entity) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for m in ((company.data or {}).get("decp") or {}).get("marches") or []:
        if m.get("acheteur_siren"):
            out.setdefault(m["acheteur_siren"], []).append(m)
    return out


def buyer_totals(company: Entity) -> dict[str, dict]:
    return {b["siren"]: b for b in ((company.data or {}).get("decp") or {}).get("principaux_acheteurs") or [] if b.get("siren")}


def contract_line(m: dict) -> dict:
    return {"date": m.get("datenotification"), "acheteur": m.get("acheteur_nom"), "objet": (m.get("objet") or "")[:160],
            "montant": m.get("montant"), "procedure": m.get("procedure"), "offres_recues": m.get("offres_recues")}


def log_summary(engine, s: dict):
    n = sum(1 for x in s["societes"] if x["total"])
    total = sum(x["total"] for x in s["societes"])
    montant = sum(x["montant_total"] or 0 for x in s["societes"])
    amount = f"{montant:,.0f}".replace(",", " ")
    engine.logline(f"Commande publique (DECP) : {s['societes_interrogees']} société(s) interrogée(s), {n} attributaire(s) de "
                   f"{total} marché(s) pour {amount} € ; {len(s['acheteurs'])} acheteur(s) public(s) identifié(s)"
                   + (f" ; {s['societes_en_echec']} société(s) non vérifiée(s) (source indisponible)" if s["societes_en_echec"] else ""),
                   "warning" if s["societes_en_echec"] else "info")
