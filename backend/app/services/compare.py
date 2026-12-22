"""Comparaison de deux investigations : liens cachés entre deux réseaux.

Points communs recherchés :
- sociétés communes (même SIREN) ;
- personnes communes : même nom, même premier prénom et même mois de naissance (identité forte) ;
  mêmes nom et prénom avec une date manquante d'un côté : « homonymie possible », à vérifier ;
- adresses de siège identiques (adresse normalisée).
Pour chaque point commun, le chemin le plus court qui le relie à l'entreprise cible de chaque
investigation est reconstitué : c'est la « passerelle » entre les deux réseaux."""
from __future__ import annotations

from collections import deque

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Entity, Investigation, Relation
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
