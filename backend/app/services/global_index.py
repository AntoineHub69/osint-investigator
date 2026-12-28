"""Index global persistant : qui est lié à qui, tous dossiers confondus.

Chaque dossier y dépose ses sociétés, ses personnes, les adresses de siège et tous ses liens (mandats, capital, bénéficiaires
effectifs, commissaires aux comptes). Les clés sont communes : un SIREN, un état civil avec mois de naissance, une adresse
normalisée. Deux dossiers qui portent la même clé parlent donc de la même société ou de la même personne.

Une personne sans mois de naissance publié n'est jamais rapprochée d'un dossier à l'autre : ce serait mélanger des homonymes.

Les actes lus sont indexés à part (act_index) et ajoutés à la lecture, avec la même exigence d'identité."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import delete, insert, or_, select
from sqlalchemy.orm import Session

from ..models import ActCitation, Entity, Event, IndexLink, IndexNode, Investigation, Relation, SourceRecord
from .act_index import person_name_key
from .normalize import address_signature, company_key, is_masked
from .qualify import normalize

MANDATE = ("dirigeant", "dirigeant_pm")
CAPITAL = ("actionnaire", "participation", "beneficiaire_effectif")
FORMER = ("ancien_dirigeant", "ancien_actionnaire")
CHUNK = 400          # clés par requête
MAX_LINKS = 6000     # liens d'autres dossiers chargés au plus : mémoire limitée
HUB = 40             # au-delà, une adresse ou une société relie tout le monde (domiciliation, réseau national)


def is_cac(role: str | None) -> bool:
    return "commissaire aux comptes" in normalize(role)


def identified(key: str) -> bool:
    """Clé valable d'un dossier à l'autre : SIREN, adresse, ou état civil avec mois de naissance."""
    return not (key.startswith("person:") and key.endswith("|?"))


def identity(data: dict | None) -> dict:
    data = data or {}
    return data.get("identite") or data.get("profil_mandat") or {}


def seat_of(data: dict | None) -> str | None:
    data = data or {}
    seat = (data.get("siege") or {}).get("adresse") or (data.get("profil_mandat") or {}).get("siege_adresse")
    return None if is_masked(seat) else seat


def address_key(address: str | None) -> str | None:
    """Clé d'une adresse précise (numéro, voie, code postal). Une commune seule ne rapproche personne."""
    sig = address_signature(address)
    words = sig.split()
    precise = bool(words) and words[0].isdigit() and len(words[0]) <= 4 and any(len(w) == 5 and w.isdigit() for w in words[1:])
    return f"address:{sig}"[:300] if precise else None


# ------------------------------------------------------------------ écriture
def index_dossier(db: Session, inv: Investigation, entities: list[Entity], relations: list[Relation], events: list[Event]) -> int:
    """Remplace ce que l'index sait de ce dossier."""
    remove(db, inv.id)
    first_proc: dict[str, str] = {}
    for ev in events:
        if ev.category == "bodacc_collective" and ev.date and ev.entity_id:
            first_proc[ev.entity_id] = min(first_proc.get(ev.entity_id, "9999"), ev.date.isoformat())
    wanted = {r.source_ids[0] for r in relations if r.source_ids} | {e.source_ids[0] for e in entities if e.source_ids}
    sources: dict[str, tuple] = {}
    ids = sorted(wanted)
    for i in range(0, len(ids), CHUNK):
        for sid, public, url, at in db.execute(select(SourceRecord.id, SourceRecord.public_url, SourceRecord.url, SourceRecord.fetched_at)
                                               .where(SourceRecord.id.in_(ids[i:i + CHUNK]))):
            sources[sid] = (public or url, at)

    def proof(source_ids) -> dict:
        url, at = sources.get((source_ids or [None])[0], (None, None))
        return {"url": url, "fetched_at": at}

    nodes, links, by_id = {}, [], {}
    for e in entities:
        if e.kind not in ("company", "person"):
            continue
        key = company_key(e.siren) if e.kind == "company" and e.siren else e.key[:300]
        by_id[e.id] = key
        ident = identity(e.data)
        data = {k: v for k, v in {
            "naf": ident.get("activite_principale"), "nj": ident.get("nature_juridique"), "creation": ident.get("date_creation"),
            "fermeture": ident.get("date_fermeture"), "etat": ident.get("etat_administratif"), "procedure": first_proc.get(e.id),
            "adresse": seat_of(e.data)}.items() if v} if e.kind == "company" else {
            k: v for k, v in ((k, (e.data or {}).get(k)) for k in ("nom", "prenoms")) if v}
        nodes[key] = {"investigation_id": inv.id, "key": key, "kind": e.kind, "label": e.label[:300], "siren": e.siren,
                      "is_root": bool(e.is_root), "data": data}
        if e.kind == "company" and (adr := address_key(seat_of(e.data))):
            nodes.setdefault(adr, {"investigation_id": inv.id, "key": adr, "kind": "address", "label": seat_of(e.data)[:300], "siren": None,
                                   "is_root": False, "data": {}})
            links.append({"investigation_id": inv.id, "source_key": key, "target_key": adr, "kind": "siege", "role": "Siège social",
                          "pourcentage": None, **proof(e.source_ids)})
    for r in relations:
        a, b = by_id.get(r.source_id), by_id.get(r.target_id)
        if a and b and a != b and r.kind != "adresse_partagee":  # l'adresse commune est déjà portée par les deux sièges
            pct = (r.data or {}).get("pourcentage")
            links.append({"investigation_id": inv.id, "source_key": a, "target_key": b, "kind": r.kind, "role": (r.role or "")[:200],
                          "pourcentage": pct if isinstance(pct, (int, float)) else None, **proof(r.source_ids)})
    if nodes:
        db.execute(insert(IndexNode), list(nodes.values()))
    if links:
        db.execute(insert(IndexLink), links)
    return len(links)


def remove(db: Session, inv_id: str) -> None:
    db.execute(delete(IndexNode).where(IndexNode.investigation_id == inv_id))
    db.execute(delete(IndexLink).where(IndexLink.investigation_id == inv_id))


def backfill(db: Session) -> int:
    """Indexe les dossiers terminés avant l'introduction de l'index."""
    ids = list(db.scalars(select(Investigation.id).where(
        Investigation.status == "done", Investigation.id.not_in(select(IndexNode.investigation_id)))))
    for inv_id in ids:
        def rows(model):
            return list(db.scalars(select(model).where(model.investigation_id == inv_id)))

        index_dossier(db, db.get(Investigation, inv_id), rows(Entity), rows(Relation), rows(Event))
        db.commit()
        db.expunge_all()  # mémoire limitée : un dossier à la fois
    return len(ids)


# ------------------------------------------------------------------ lecture
@dataclass(slots=True)
class Node:
    key: str
    kind: str
    label: str
    siren: str | None = None
    data: dict = field(default_factory=dict)


@dataclass(slots=True)
class Link:
    source: str
    target: str
    kind: str
    role: str
    pct: float | None
    url: str | None
    at: datetime | None
    inv: str | None        # dossier qui l'établit ; None pour un acte de l'index des actes
    document: str | None = None

    @property
    def by_name(self) -> bool:
        """Société rapprochée par sa seule dénomination dans un acte."""
        return "par le nom" in self.role


class World:
    """Voisinage d'un dossier dans l'index global : ses propres liens, puis ceux que les autres dossiers et les actes y ajoutent."""

    def __init__(self, db: Session, inv: Investigation):
        self.db, self.inv = db, inv
        self.nodes: dict[str, Node] = {}
        self.out: dict[str, list[Link]] = defaultdict(list)
        self.into: dict[str, list[Link]] = defaultdict(list)
        self._seen: dict[tuple, Link] = {}
        self._asked: set[str] = set()
        self._asked_control: set[str] = set()
        self.foreign = 0
        self.own: set[str] = set()
        self.root: str | None = None
        for n in db.scalars(select(IndexNode).where(IndexNode.investigation_id == inv.id)):
            self._node(n)
            self.own.add(n.key)
            if n.is_root:
                self.root = n.key
        for k in db.scalars(select(IndexLink).where(IndexLink.investigation_id == inv.id)):
            self._link(self._from_row(k))

    # --- construction
    def _node(self, n: IndexNode) -> None:
        prev = self.nodes.get(n.key)
        if prev is None:
            self.nodes[n.key] = Node(n.key, n.kind, n.label, n.siren, dict(n.data or {}))
        else:
            prev.data = {**(n.data or {}), **prev.data}

    @staticmethod
    def _from_row(k: IndexLink) -> Link:
        return Link(k.source_key, k.target_key, k.kind, k.role, k.pourcentage, k.url, k.fetched_at, k.investigation_id)

    def _link(self, k: Link) -> None:
        sig = (k.source, k.target, k.kind)
        prev = self._seen.get(sig)
        if prev is not None:  # même lien déjà connu : le dossier courant prime, un pourcentage complète
            prev.pct = prev.pct if prev.pct is not None else k.pct
            return
        self._seen[sig] = k
        self.out[k.source].append(k)
        self.into[k.target].append(k)

    def expand(self, keys, control_only: bool = False) -> set[str]:
        """Ajoute les liens connus ailleurs pour ces clés. Retourne les clés nouvelles."""
        asked = self._asked_control if control_only else self._asked
        todo = sorted(k for k in set(keys) if identified(k) and k not in asked and k not in self._asked)
        asked.update(todo)
        before, new = set(self.nodes), set()
        for i in range(0, len(todo), CHUNK):
            part = todo[i:i + CHUNK]
            cond = or_(IndexLink.source_key.in_(part), IndexLink.target_key.in_(part))
            q = select(IndexLink).join(Investigation, Investigation.id == IndexLink.investigation_id).where(
                cond, IndexLink.investigation_id != self.inv.id, Investigation.status == "done")
            if control_only:
                q = q.where(IndexLink.kind.in_((*CAPITAL, "dirigeant_pm")))
            for k in self.db.scalars(q.order_by(IndexLink.id.desc()).limit(max(0, MAX_LINKS - self.foreign))):
                self.foreign += 1
                self._link(self._from_row(k))
                new |= {k.source_key, k.target_key}
            self._acts(part, new)
        self._load_nodes(new - before)
        return new - before

    def _load_nodes(self, keys: set[str]) -> None:
        todo = sorted(k for k in keys if k not in self.nodes)
        for i in range(0, len(todo), CHUNK):
            for n in self.db.scalars(select(IndexNode).where(IndexNode.key.in_(todo[i:i + CHUNK])).order_by(IndexNode.id.desc())):
                self._node(n)

    def _acts(self, keys: list[str], new: set[str]) -> None:
        """Associés lus dans des actes d'autres dossiers : société par SIREN, personne par nom et mois de naissance."""
        sirens = [k[8:] for k in keys if k.startswith("company:")]
        people = {}
        for k in keys:
            if k.startswith("person:"):
                d = self.nodes[k].data if k in self.nodes else {}
                nom, prenom, birth = (k[7:].split("|") + ["", ""])[:3]
                people[(person_name_key(d.get("nom") or nom, d.get("prenoms") or prenom), birth)] = k
        cond = or_(ActCitation.owner_siren.in_(sirens), ActCitation.siren.in_(sirens), ActCitation.name_key.in_({n for n, _ in people}))
        rows = self.db.scalars(select(ActCitation).where(
            cond, ActCitation.statut == "lu", or_(ActCitation.role.like("associé%"), ActCitation.role.like("filiale%"))).limit(1000))
        for c in rows:
            if not c.owner_siren:
                continue
            if c.type == "societe":
                other = company_key(c.siren) if c.siren else None
            else:
                other = people.get((c.name_key, c.naissance or "")) if c.naissance else None
            if not other:
                continue
            owner = company_key(c.owner_siren)
            a, b, kind = (owner, other, "participation") if c.role.startswith("filiale") else (other, owner, "actionnaire")
            self.nodes.setdefault(owner, Node(owner, "company", c.owner_label, c.owner_siren))
            self.nodes.setdefault(other, Node(other, "company" if c.siren else "person", c.label, c.siren))
            self._link(Link(a, b, kind, c.role, percent(c.role), c.doc_url, None, None, f"{c.doc_title} ({c.doc_date or 'sans date'})"))
            new |= {owner, other}

    # --- questions
    def label(self, key: str) -> str:
        n = self.nodes.get(key)
        return n.label if n else key.split(":", 1)[-1]

    def data(self, key: str) -> dict:
        n = self.nodes.get(key)
        return n.data if n else {}

    def controllers(self, key: str, former: bool = False) -> list[Link]:
        """Ceux qui dirigent ou détiennent cette société (commissaires aux comptes exclus)."""
        kinds = (*MANDATE, *CAPITAL, *(FORMER if former else ()))
        return [k for k in self.into.get(key, ()) if k.kind in kinds and not is_cac(k.role)]

    def controlled(self, key: str, former: bool = False) -> list[Link]:
        kinds = (*MANDATE, *CAPITAL, *(FORMER if former else ()))
        return [k for k in self.out.get(key, ()) if k.kind in kinds and not is_cac(k.role)]

    def at_address(self, address: str) -> list[str]:
        return [k.source for k in self.into.get(address, ()) if k.kind == "siege"]

    def address(self, key: str) -> str | None:
        return next((k.target for k in self.out.get(key, ()) if k.kind == "siege"), None)

    def proof(self, k: Link) -> dict:
        """Justificatif d'un lien : ce qu'il dit, d'où il vient."""
        out = {"de": self.label(k.source), "vers": self.label(k.target), "lien": k.role or k.kind}
        if k.pct is not None:
            out["pourcentage"] = k.pct
        if k.document:
            out["document"] = k.document
        if k.url:
            out["source"] = k.url
        if k.at:
            out["consulte_le"] = k.at.date().isoformat()
        if k.inv and k.inv != self.inv.id:
            out["dossier"] = k.inv
        return out


def percent(text: str) -> float | None:
    import re

    m = re.search(r"\((\d+(?:[.,]\d+)?) %\)", text or "")
    return float(m.group(1).replace(",", ".")) if m else None
