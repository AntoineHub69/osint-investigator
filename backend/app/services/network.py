"""Structure du réseau : chaînes de contrôle (holdings) et adresses de domiciliation partagées.

Fonctions pures, sans requête externe : elles lisent les entités et relations déjà collectées et servent
à la fois à l'API de cartographie et au rapport PDF.

Chaîne de contrôle : suite de sociétés reliées par un lien « dirigeant personne morale » (la société A
préside ou dirige la société B, montage typique de holding en SAS) ou par une participation citée dans
les comptes déposés (A détient B). Le registre ne publie pas la répartition du capital : une présidence
n'est pas la preuve d'une détention majoritaire, ce que le rapport rappelle.

Domiciliation partagée : plusieurs sociétés du réseau (cible, holdings, filiales, sociétés des dirigeants)
déclarent leur siège à la même adresse normalisée."""
from __future__ import annotations

import hashlib
from collections import defaultdict

from .normalize import address_signature, is_masked

# Liens orientés de l'amont (qui contrôle) vers l'aval (qui est contrôlé)
CONTROL_KINDS = ("dirigeant_pm", "participation", "actionnaire")
CONTROL_LABEL = {"dirigeant_pm": "dirigeant personne morale", "participation": "participation citée dans les comptes",
                 "actionnaire": "associé d'après un acte déposé"}
DOMICILIATION_NAF = "82.11"


def _ident(e) -> dict:
    return (e.data or {}).get("identite") or {}


def _node(e, link=None) -> dict:
    ident = _ident(e)
    return {"id": e.id, "label": e.label, "siren": e.siren, "kind": e.kind,
            "etat": ident.get("etat_administratif") or (e.data or {}).get("etat_administratif"),
            "naf": ident.get("activite_principale"),
            "lien": link.kind if link is not None else None,
            "lien_libelle": CONTROL_LABEL.get(link.kind, link.kind) if link is not None else None,
            "role": (link.role or "") if link is not None else None}


def control_chains(ents: list, rels: list, max_levels: int = 10, max_chains: int = 40) -> dict:
    """Chaînes de contrôle au-dessus (amont) et au-dessous (aval) de la cible.

    Pour une investigation sur une personne, les chaînes partent de chacune de ses sociétés.
    Renvoie aussi, pour chaque entité de société, son niveau relatif (+n au-dessus, -n au-dessous)."""
    by_id = {e.id: e for e in ents}
    root = next((e for e in ents if e.is_root), None)
    if root is None:
        return {"amont": [], "aval": [], "niveaux": {}, "niveaux_amont": 0, "niveaux_aval": 0, "personnes_en_tete": []}
    up, down = defaultdict(list), defaultdict(list)
    leaders = defaultdict(list)
    for r in rels:
        if r.source_id == r.target_id or r.source_id not in by_id or r.target_id not in by_id:
            continue
        if r.kind in CONTROL_KINDS and by_id[r.source_id].kind == "company":
            up[r.target_id].append(r)
            down[r.source_id].append(r)
        elif r.kind == "dirigeant" and by_id[r.source_id].kind == "person":
            leaders[r.target_id].append(r)

    if root.kind == "person":
        starts = [by_id[r.target_id] for r in rels if r.source_id == root.id and r.kind == "dirigeant" and r.target_id in by_id]
    else:
        starts = [root]

    levels: dict[str, int] = {s.id: 0 for s in starts}

    def walk(start, edges, pick, sign: int) -> list[dict]:
        chains: list[dict] = []

        def dfs(node, path, links, seen):
            if len(chains) >= max_chains:
                return
            nxt = [(by_id[pick(r)], r) for r in edges.get(node.id, [])]
            nxt = [(n, r) for n, r in nxt if n.kind == "company"]
            if not nxt or len(path) > max_levels:
                if len(path) > 1:
                    chains.append(_chain(path, links, seen_loop=False))
                return
            ended = False
            for n, r in sorted(nxt, key=lambda x: (x[1].kind != "dirigeant_pm", x[0].label or "")):
                if n.id in seen:  # boucle de contrôle (A dirige B qui dirige A) : signalée, pas parcourue
                    if not ended:
                        chains.append(_chain(path + [n], links + [r], seen_loop=True))
                        ended = True
                    continue
                lvl = sign * len(path)
                if n.id not in levels or abs(lvl) < abs(levels[n.id]):
                    levels[n.id] = lvl
                dfs(n, path + [n], links + [r], seen | {n.id})

        dfs(start, [start], [], {start.id})
        return chains

    def _chain(path, links, seen_loop):
        top = path[-1]
        return {
            "depart": _node(path[0]),
            "etapes": [_node(n, l) for n, l in zip(path[1:], links)],
            "niveaux": len(path) - 1,
            "boucle": seen_loop,
            "tete": _node(top),
            "personnes_tete": [{"id": r.source_id, "label": by_id[r.source_id].label, "role": r.role or ""}
                               for r in leaders.get(top.id, [])][:6],
        }

    amont, aval = [], []
    for s in starts[:20]:
        amont += walk(s, up, lambda r: r.source_id, +1)
        aval += walk(s, down, lambda r: r.target_id, -1)
    amont.sort(key=lambda c: -c["niveaux"])
    aval.sort(key=lambda c: -c["niveaux"])
    top_persons = {}
    for c in amont:
        if not c["boucle"]:
            for p in c["personnes_tete"]:
                top_persons.setdefault(p["id"], {**p, "holdings": []})["holdings"].append(c["tete"]["label"])
    for p in top_persons.values():
        p["holdings"] = sorted(set(p["holdings"]))
    return {
        "amont": amont[:max_chains], "aval": aval[:max_chains], "niveaux": levels,
        "niveaux_amont": max((c["niveaux"] for c in amont), default=0),
        "niveaux_aval": max((c["niveaux"] for c in aval), default=0),
        "personnes_en_tete": list(top_persons.values())[:20],
    }


def address_id(sig: str) -> str:
    return "adr_" + hashlib.sha1(sig.encode()).hexdigest()[:12]


def shared_domiciliations(ents: list, rels: list, min_companies: int = 2) -> list[dict]:
    """Adresses de siège communes à plusieurs sociétés du réseau.

    Le réseau exclut les simples voisines d'adresse trouvées par la recherche géographique autour du siège
    de la cible (déjà présentées à part) : seules comptent la cible, ses holdings, filiales et les sociétés
    reliées par un dirigeant. Les voisines sont comptées à titre d'information."""
    by_id = {e.id: e for e in ents}
    network = {e.id for e in ents if e.is_root}
    for r in rels:
        if r.kind not in ("adresse_partagee", "commissaire_aux_comptes"):
            network.update((r.source_id, r.target_id))
    root = next((e for e in ents if e.is_root), None)
    root_addr = ((root.data or {}).get("adresse_partagee") or {}) if root else {}

    groups: dict[str, list] = defaultdict(list)
    labels: dict[str, str] = {}
    for e in ents:
        if e.kind != "company" or e.id not in network:
            continue
        siege = (e.data or {}).get("siege") or {}
        adresse = siege.get("adresse")
        if not adresse or is_masked(adresse):
            continue
        sig = address_signature(adresse)
        if len(sig) < 8:
            continue
        groups[sig].append(e)
        labels.setdefault(sig, adresse)

    dirigeants = defaultdict(set)
    for r in rels:
        if r.kind in ("dirigeant", "dirigeant_pm", "ancien_dirigeant") and r.source_id in by_id:
            dirigeants[r.target_id].add(r.source_id)

    out = []
    for sig, members in groups.items():
        if len(members) < min_companies:
            continue
        ids = {m.id for m in members}
        shared = defaultdict(list)
        for m in members:
            for pid in dirigeants.get(m.id, ()):
                if pid not in ids:
                    shared[pid].append(m.label)
        communs = [{"id": pid, "label": by_id[pid].label, "kind": by_id[pid].kind, "societes": sorted(set(s))}
                   for pid, s in shared.items() if len(set(s)) >= 2]
        has_root = bool(root and root.id in ids)
        domiciliataire = [m.label for m in members if str(_ident(m).get("activite_principale") or "").startswith(DOMICILIATION_NAF)]
        if has_root:
            domiciliataire += [d.get("nom") or d.get("siren") for d in root_addr.get("domiciliataire") or []]
        out.append({
            "id": address_id(sig),
            "adresse": labels[sig],
            "societes": [{**_node(m), "est_cible": m.is_root} for m in sorted(members, key=lambda m: (not m.is_root, m.depth, m.label or ""))],
            "nombre": len(members),
            "cible": has_root,
            "dirigeants_communs": sorted(communs, key=lambda c: -len(c["societes"]))[:10],
            "domiciliataire": sorted(set(x for x in domiciliataire if x))[:3],
            "centre_de_domiciliation": bool(domiciliataire) or (has_root and bool(root_addr.get("centre_de_domiciliation"))),
            "voisines_hors_reseau": (root_addr.get("nombre_societes") if has_root else None),
        })
    out.sort(key=lambda g: (not g["cible"], -g["nombre"]))
    return out


def graph_extras(ents: list, rels: list) -> dict:
    """Éléments ajoutés à la cartographie : niveau de contrôle par société, nœuds « adresse » et leurs liens."""
    chains = control_chains(ents, rels)
    doms = shared_domiciliations(ents, rels)
    nodes, edges = [], []
    for g in doms:
        nodes.append({"id": g["id"], "kind": "address", "subtype": "domiciliation" if g["centre_de_domiciliation"] else "address",
                      "label": g["adresse"], "depth": 1, "risk_score": 0, "flags": 0, "is_root": False,
                      "nombre": g["nombre"]})
        for s in g["societes"]:
            edges.append({"id": f"{g['id']}_{s['id']}", "source": s["id"], "target": g["id"], "kind": "domiciliation",
                          "role": "Siège social", "data": {}, "source_ids": []})
    return {"chains": chains, "domiciliations": doms, "nodes": nodes, "edges": edges}
