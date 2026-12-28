"""Règles inter-dossiers : ce qu'un dossier seul ne montre pas.

Elles lisent l'index global (global_index.World), c'est-à-dire les liens de ce dossier complétés par ceux de tous les autres
et des actes déjà lus. Chaque justificatif nomme le lien, sa source et la date de consultation.

Une identité entre dossiers repose toujours sur un SIREN ou sur un état civil avec mois de naissance. Ces signaux sont des
indices à vérifier : partager un dirigeant, une adresse ou un associé n'a rien d'illégal en soi."""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..models import ActCitation, Entity, IndexNode, Investigation, RedFlag
from . import scoring
from .act_index import person_name_key
from .global_index import CAPITAL, HUB, Link, World, identified, is_cac
from .qualify import normalize

log = logging.getLogger(__name__)

RULES_CROSS = {
    "PONT_ENTRE_DOSSIERS": "Personne ou société commune aux premiers cercles de deux dossiers distincts, sans que l'autre cible figure dans celui-ci.",
    "SCI_LIEE_AUTRE_DOSSIER": "SCI ou société immobilière d'un proche d'un dossier, installée à l'adresse de la cible d'un autre dossier.",
    "PARTICIPATIONS_CIRCULAIRES": "Boucle de détention ou de contrôle (A détient B, B détient C, C détient A), tous dossiers et actes confondus.",
    "CARROUSEL_DIRIGEANT": "Même dirigeant, même secteur : au moins trois sociétés, dont deux fermées ou en procédure, chacune créée autour de la fin d'une autre.",
    "CARROUSEL_DOMICILIATION": "Au moins trois sociétés de courte durée ou en procédure collective au siège de la cible, avec des dirigeants différents.",
    "ELU_LIE_ATTRIBUTAIRE": "Élu lié par le capital, une société tierce ou la sous-traitance à une société attributaire de marchés de sa collectivité.",
    "PERSONNE_ACTES_HORS_REGISTRE": "Personne présente dans plusieurs actes lus comme représentant ou associé, sans mandat connu dans ces sociétés.",
    "CAC_INTERETS_COMMUNS": "Commissaire aux comptes (ou dirigeant de son cabinet) détenant ou dirigeant une société avec un dirigeant ou associé de la société contrôlée.",
}
CODES = tuple(RULES_CROSS)
IMMO_NAF, IMMO_NJ = ("68.20", "68.10"), "65"
LINK_WORD = {"dirigeant": "dirige", "dirigeant_pm": "dirige", "actionnaire": "est associé de", "participation": "détient une part de",
             "beneficiaire_effectif": "est bénéficiaire effectif de", "ancien_dirigeant": "a dirigé", "ancien_actionnaire": "a été associé de"}
MAX_CYCLE = 6
# Holdings, immobilier et conseil de gestion : plusieurs sociétés par personne y sont la norme
SECTORS_IGNORED = ("64", "66", "68", "70")


def _d(v) -> date | None:
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _months(a: date, b: date) -> float:
    return (b - a).days / 30.4


def _public(data: dict, label: str) -> bool:
    name = f" {normalize(label)} "
    return str(data.get("nj") or "")[:1] in ("4", "7", "9") or any(k in name for k in (" spl ", " sem ", "societe publique locale", "economie mixte"))


def _real_estate(data: dict) -> bool:
    return str(data.get("naf") or "").startswith(IMMO_NAF) or str(data.get("nj") or "")[:2] == IMMO_NJ


def _says(w: World, k: Link) -> str:
    return f"{w.label(k.source)} {LINK_WORD.get(k.kind, 'est lié à')} {w.label(k.target)}"


def circle(w: World, center: str) -> dict[str, list[Link]]:
    """Premier cercle d'une société : dirigeants, associés et participations, puis leurs autres sociétés, avec le chemin suivi.
    Les organismes publics et les têtes de réseau, qui relient tout le monde, n'y mènent pas plus loin."""
    paths: dict[str, list[Link]] = {center: []}
    first = [(k.source, k) for k in w.controllers(center, former=True)] + [(k.target, k) for k in w.controlled(center)]
    for key, k in first:
        paths.setdefault(key, [k])
    for key, k in first:
        links = w.controlled(key, former=True)
        if not identified(key) or len(links) > HUB or _public(w.data(key), w.label(key)):
            continue
        for j in links:
            paths.setdefault(j.target, [k, j])
    return paths


# ------------------------------------------------------------------ dossiers voisins
def other_dossiers(w: World, keys: set[str], limit: int = 12) -> dict[str, dict]:
    """Dossiers terminés dont la cible n'est pas celle-ci et qui contiennent au moins une de ces clés (le plus récent par cible)."""
    keys = sorted(k for k in keys if identified(k))
    hits = defaultdict(set)
    for i in range(0, len(keys), 400):
        for inv_id, key in w.db.execute(select(IndexNode.investigation_id, IndexNode.key).where(
                IndexNode.key.in_(keys[i:i + 400]), IndexNode.investigation_id != w.inv.id)):
            hits[inv_id].add(key)
    if not hits:
        return {}
    rows = w.db.execute(select(Investigation.id, Investigation.title, IndexNode.key).join(IndexNode, IndexNode.investigation_id == Investigation.id)
                        .where(Investigation.id.in_(hits), Investigation.status == "done", IndexNode.is_root.is_(True))
                        .order_by(Investigation.created_at.desc()))
    out: dict[str, dict] = {}
    for inv_id, title, root in rows:
        if root != w.root and root not in out:
            out[root] = {"id": inv_id, "titre": title, "cles": hits[inv_id]}
    return dict(sorted(out.items(), key=lambda kv: -len(kv[1]["cles"]))[:limit])


def bridges(w: World, mine: dict[str, list[Link]]) -> list[dict]:
    """Ponts : clés communes au premier cercle de cette cible et à celui de la cible d'un autre dossier."""
    found = []
    others = other_dossiers(w, set(mine))
    w.expand(others)
    for root, o in others.items():
        if root in w.own or not root.startswith("company:"):
            continue  # déjà visible dans ce dossier : ce n'est pas un pont caché
        w.expand({k.source for k in w.controllers(root, former=True)} | {k.target for k in w.controlled(root)})
        theirs = circle(w, root)
        shared = [k for k in mine if k in theirs and k != w.root and identified(k) and not _public(w.data(k), w.label(k))
                  and len(w.controlled(k)) <= HUB]
        if not shared:
            continue
        shared = [k for k in shared if k != root] or shared  # la cible elle-même seulement si rien d'autre ne relie
        best = min(shared, key=lambda k: (len(mine[k]) + len(theirs[k]), k))
        found.append({"dossier": o["id"], "titre": o["titre"], "cible": w.label(root), "siren": root[8:], "cle": best, "cible_cle": root,
                      "commun": w.label(best), "autres_communs": [w.label(k) for k in shared if k != best][:5],
                      "chemin": [*mine[best], *theirs[best]]})
    return sorted(found, key=lambda b: len(b["chemin"]))


def bridge_flags(fb, w: World, root: Entity, mine: dict, found: list[dict]):
    for b in found[:5]:
        failing = w.data(b["cible_cle"]).get("procedure")
        fb.add("PONT_ENTRE_DOSSIERS", "reseau", "medium" if failing else "low", 0.6 if len(b["chemin"]) <= 2 else 0.4,
               f"Lien avec un autre dossier : {b['cible']}",
               f"{b['commun']} relie {root.label} à {b['cible']}, cible d'un autre dossier qui n'apparaît pas dans celui-ci : "
               + " ; ".join(dict.fromkeys(_says(w, k) for k in b["chemin"])) + ". "
               + (f"Autres points communs : {', '.join(b['autres_communs'])}. " if b["autres_communs"] else "")
               + (f"{b['cible']} a fait l'objet d'une procédure collective (première annonce le {failing}). " if failing else "")
               + "Un dirigeant ou un associé commun n'a rien d'irrégulier : rechercher les flux entre les deux groupes.",
               root, [{"dossier_lie": b["dossier"], "cible": b["cible"], "siren": b["siren"]}, *[w.proof(k) for k in b["chemin"]]], root.source_ids)


def premises_flags(fb, w: World, root: Entity, mine: dict, ents: dict[str, Entity]):
    """SCI d'un côté, locaux de l'autre : le loyer éventuel n'est visible dans aucun des deux dossiers pris seul."""
    done = set()

    def report(sci: str, owner: Link, tenant: str, address: str):
        if (sci, tenant) in done:
            return
        done.add((sci, tenant))
        here = tenant == w.root
        fb.add("SCI_LIEE_AUTRE_DOSSIER", "reseau", "medium", 0.5, f"{w.label(sci)} : société immobilière à l'adresse de {w.label(tenant)}",
               f"{_says(w, owner)}, société immobilière dont le siège est à la même adresse que {w.label(tenant)} ({w.label(address)}). "
               + ("Ce lien vient d'un autre dossier. " if here else f"{w.label(tenant)} est la cible d'un autre dossier. ")
               + "La société immobilière est peut-être bailleresse : demander le bail et comparer le loyer au marché. Aucun loyer n'est publié.",
               ents.get(sci) or root, [w.proof(owner), *[w.proof(k) for x in (sci, tenant) for k in w.out.get(x, ()) if k.target == address]],
               root.source_ids)

    def owned_by(sci: str, people) -> Link | None:
        return next((k for k in w.controllers(sci) if k.source in people and identified(k.source)), None)

    # 1. Une SCI du premier cercle, à l'adresse de la cible d'un autre dossier
    scis = {k: a for k in mine if k != w.root and _real_estate(w.data(k)) and (a := w.address(k))}
    w.expand(set(scis.values()))
    my_people = {k for k in mine if len(mine[k]) == 1}
    targets = {}
    for a in set(scis.values()):
        if len(set(w.at_address(a))) < HUB / 4:
            targets[a] = set(w.at_address(a))
    others = other_dossiers(w, {x for xs in targets.values() for x in xs}, limit=50)
    root_address = w.address(w.root)
    for sci, a in scis.items():
        for tenant in targets.get(a, ()):
            if tenant in others and tenant not in w.own and a != root_address and (o := owned_by(sci, my_people)):
                report(sci, o, tenant, a)
    # 2. À l'adresse de la cible, une SCI connue d'un autre dossier seulement
    if root_address:
        w.expand({root_address})
        there = set(w.at_address(root_address))
        if len(there) < HUB / 4:
            foreign = {k for k in there if k not in w.own and _real_estate(w.data(k))}
            w.expand(foreign)
            for sci in foreign:
                if owner := next((k for k in w.controllers(sci) if identified(k.source)), None):
                    report(sci, owner, w.root, root_address)


# ------------------------------------------------------------------ boucles de capital
def cycles(w: World, starts: list[str]) -> list[list[Link]]:
    kinds = (*CAPITAL, "dirigeant_pm")
    for start in starts:  # la suite de la chaîne peut n'être connue que d'autres dossiers
        front = {start}
        for _ in range(MAX_CYCLE):
            w.expand(front, control_only=True)
            nxt = {k.target for s in front for k in w.out.get(s, ()) if k.kind in kinds and k.target.startswith("company:") and not is_cac(k.role)}
            front = nxt - w._asked_control - w._asked
            if not front or len(front) > 200:
                break
    found: dict[frozenset, list[Link]] = {}
    budget = [20000]

    def walk(start: str, node: str, path: list[Link], seen: set[str]):
        if budget[0] <= 0 or len(path) >= MAX_CYCLE:
            return
        best: dict[str, Link] = {}  # un seul lien par société visée : le capital prime sur la présidence
        for k in w.out.get(node, ()):
            if k.kind in kinds and not is_cac(k.role) and k.target.startswith("company:"):
                if k.target not in best or best[k.target].kind == "dirigeant_pm":
                    best[k.target] = k
        for target, k in best.items():
            budget[0] -= 1
            if target == start:
                loop = [*path, k]
                found.setdefault(frozenset(x.source for x in loop), loop)
            elif target not in seen:
                walk(start, target, [*path, k], seen | {target})

    for start in starts:
        walk(start, start, [], {start})
    return list(found.values())


def circular_flags(fb, w: World, root: Entity, mine: dict, ents: dict[str, Entity]):
    starts = [k for k in mine if k.startswith("company:") and len(mine[k]) <= 1]
    for loop in cycles(w, starts)[:5]:
        capital = [k for k in loop if k.kind in CAPITAL]
        if not capital:
            if all(k.inv == w.inv.id for k in loop):
                continue  # boucle de présidences visible dans ce seul dossier : STRUCTURE_COMPLEXE la signale
        whole = len(capital) == len(loop)
        big = whole and all(k.pct is None or k.pct > 10 for k in loop)
        conf = 0.75 if whole and all(k.pct is not None for k in loop) else 0.55
        if any(k.by_name for k in loop):
            conf *= 0.6
        names = [w.label(k.source) for k in loop]
        fb.add("PARTICIPATIONS_CIRCULAIRES", "reseau", "high" if big else "medium", conf,
               ("Participations réciproques : " if len(loop) == 2 and whole else "Boucle de contrôle : ") + " → ".join([*names, names[0]]),
               " ; ".join(_says(w, k) + (f" ({k.pct:g} %)" if k.pct is not None else "") for k in loop) + ". "
               + ("Une boucle de capital gonfle les fonds propres affichés et peut priver de droit de vote les titres concernés. " if capital else
                  "Aucune personne physique n'apparaît en tête de cette boucle. ")
               + ("" if whole else "Une présidence n'est pas une détention : vérifier le capital de chaque société. ")
               + "Infraction possible seulement au-delà des seuils légaux, à vérifier dans les registres de mouvements de titres.",
               ents.get(loop[0].source) or root, [w.proof(k) for k in loop], root.source_ids)


# ------------------------------------------------------------------ carrousels
def _ended(d: dict) -> date | None:
    ends = [x for x in (_d(d.get("fermeture")) if d.get("etat") == "C" else None, _d(d.get("procedure"))) if x]
    return min(ends) if ends else None


def carousel_flags(fb, w: World, root: Entity, mine: dict, ents: dict[str, Entity]):
    for person in [k for k, path in mine.items() if k.startswith("person:") and identified(k) and len(path) <= 1]:
        by_sector = defaultdict(dict)
        for k in w.controlled(person, former=True):
            d = w.data(k.target)
            sector = str(d.get("naf") or "")[:2]
            if k.kind in ("dirigeant", "ancien_dirigeant") and sector and sector not in SECTORS_IGNORED and _d(d.get("creation")) \
                    and not _public(d, w.label(k.target)):
                by_sector[sector][k.target] = k
        for sector, links in by_sector.items():
            ended = {c: e for c in links if (e := _ended(w.data(c)))}
            # Une société née entre six mois avant et deux ans après la fin d'une autre prend possiblement sa suite
            relays = [(a, c) for a, end in ended.items() for c in links if c != a and -6 <= _months(end, _d(w.data(c)["creation"])) <= 24]
            if len(links) < 3 or len(ended) < 2 or len({c for _, c in relays}) < 2:
                continue
            procs = [c for c in ended if w.data(c).get("procedure")]
            rows = sorted(links, key=lambda c: w.data(c)["creation"])
            elsewhere = [c for c in rows if c not in w.own]
            fb.add("CARROUSEL_DIRIGEANT", "reseau", "high" if len(procs) >= 2 else "medium", 0.65,
                   f"{w.label(person)} : {len(links)} sociétés successives dans le même secteur",
                   f"{len(ended)} de ces sociétés sont fermées ou en procédure collective, et {len({c for _, c in relays})} ont été créées autour de la fin "
                   f"d'une autre (activité {sector}). " + (f"{len(elsewhere)} ne sont connues que par d'autres dossiers. " if elsewhere else "")
                   + "Ce schéma peut servir à laisser des dettes derrière soi ; il s'explique aussi par une activité relancée après un échec. "
                   "Comparer clients, salariés, matériel et dettes laissées.",
                   ents.get(person) or root,
                   [{"societe": w.label(c), "siren": c[8:], "creation": w.data(c)["creation"], "fin": str(ended.get(c) or "") or None,
                     "procedure": w.data(c).get("procedure"), **w.proof(links[c])} for c in rows[:15]], (ents.get(person) or root).source_ids)


def domiciliation_flags(fb, w: World, root: Entity):
    address = w.address(w.root)
    if not address:
        return
    w.expand({address})
    there = set(w.at_address(address)) - {w.root}
    w.expand(there)
    short = {}
    for c in there:
        d = w.data(c)
        start, end = _d(d.get("creation")), _ended(d)
        if d.get("procedure") or (start and end and 0 <= _months(start, end) < 36):
            short[c] = d
    leaders = {c: {k.source for k in w.controllers(c, former=True) if k.source.startswith("person:")} for c in short}
    people = set().union(*leaders.values()) if leaders else set()
    if len(short) < 3 or len(people) < 2:
        return
    mass = len(there) >= HUB / 2 or bool(((root.data or {}).get("adresse_partagee") or {}).get("centre_de_domiciliation"))
    fb.add("CARROUSEL_DOMICILIATION", "reseau", "low" if mass else "medium", 0.35 if mass else 0.55,
           f"{len(short)} sociétés éphémères ou défaillantes au siège de {root.label}",
           f"Parmi {len(there)} autres sociétés connues à cette adresse, {len(short)} ont duré moins de trois ans ou sont passées en procédure collective, "
           f"avec {len(people)} dirigeants différents. "
           + ("L'adresse accueille de nombreuses sociétés (domiciliation probable), ce qui explique une partie de ces cas. " if mass else "")
           + "Vérifier qui paie le local, et si un même gestionnaire est derrière ces sociétés.",
           root, [{"societe": w.label(c), "siren": c[8:], "creation": d.get("creation"), "fermeture": d.get("fermeture"), "procedure": d.get("procedure"),
                   "dirigeants": ", ".join(sorted(w.label(p) for p in leaders[c]))[:200]} for c, d in sorted(short.items())[:15]], root.source_ids)


# ------------------------------------------------------------------ élus et marchés publics
def elected_flags(fb, w: World, root: Entity, entities: list[Entity], ents: dict[str, Entity]):
    """Élu relié à l'attributaire autrement que par sa direction : capital, société intermédiaire, sous-traitance, groupement."""
    from .public_contracts import contract_line, contracts_by_buyer, seat_in_buyer, territory_match

    buyers = ((root.data or {}).get("commande_publique") or {}).get("acheteurs") or {}
    if not buyers:
        return
    people = {k: e for k, e in ents.items() if e.kind == "person" and identified(k)}

    def stake(person: Entity, b: dict) -> tuple[str, bool] | None:
        """(fonction, vrai si l'acheteur est sa propre collectivité)"""
        d = person.data or {}
        if seat := seat_in_buyer(d, b):
            return f"élu de l'acheteur ({seat.get('fonction') or 'conseiller'})", True
        levels = [(m, territory_match(m, b)) for m in d.get("mandats_electifs") or []]
        if hit := next((m for m, lv in levels if lv == "collectivite"), None):
            return f"{hit['mandat']} de la collectivité acheteuse", True
        return None

    for y, c in ents.items():
        if c.kind != "company" or _public(w.data(y), c.label):
            continue
        decp = (c.data or {}).get("decp") or {}
        by_buyer = contracts_by_buyer(c)
        subs = defaultdict(list)
        for s in decp.get("sous_traitances") or []:
            subs[s.get("acheteur_siren")].append(s)
        for bs in (set(by_buyer) | set(subs)) & set(buyers):
            b = buyers[bs]
            partners = {f"company:{x[:9]}" for m in by_buyer.get(bs, ()) for x in m.get("cotitulaires") or []}
            partners |= {f"company:{s['autre_siren']}" for s in subs.get(bs, ()) if s.get("autre_siren")}
            for pk, p in people.items():
                got = stake(p, b)
                if not got:
                    continue
                mine = w.controlled(pk, former=True)
                direct = [k for k in mine if k.target == y]
                led = any(k.kind in ("dirigeant", "ancien_dirigeant") for k in direct)
                if led and by_buyer.get(bs):
                    continue  # dirigeant de l'attributaire : ELU_ACHETEUR_MARCHES et ELU_MARCHES_PUBLICS le signalent
                why, path = None, []
                if direct:
                    why = "comme sous-traitante" if led else "alors que l'élu est lié à son capital"
                    path = direct[:1]
                else:
                    for k in mine:
                        x = k.target
                        if _public(w.data(x), w.label(x)):
                            continue
                        tie = next((j for j in [*w.controlled(x), *w.controllers(x)] if y in (j.source, j.target)), None)
                        if tie:
                            why, path = f"et est liée à {w.label(x)}, société de l'élu", [k, tie]
                            break
                        if x in partners:
                            why, path = f"avec {w.label(x)}, société de l'élu", [k]
                            break
                if not why:
                    continue
                lines = [contract_line(m) for m in by_buyer.get(bs, ())[:5]] + [
                    {"date": s.get("date"), "sous_traitance": s.get("role"), "montant": s.get("montant"), "autre_siren": s.get("autre_siren"),
                     "objet": s.get("objet")} for s in subs.get(bs, ())[:5]]
                fb.add("ELU_LIE_ATTRIBUTAIRE", "conflit_interets", "high", 0.6,
                       f"{p.label} : lien indirect avec un marché de {b.get('nom') or bs}",
                       f"{p.label} est {got[0]}, {b.get('nom') or bs}. {c.label} intervient sur ses marchés {why}. "
                       + " ; ".join(_says(w, k) for k in path) + ". Prise illégale d'intérêts possible, à vérifier : dates du mandat et des marchés, "
                       "participation de l'élu à la décision, déport, déclaration d'intérêts (HATVP).",
                       c, [*[w.proof(k) for k in path], *lines], sorted({*(c.source_ids or []), *(p.source_ids or []), decp.get("source_id"), b.get("source_id")} - {None}))


# ------------------------------------------------------------------ actes et registre
def unregistered_flags(fb, w: World, root: Entity, mine: dict, ents: dict[str, Entity]):
    """Personnes qui agissent dans les actes sans figurer au registre : représentant répété, ou associé de plusieurs sociétés."""
    sirens = [k[8:] for k in mine if k.startswith("company:") and len(mine[k]) <= 1]
    rows = list(w.db.scalars(select(ActCitation).where(ActCitation.owner_siren.in_(sirens), ActCitation.type == "personne", ActCitation.statut == "lu").limit(3000)))
    if not rows:
        return
    names = {(c.name_key, c.naissance) for c in rows if c.naissance}
    more = [c for c in w.db.scalars(select(ActCitation).where(ActCitation.name_key.in_({n for n, _ in names}), ActCitation.type == "personne",
                                                             ActCitation.statut == "lu").limit(3000)) if (c.name_key, c.naissance) in names]
    acts = defaultdict(dict)
    for c in [*rows, *more]:
        if c.naissance and c.owner_siren:
            acts[(c.name_key, c.naissance)][c.id] = c

    def known(name: str, siren: str) -> bool:
        """Mandat présent ou passé au registre, au nom de cette personne (le mois de naissance n'est pas toujours publié)."""
        for k in w.into.get(f"company:{siren}", ()):
            if k.kind in ("dirigeant", "ancien_dirigeant", "commissaire_aux_comptes") and k.source.startswith("person:"):
                d = w.data(k.source)
                nom, prenom = (d.get("nom") or k.source[7:].split("|")[0]), (d.get("prenoms") or (k.source.split("|") + [""])[1])
                if person_name_key(nom, prenom) == name:
                    return True
        return False

    w.expand({f"company:{c.owner_siren}" for cs in acts.values() for c in cs.values()})
    for (name, birth), cs in acts.items():
        outside = [c for c in cs.values() if not known(name, c.owner_siren) and f"company:{c.owner_siren}" in w.nodes]
        companies = {c.owner_siren for c in outside}
        speaks = [c for c in outside if normalize(c.role).startswith("representant de")]
        repeated = len({c.doc_url for c in speaks}) >= 2
        if len(companies) < 3 and not repeated:
            continue
        label = outside[0].label
        fb.add("PERSONNE_ACTES_HORS_REGISTRE", "gouvernance", "medium" if len(companies) >= 3 else "low", 0.45,
               f"{label} : présent dans les actes, absent du registre",
               (f"Associé ou représentant dans les actes de {len(companies)} sociétés, sans mandat connu dans aucune. " if len(companies) >= 3 else
                f"Représente un associé dans {len({c.doc_url for c in speaks})} actes, sans mandat connu dans la société. ")
               + "Un associé ou un mandataire n'a pas à figurer au registre. Rechercher des actes de direction (signature bancaire, contrats, salariés) "
               "avant d'évoquer une gérance de fait ou un prête-nom.",
               root, [{"personne": c.label, "societe": c.owner_label, "siren": c.owner_siren, "role": c.role, "document": c.doc_title,
                       "date": c.doc_date, "page": c.page, "source": c.doc_url} for c in sorted(outside, key=lambda c: c.doc_date or "")[:12]], root.source_ids)


# ------------------------------------------------------------------ commissaire aux comptes
def auditor_flags(fb, w: World, root: Entity, mine: dict, ents: dict[str, Entity]):
    for c in [k for k in mine if k in ents and k.startswith("company:") and len(mine[k]) <= 1]:
        auditors = {k.source for k in w.into.get(c, ()) if k.kind == "commissaire_aux_comptes" or (k.kind == "dirigeant" and is_cac(k.role))}
        if not auditors:
            continue
        w.expand(auditors)
        side: dict[str, list[Link]] = {}
        for a in auditors:
            side[a] = []
            if a.startswith("company:"):
                for k in w.controllers(a):
                    if k.source.startswith("person:") and identified(k.source):
                        side.setdefault(k.source, [k])
        w.expand(side)
        managers = {k.source for k in w.controllers(c) if identified(k.source)} - set(side)
        w.expand(managers)
        held = [k for a in side for k in w.controlled(a) if k.target == c and k.kind in CAPITAL]
        shared = []
        for s in side:
            for k in w.controlled(s):
                x = k.target
                if x in auditors or x == c or _public(w.data(x), w.label(x)):
                    continue
                for j in w.controllers(x):
                    if j.source in managers and not (k.kind == j.kind == "dirigeant" and k.inv == j.inv == w.inv.id):
                        shared.append((s, k, j))  # deux mandats vus dans ce seul dossier : CAC_LIEN_DIRIGEANT le signale
        if not held and not shared:
            continue
        facts = [_says(w, k) for k in held] + [f"{_says(w, k)}, comme {w.label(j.source)}" for _, k, j in shared[:4]]
        fb.add("CAC_INTERETS_COMMUNS", "legalite", "high", 0.6, f"{w.label(c)} : intérêts communs avec le commissaire aux comptes",
               " ; ".join(dict.fromkeys(facts)) + ". Un commissaire aux comptes ne peut avoir d'intérêt auprès de la société qu'il contrôle : "
               "incompatibilité possible, à vérifier (dates de la mission et de la participation, montant).",
               ents.get(c) or root, [w.proof(k) for k in held] + [w.proof(x) for s, k, j in shared[:4] for x in (*side[s], k, j)], (ents.get(c) or root).source_ids)


# ------------------------------------------------------------------ point d'entrée
def cross_flags(fb, db: Session, inv: Investigation, entities: list[Entity], root: Entity | None) -> None:
    """Exécute les règles inter-dossiers et note les ponts trouvés sur la cible. L'index de ce dossier doit être à jour."""
    if root is None:
        return
    w = World(db, inv)
    if w.root is None:
        return
    ents = {(f"company:{e.siren}" if e.kind == "company" and e.siren else e.key): e for e in entities}
    w.expand({w.root})
    near = {k.source for k in w.controllers(w.root, former=True)} | {k.target for k in w.controlled(w.root)}
    w.expand(near)
    mine = circle(w, w.root)
    found: list[dict] = []

    def bridge(fb):
        found.extend(bridges(w, mine))
        bridge_flags(fb, w, root, mine, found)

    fb.guard("ponts entre dossiers", root, bridge)
    fb.guard("locaux et sociétés immobilières", root, premises_flags, w, root, mine, ents)
    fb.guard("participations circulaires", root, circular_flags, w, root, mine, ents)
    fb.guard("carrousel de dirigeants", root, carousel_flags, w, root, mine, ents)
    fb.guard("carrousel d'adresses", root, domiciliation_flags, w, root)
    fb.guard("élus et attributaires liés", root, elected_flags, w, root, entities, ents)
    fb.guard("personnes hors registre", root, unregistered_flags, w, root, mine, ents)
    fb.guard("intérêts du commissaire aux comptes", root, auditor_flags, w, root, mine, ents)
    root.data = {**(root.data or {}), "ponts_dossiers": [
        {**{k: b[k] for k in ("dossier", "titre", "cible", "siren", "commun", "autres_communs")}, "chemin": [w.proof(k) for k in b["chemin"]]} for b in found[:20]]}


def neighbours(db: Session, inv_id: str, limit: int = 5) -> list[str]:
    """Dossiers les plus proches : ceux qui partagent le plus de sociétés ou de personnes identifiées avec celui-ci."""
    keys = select(IndexNode.key).where(IndexNode.investigation_id == inv_id, IndexNode.kind != "address", IndexNode.key.not_like("%|?"))
    return list(db.scalars(select(IndexNode.investigation_id).join(Investigation, Investigation.id == IndexNode.investigation_id).where(
        IndexNode.key.in_(keys), IndexNode.investigation_id != inv_id, Investigation.status == "done")
        .group_by(IndexNode.investigation_id).order_by(func.count().desc(), IndexNode.investigation_id).limit(limit)))


def refresh(db: Session, inv_ids: list[str]) -> int:
    """Recalcule les seules règles inter-dossiers de dossiers terminés, quand un dossier voisin apparaît, change ou disparaît."""
    from .redflags import FlagBuilder, store_score

    changed = 0
    for inv_id in inv_ids:
        inv = db.get(Investigation, inv_id)
        if inv is None or inv.status != "done":
            continue
        entities = list(db.scalars(select(Entity).where(Entity.investigation_id == inv_id)))
        root = next((e for e in entities if e.is_root), None)
        before = {(f.code, f.title) for f in db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id, RedFlag.code.in_(CODES)))}
        fb = FlagBuilder(inv)
        cross_flags(fb, db, inv, entities, root)
        if {(f.code, f.title) for f in fb.items} != before:
            db.execute(delete(RedFlag).where(RedFlag.investigation_id == inv_id, RedFlag.code.in_(CODES)))
            db.add_all(fb.items)
            db.flush()
            flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id)))
            for e in entities:
                e.risk_score = scoring.entity_score([f for f in flags if f.entity_id == e.id])
            store_score(db, inv, flags, {e.id: e for e in entities})
            changed += 1
        db.commit()
        db.expunge_all()
    return changed
