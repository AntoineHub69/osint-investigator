"""Comparaison de deux investigations : liens cachés entre deux réseaux.

Points communs recherchés :
- sociétés communes (même SIREN) ;
- personnes communes : même nom, même premier prénom et même mois de naissance (identité forte) ;
  mêmes nom et prénom avec une date manquante d'un côté : « homonymie possible », à vérifier ;
- adresses de siège identiques (adresse normalisée).
Pour chaque point commun, le chemin le plus court qui le relie à l'entreprise cible de chaque
investigation est reconstitué : c'est la « passerelle » entre les deux réseaux."""
from __future__ import annotations

from collections import defaultdict, deque

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Entity, Financial, Investigation, Relation
from .normalize import address_signature

REL_LABEL = {
    "dirigeant": "dirigeant de", "dirigeant_pm": "dirigeant (personne morale) de", "ancien_dirigeant": "ancien dirigeant de",
    "adresse_partagee": "même adresse que", "commissaire_aux_comptes": "commissaire aux comptes de",
    "actionnaire": "associé de", "ancien_actionnaire": "ancien associé de", "participation": "détient une part de",
    "mandat_declare": "mandat déclaré dans", "cite_acte": "cite dans un acte",
}


class Network:
    def __init__(self, db: Session, inv: Investigation):
        self.inv = inv
        self.ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
        self.by_id = {e.id: e for e in self.ents}
        self.by_key = {e.key: e for e in self.ents}
        self.root = next((e for e in self.ents if e.is_root), None)
        self.adj: dict[str, list[tuple[str, Relation, bool]]] = {}
        for r in db.scalars(select(Relation).where(Relation.investigation_id == inv.id)):
            self.adj.setdefault(r.source_id, []).append((r.target_id, r, True))
            self.adj.setdefault(r.target_id, []).append((r.source_id, r, False))

    def path_from_root(self, target_id: str, max_len: int = 6) -> list[dict]:
        """Chemin le plus court (non orienté) entre la cible de l'investigation et une entité."""
        if not self.root or target_id not in self.by_id:
            return []
        prev: dict[str, tuple[str, Relation, bool] | None] = {self.root.id: None}
        q = deque([(self.root.id, 0)])
        while q:
            node, dist = q.popleft()
            if node == target_id:
                break
            if dist >= max_len:
                continue
            for nxt, rel, forward in self.adj.get(node, []):
                if nxt not in prev:
                    prev[nxt] = (node, rel, forward)
                    q.append((nxt, dist + 1))
        if target_id not in prev:
            return []
        steps, cur = [], target_id
        while prev[cur] is not None:
            node, rel, forward = prev[cur]
            src, dst = (node, cur) if forward else (cur, node)
            steps.append({"de": self.by_id[src].label, "lien": REL_LABEL.get(rel.kind, rel.kind) + (f" ({rel.role})" if rel.role else ""),
                          "vers": self.by_id[dst].label})
            cur = node
        return list(reversed(steps))

    def auditor_only(self, ent_id: str) -> bool:
        """Entité reliée au réseau uniquement en tant que commissaire aux comptes."""
        kinds = {rel.kind for _, rel, _ in self.adj.get(ent_id, [])}
        return bool(kinds) and kinds <= {"commissaire_aux_comptes"}

    def companies_by_siren(self) -> dict[str, Entity]:
        return {e.siren: e for e in self.ents if e.kind == "company" and e.siren}

    def persons_by_identity(self) -> dict[tuple[str, str], list[Entity]]:
        out: dict[tuple[str, str], list[Entity]] = {}
        for e in self.ents:
            if e.kind == "person":
                _, _, rest = e.key.partition(":")
                nom, prenom, _birth = (rest.split("|") + ["", "", ""])[:3]
                out.setdefault((nom, prenom), []).append(e)
        return out

    def addresses(self) -> dict[str, list[Entity]]:
        out: dict[str, list[Entity]] = {}
        for e in self.ents:
            siege = (e.data or {}).get("siege") or {}
            sig = address_signature(" ".join(str(x) for x in (siege.get("adresse"), siege.get("code_postal")) if x))
            if e.kind == "company" and len(sig) > 8:
                out.setdefault(sig, []).append(e)
        return out


def _ent(e: Entity, inv_id: str) -> dict:
    return {"id": e.id, "investigation_id": inv_id, "label": e.label, "kind": e.kind, "siren": e.siren, "depth": e.depth,
            "is_root": e.is_root, "risk_score": e.risk_score}


def compare(db: Session, a: Investigation, b: Investigation) -> dict:
    na, nb = Network(db, a), Network(db, b)
    companies = []
    ca, cb = na.companies_by_siren(), nb.companies_by_siren()
    for siren in sorted(set(ca) & set(cb), key=lambda s: (ca[s].depth + cb[s].depth, ca[s].label)):
        ea, eb = ca[siren], cb[siren]
        auditor = na.auditor_only(ea.id) or nb.auditor_only(eb.id)
        companies.append({"siren": siren, "label": ea.label, "a": _ent(ea, a.id), "b": _ent(eb, b.id),
                          "chemin_a": na.path_from_root(ea.id), "chemin_b": nb.path_from_root(eb.id),
                          "lien_faible": "commissaire aux comptes commun (lien professionnel courant)" if auditor else None})
    companies.sort(key=lambda c: bool(c["lien_faible"]))

    persons, homonyms = [], []
    pa, pb = na.persons_by_identity(), nb.persons_by_identity()
    for ident in sorted(set(pa) & set(pb)):
        for ea in pa[ident]:
            for eb in pb[ident]:
                ba, bb = ea.key.rsplit("|", 1)[-1], eb.key.rsplit("|", 1)[-1]
                item = {"label": ea.label, "naissance_a": ba, "naissance_b": bb, "a": _ent(ea, a.id), "b": _ent(eb, b.id),
                        "chemin_a": na.path_from_root(ea.id), "chemin_b": nb.path_from_root(eb.id)}
                if ba == bb and ba != "?":
                    persons.append({**item, "certitude": "forte"})
                elif "?" in (ba, bb):
                    homonyms.append({**item, "certitude": "homonymie possible"})
                # mois de naissance différents : deux personnes distinctes, ignorées

    addresses = []
    aa, ab = na.addresses(), nb.addresses()
    for sig in sorted(set(aa) & set(ab)):
        addresses.append({"adresse": ((aa[sig][0].data or {}).get("siege") or {}).get("adresse"),
                          "a": [_ent(e, a.id) for e in aa[sig][:10]], "b": [_ent(e, b.id) for e in ab[sig][:10]]})

    strong_companies = [c for c in companies if not c["lien_faible"]]
    score = 3 * len(persons) + 3 * len(strong_companies) + 0.5 * (len(companies) - len(strong_companies)) + 2 * len(addresses) + len(homonyms)
    if not (companies or persons or addresses or homonyms):
        verdict = "Aucun lien trouvé entre les deux réseaux dans les données collectées."
    else:
        parts = []
        if strong_companies:
            parts.append(f"{len(strong_companies)} société(s) commune(s)")
        if len(companies) > len(strong_companies):
            parts.append(f"{len(companies) - len(strong_companies)} commissaire(s) aux comptes commun(s) (lien faible)")
        if persons:
            parts.append(f"{len(persons)} personne(s) commune(s) (identité forte)")
        if addresses:
            parts.append(f"{len(addresses)} adresse(s) de siège commune(s)")
        if homonyms:
            parts.append(f"{len(homonyms)} homonyme(s) possible(s) à vérifier")
        verdict = "Liens trouvés : " + ", ".join(parts) + "."
    return {
        "a": {"id": a.id, "title": a.title, "root": na.root.label if na.root else None, "entites": len(na.ents)},
        "b": {"id": b.id, "title": b.title, "root": nb.root.label if nb.root else None, "entites": len(nb.ents)},
        "verdict": verdict, "score": score,
        "societes_communes": companies, "personnes_communes": persons, "homonymes_possibles": homonyms,
        "adresses_communes": addresses,
    }


# ------------------------------------------------------------------ superposition de 2 à 5 sociétés
MAX_TARGETS = 5
LEADS = ("dirigeant", "dirigeant_pm", "mandat_declare")


class Target(Network):
    """Réseau d'une cible, avec ce qu'il faut pour le superposer aux autres."""

    def place(self, e: Entity, **more) -> dict:
        """Place d'une entité dans ce réseau : son rôle direct auprès de la cible, sinon le chemin qui y mène."""
        direct = [rel for other, rel, forward in self.adj.get(e.id, []) if forward and self.root and other == self.root.id]
        return {**_ent(e, self.inv.id), "roles": [REL_LABEL.get(r.kind, r.kind).rsplit(" ", 1)[0] + (f" ({r.role})" if r.role else "") for r in direct][:4],
                "dirige_la_cible": any(r.kind in LEADS for r in direct), "chemin": self.path_from_root(e.id), **more}

    def auditors(self) -> dict[str, tuple[Entity, list[str]]]:
        """Commissaires aux comptes du réseau et sociétés qu'ils contrôlent."""
        out: dict[str, tuple[Entity, list[str]]] = {}
        for e in self.ents:
            audited = [self.by_id[o] for o, rel, forward in self.adj.get(e.id, []) if forward and rel.kind == "commissaire_aux_comptes"]
            if audited:
                key = e.siren or e.key
                out[key] = (e, sorted({c.label for c in audited}))
        return out


def _summary(db: Session, t: Target) -> dict:
    data = (t.root.data or {}) if t.root else {}
    ident, siege = data.get("identite") or {}, data.get("siege") or {}
    last = db.execute(select(Financial.fiscal_year_end, Financial.metrics).where(Financial.entity_id == t.root.id)
                      .order_by(Financial.fiscal_year_end.desc()).limit(1)).first() if t.root else None
    m = (last.metrics if last else None) or {}
    return {"id": t.inv.id, "title": t.inv.title, "label": t.root.label if t.root else t.inv.title, "siren": t.root.siren if t.root else None,
            "score": t.inv.risk_score, "entites": len(t.ents), "adresse": siege.get("adresse"), "creation": ident.get("date_creation"),
            "etat": ident.get("etat_administratif"), "activite": ident.get("activite_principale"),
            "exercice": last.fiscal_year_end if last else None, "chiffre_d_affaires": m.get("chiffre_d_affaires"), "resultat_net": m.get("resultat_net")}


def _people(nets: list[Target]) -> tuple[list[dict], list[dict]]:
    """Personnes communes (même mois de naissance) et homonymes que rien ne départage."""
    by_name: dict[tuple, dict[str, dict[str, Entity]]] = defaultdict(lambda: defaultdict(dict))
    for t in nets:
        for ident, ents in t.persons_by_identity().items():
            for e in ents:
                by_name[ident][e.key.rsplit("|", 1)[-1]].setdefault(t.inv.id, e)
    net = {t.inv.id: t for t in nets}
    sure, doubtful = [], []
    for ident in sorted(by_name):
        births = by_name[ident]
        for birth, where in sorted(births.items()):
            if birth != "?" and len(where) >= 2:
                sure.append({"label": next(iter(where.values())).label, "naissance": birth,
                             "presence": {i: net[i].place(e) for i, e in where.items()}})
        unknown = births.get("?") or {}
        others = [(i, b, e) for b, where in births.items() for i, e in where.items() if not (b == "?" and i in unknown)]
        if unknown and len({*unknown, *(i for i, _, _ in others)}) >= 2:
            places = {i: net[i].place(e, naissance="?") for i, e in unknown.items()}
            for i, b, e in others:
                places.setdefault(i, net[i].place(e, naissance=b))
            if len(places) >= 2:
                doubtful.append({"label": next(iter(unknown.values())).label, "presence": places})
    return sure, doubtful


def _flows(db: Session, nets: list[Target], shared: set[str]) -> tuple[list[dict], list[dict]]:
    """Flux entre les cibles, ou entre une cible et une entité commune, et acheteurs publics communs.
    Seuls des montants publiés (marchés) ou lus dans un acte apparaissent : les factures entre sociétés ne sont pas publiques."""
    from .graph_view import Builder

    roots = {t.root.siren: t for t in nets if t.root and t.root.siren}
    flows: dict[tuple, dict] = {}
    buyers: dict[str, dict] = {}
    for t in nets:
        b = Builder(db, t.inv)
        b.max_buyers = b.max_acts = 10_000
        b.load_sources()
        b.entities()
        b.markets()
        b.acts()

        def key(nid: str) -> str:
            e = t.by_id.get(nid)
            return (e.siren or e.key) if e else nid

        for x in b.edges.values():
            if x["famille"] != "flux":
                continue
            a, z = key(x["source"]), key(x["target"])
            if x["source"].startswith("marche:"):
                node = b.nodes[x["source"]]
                item = buyers.setdefault(node["siren"], {"siren": node["siren"], "label": node["label"].removeprefix("Marchés : "), "presence": {}})
                item["presence"].setdefault(t.inv.id, []).append({
                    "cle": z, "beneficiaire": b.nodes[x["target"]]["label"], "cible": bool(t.root and x["target"] == t.root.id), "role": x["role"],
                    "montant": x["montant"], "sources": x["sources"]})
            elif (a in roots and (z in roots or z in shared)) or (z in roots and a in shared):
                flows.setdefault((a, z, x["kind"], x["role"]), {
                    "de": b.nodes[x["source"]]["label"], "vers": b.nodes[x["target"]]["label"], "nature": x["role"], "montant": x["montant"],
                    "annee": x["debut"], "sources": x["sources"], "investigation_id": t.inv.id})
        # Contrats publics partagés : sous-traitance et groupement déclarés entre deux cibles
        decp = ((t.root.data or {}).get("decp") or {}) if t.root else {}
        for s in decp.get("sous_traitances") or []:
            other = roots.get(s.get("autre_siren"))
            if other and other is not t:
                sub = str(s.get("role") or "").startswith("sous")  # la cible est la sous-traitante : elle est payée par l'autre
                payer, paid = (other, t) if sub else (t, other)
                flows.setdefault((payer.root.siren, paid.root.siren, "sous_traitance", str(s.get("objet"))[:80], s.get("montant")), {
                    "de": payer.root.label, "vers": paid.root.label, "nature": f"Sous-traitance déclarée : {(s.get('objet') or 'objet non publié')[:140]}",
                    "montant": s.get("montant"), "annee": str(s.get("date") or "")[:4] or None, "sources": b.cited([decp.get("source_id")]), "investigation_id": t.inv.id})
        for m in decp.get("marches") or []:
            for c in m.get("cotitulaires") or []:
                other = roots.get(str(c)[:9])
                if other and other is not t:
                    pair = tuple(sorted((t.root.siren, other.root.siren)))
                    flows.setdefault((*pair, "groupement", m.get("id"), m.get("acheteur_siren")), {
                        "de": t.root.label, "vers": other.root.label, "nature": f"Marché remporté en groupement : {(m.get('objet') or 'objet non publié')[:140]}",
                        "montant": m.get("montant"), "annee": str(m.get("datenotification") or "")[:4] or None, "sources": b.cited([decp.get("source_id")]),
                        "investigation_id": t.inv.id})
    # Deux bénéficiaires différents : la même société vue dans deux réseaux est déjà comptée comme société commune
    common = [x for x in buyers.values() if len(x["presence"]) >= 2 and len({p["cle"] for ps in x["presence"].values() for p in ps}) >= 2]
    # d'abord les acheteurs que plusieurs cibles ont elles-mêmes
    common.sort(key=lambda x: (-sum(any(p["cible"] for p in ps) for ps in x["presence"].values()), -len(x["presence"]), x["label"]))
    return list(flows.values()), common


def compare_many(db: Session, invs: list[Investigation]) -> dict:
    """Superpose 2 à 5 dossiers : ce que plusieurs réseaux ont en commun, et la place que cela tient dans chacun."""
    nets = [Target(db, i) for i in invs]
    cacs: dict[str, dict] = {}
    for t in nets:
        for key, (e, audited) in t.auditors().items():
            cacs.setdefault(key, {})[t.inv.id] = t.place(e, controle=audited, controle_la_cible=bool(t.root and t.root.label in audited))
    cacs = {k: v for k, v in cacs.items() if len(v) >= 2}

    where: dict[str, dict[str, tuple[Target, Entity]]] = defaultdict(dict)
    for t in nets:
        for siren, e in t.companies_by_siren().items():
            where[siren][t.inv.id] = (t, e)
    companies = []
    for siren, found in where.items():
        # un cabinet qui n'est que commissaire aux comptes est présenté à part
        if len(found) < 2 or (siren in cacs and all(t.auditor_only(e.id) for t, e in found.values())):
            continue
        companies.append({"siren": siren, "label": next(iter(found.values()))[1].label, "est_une_cible": any(e.is_root for _, e in found.values()),
                          "presence": {i: t.place(e) for i, (t, e) in found.items()}})
    companies.sort(key=lambda c: (not c["est_une_cible"], -len(c["presence"]), min(p["depth"] for p in c["presence"].values()), c["label"]))

    persons, homonyms = _people(nets)
    audit_people = {next(iter(v.values()))["label"] for v in cacs.values()}
    persons = [p for p in persons if not (p["label"] in audit_people and not any(x["dirige_la_cible"] for x in p["presence"].values())
                                          and all(next(t for t in nets if t.inv.id == i).auditor_only(x["id"]) for i, x in p["presence"].items()))]
    persons.sort(key=lambda p: (-sum(x["dirige_la_cible"] for x in p["presence"].values()), -len(p["presence"]), p["label"]))

    spots: dict[str, dict[str, list[Entity]]] = defaultdict(dict)
    for t in nets:
        for sig, ents in t.addresses().items():
            spots[sig][t.inv.id] = ents
    addresses = []
    for found in spots.values():
        # la même société vue dans deux dossiers n'est pas une adresse partagée
        if len(found) < 2 or len({e.siren for ents in found.values() for e in ents}) < 2:
            continue
        first = next(iter(found.values()))[0]
        addresses.append({"adresse": ((first.data or {}).get("siege") or {}).get("adresse"), "cibles": sum(any(e.is_root for e in ents) for ents in found.values()),
                          "presence": {i: [_ent(e, i) for e in ents[:10]] for i, ents in found.items()}})
    addresses.sort(key=lambda a: (-a["cibles"], -len(a["presence"])))

    shared = {c["siren"] for c in companies} | {f"person:{n}|{p}|{x['naissance']}" for x in persons for n, p in [_name(x, nets)]}
    flows, buyers = _flows(db, nets, shared)

    matrix = []
    for i, a in enumerate(invs):
        for b in invs[i + 1:]:
            both = lambda items: sum(a.id in x["presence"] and b.id in x["presence"] for x in items)  # noqa: E731
            matrix.append({"a": a.id, "b": b.id, "personnes": both(persons), "societes": both(companies), "adresses": both(addresses),
                           "commissaires": both([{"presence": v} for v in cacs.values()]), "acheteurs": both(buyers)})
    counts = ((len(persons), "personne(s) commune(s)"), (len(companies), "société(s) commune(s)"), (len(addresses), "adresse(s) partagée(s)"),
              (len(cacs), "commissaire(s) aux comptes commun(s)"), (len(flows), "flux entre elles"), (len(buyers), "acheteur(s) public(s) commun(s)"),
              (len(homonyms), "homonyme(s) possible(s) à vérifier"))
    found = ", ".join(f"{n} {word}" for n, word in counts if n)
    return {"cibles": [_summary(db, t) for t in nets], "verdict": f"Points communs : {found}." if found else "Aucun point commun dans les données collectées.",
            "paires": matrix, "personnes_communes": persons, "societes_communes": companies, "adresses_communes": addresses,
            "commissaires_communs": [{"label": next(iter(v.values()))["label"], "presence": v} for v in cacs.values()],
            "flux": flows, "acheteurs_communs": buyers, "homonymes_possibles": homonyms}


def _name(person: dict, nets: list[Target]) -> tuple[str, str]:
    inv_id, place = next(iter(person["presence"].items()))
    e = next(t for t in nets if t.inv.id == inv_id).by_id[place["id"]]
    return tuple((e.key.partition(":")[2].split("|") + [""])[:2])
