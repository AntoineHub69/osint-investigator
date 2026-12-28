"""Données de l'onglet « Graphe » : l'écosystème de la cible, chaque lien avec sa nature, sa période, ses alertes et sa source.

Lecture seule, sans appel externe. S'ajoutent aux entités et relations du dossier :
- les adresses de siège communes, les actes lus qui citent une personne ou une société du réseau, les acheteurs publics ;
- les flux connus : marchés, sous-traitances déclarées, cessions de titres, loyers et conventions cités dans un acte ;
- les homonymes potentiels, les alertes qui relient deux entités, et les ponts avec les cibles des autres dossiers.

Un lien sans date publiée est seulement borné par la vie des sociétés qu'il relie (`date_connue` faux)."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Entity, Financial, Investigation, RedFlag, Relation, SourceRecord
from .act_links import fr, name_key
from .cross_rules import bridges, circle
from .global_index import World, company_key
from .network import graph_extras
from .normalize import split_prenoms
from .public_contracts import contracts_by_buyer
from .qualify import normalize

MAX_BUYERS = 30   # acheteurs publics affichés, les plus gros montants d'abord
MAX_ACTS = 60
FAMILY = {  # famille de lien, qui porte la couleur et le filtre
    "dirigeant": "mandat", "dirigeant_pm": "mandat", "ancien_dirigeant": "mandat", "mandat_declare": "mandat", "commissaire_aux_comptes": "mandat",
    "participation": "detention", "actionnaire": "detention", "ancien_actionnaire": "detention", "beneficiaire_effectif": "detention",
    "adresse_partagee": "adresse", "domiciliation": "adresse", "cite_acte": "acte",
}
COUNT_ONLY = {"MULTI_MANDATS"}  # l'alerte porte sur un nombre, pas sur chacun des liens comptés : seul le nœud est marqué
SEVERE = ("medium", "high", "critical")
YEAR = re.compile(r"\b(?:19|20)\d{2}\b")
PEOPLE_KEYS = ("personnes", "dirigeants", "dirigeants_communs", "personne", "dirigeant", "nom", "de", "vers", "associes", "elu")


def _year(v) -> int | None:
    m = YEAR.search(str(v or ""))
    return int(m.group()) if m else None


def _euros(v) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def _ident(e: Entity) -> dict:
    return (e.data or {}).get("identite") or {}


class Names:
    """Retrouve l'entité du dossier désignée par un SIREN ou un nom. Un nom porté par plusieurs entités ne désigne personne."""

    def __init__(self, ents: list[Entity]):
        self.siren = {e.siren: e.id for e in ents if e.siren}
        self.labels: dict[str, set] = defaultdict(set)
        self.people: dict[tuple, list[Entity]] = defaultdict(list)
        for e in ents:
            self.labels[self.words(e.label)].add(e.id)
            d = e.data or {}
            if e.kind == "person" and d.get("nom"):
                self.people[self.person(d["nom"], d.get("prenoms"))].append(e)

    @staticmethod
    def words(label: str | None) -> str:
        return " ".join(sorted(re.sub(r"\([^)]*\)", " ", name_key(label)).split()))

    @staticmethod
    def person(nom: str, prenoms: str | None) -> tuple[str, str]:
        return normalize(nom), (normalize(split_prenoms(prenoms)).split() or [""])[0]

    def by_label(self, label) -> str | None:
        hit = self.labels.get(self.words(label)) if isinstance(label, str) and label.strip() else None
        return next(iter(hit)) if hit and len(hit) == 1 else None

    def party(self, p: dict) -> str | None:
        """Partie lue dans un acte : personne (nom, prénom, naissance) ou société."""
        if p.get("siren") in self.siren:
            return self.siren[p["siren"]]
        if p.get("type") == "personne" and p.get("nom"):
            same = [e for e in self.people.get(self.person(p["nom"], p.get("prenoms")), ())
                    if not p.get("naissance") or not (e.data or {}).get("date_de_naissance") or e.data["date_de_naissance"][:7] == p["naissance"][:7]]
            return same[0].id if len(same) == 1 else None
        return self.by_label(p.get("label") or p.get("nom"))


class Builder:
    max_buyers, max_acts = MAX_BUYERS, MAX_ACTS

    def __init__(self, db: Session, inv: Investigation):
        self.db, self.inv = db, inv
        self.ents = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
        self.rels = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
        self.flags = list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv.id)))
        self.by_id = {e.id: e for e in self.ents}
        self.root = next((e for e in self.ents if e.is_root), None)
        self.names = Names(self.ents)
        self.nodes: dict[str, dict] = {}
        self.edges: dict[str, dict] = {}
        self.sources: dict[str, dict] = {}
        self.cut: list[str] = []

    # --- sources
    def load_sources(self) -> None:
        ids = {i for r in self.rels for i in (r.source_ids or [])[:3]} | {i for e in self.ents for i in (e.source_ids or [])[:1]}
        ids |= {((e.data or {}).get("decp") or {}).get("source_id") for e in self.ents}
        ids = sorted(i for i in ids if i)
        for k in range(0, len(ids), 400):
            for s in self.db.execute(select(SourceRecord.id, SourceRecord.source_name, SourceRecord.public_url, SourceRecord.url,
                                            SourceRecord.fetched_at, SourceRecord.sha256).where(SourceRecord.id.in_(ids[k:k + 400]))):
                self.sources[s.id] = {"nom": s.source_name, "url": s.public_url or s.url, "sha256": s.sha256,
                                      "consulte_le": s.fetched_at.isoformat() if s.fetched_at else None}

    def cited(self, ids) -> list[dict]:
        return [self.sources[i] for i in (ids or [])[:3] if i in self.sources]

    # --- construction
    def edge(self, a: str, b: str, kind: str, family: str, role: str, sources: list[dict], start=None, end=None, dated=False, **more) -> dict | None:
        if a == b or a not in self.nodes or b not in self.nodes:
            return None
        key = more.pop("key", None) or f"{kind}:{a}:{b}:{role[:60]}"
        e = self.edges.setdefault(key, {"id": key, "source": a, "target": b, "kind": kind, "famille": family, "role": role, "sources": sources,
                                        "debut": start, "fin": end, "date_connue": dated, "alertes": [], "gravite": None, **more})
        return e

    def life(self, *ids: str) -> tuple[int | None, int | None]:
        """Période où toutes ces sociétés ont existé."""
        idents = [_ident(self.by_id[i]) for i in ids if i in self.by_id]
        starts = [y for y in (_year(d.get("date_creation")) for d in idents) if y]
        ends = [y for y in (_year(d.get("date_fermeture")) for d in idents) if y]
        return max(starts, default=None), min(ends, default=None)

    def entities(self) -> None:
        turnover: dict[str, tuple] = {}
        for eid, end, metrics in self.db.execute(select(Financial.entity_id, Financial.fiscal_year_end, Financial.metrics)
                                                 .where(Financial.investigation_id == self.inv.id).order_by(Financial.fiscal_year_end)):
            ca = (metrics or {}).get("chiffre_d_affaires")
            if isinstance(ca, (int, float)):
                turnover[eid] = (ca, end.isoformat())
        holdings = {r.source_id for r in self.rels if r.kind in ("dirigeant_pm", "participation")}
        for e in self.ents:
            ca = turnover.get(e.id, (None, None))
            self.nodes[e.id] = {
                "id": e.id, "kind": e.kind, "label": e.label, "siren": e.siren, "is_root": bool(e.is_root), "score": e.risk_score or 0, "ca": ca[0], "ca_exercice": ca[1],
                "subtype": "holding" if e.kind == "company" and e.id in holdings else e.kind, "fermee": _ident(e).get("etat_administratif") == "C",
                "alertes": [], "gravite": None}

    def relations(self) -> None:
        for r in self.rels:
            data = r.data or {}
            first, last = _year(data.get("premiere_mention")), _year(data.get("derniere_mention"))
            by_name = "par le nom" in (r.role or "")
            start, end = (first, last) if first else self.life(r.source_id, r.target_id)
            pct = data.get("pourcentage")
            self.edge(r.source_id, r.target_id, r.kind, FAMILY.get(r.kind, "mandat"), r.role or "", self.cited(r.source_ids), start, end, bool(first),
                      key=r.id, pourcentage=pct if isinstance(pct, (int, float)) else None, incertain=by_name)

    def addresses(self) -> dict:
        extras = graph_extras(self.ents, self.rels)
        for n in extras["nodes"]:
            self.nodes[n["id"]] = {"id": n["id"], "kind": "address", "subtype": n["subtype"], "label": n["label"], "nombre": n["nombre"],
                                   "score": 0, "ca": None, "alertes": [], "gravite": None}
        for x in extras["edges"]:
            start, end = self.life(x["source"])
            self.edge(x["source"], x["target"], "domiciliation", "adresse", "Siège social", self.cited(self.by_id[x["source"]].source_ids), start, end, key=x["id"])
        return extras

    def markets(self) -> None:
        """Un nœud par acheteur public : deux sociétés du réseau payées par le même acheteur se rejoignent."""
        totals: dict[str, float] = defaultdict(float)
        won: dict[tuple, list] = defaultdict(list)
        subs: dict[tuple, list] = defaultdict(list)
        names: dict[str, str] = {}
        known = ((self.root.data or {}).get("commande_publique") or {}).get("acheteurs") or {} if self.root else {}
        kinds: dict[str, set] = defaultdict(set)
        for r in self.rels:
            kinds[r.source_id].add(r.kind)
            kinds[r.target_id].add(r.kind)
        for c in self.ents:
            if not c.is_root and kinds[c.id] == {"commissaire_aux_comptes"} and any(r.source_id == c.id for r in self.rels):
                continue  # les clients publics d'un cabinet d'audit ne disent rien des sociétés qu'il contrôle
            d = (c.data or {}).get("decp") or {}
            for buyer, ms in contracts_by_buyer(c).items():
                won[(c.id, buyer)] = ms
                totals[buyer] += sum(m.get("montant") or 0 for m in ms)
                names.setdefault(buyer, next((m["acheteur_nom"] for m in ms if m.get("acheteur_nom")), "") or "")
            for s in d.get("sous_traitances") or []:
                if s.get("acheteur_siren"):
                    subs[(c.id, s["acheteur_siren"])].append(s)
                    totals[s["acheteur_siren"]] += s.get("montant") or 0
                    names[s["acheteur_siren"]] = names.get(s["acheteur_siren"]) or s.get("acheteur_nom") or ""
        # Un acheteur lié à plusieurs sociétés du réseau passe avant les plus gros montants
        shared: dict[str, set] = defaultdict(set)
        for cid, buyer in (*won, *subs):
            shared[buyer].add(cid)
        keep = sorted(totals, key=lambda b: (-len(shared[b]), -totals[b], b))
        if len(keep) > self.max_buyers:
            self.cut.append(f"{len(keep) - self.max_buyers} acheteurs publics aux montants plus faibles ne sont pas affichés")
        keep = set(keep[:self.max_buyers])
        for b in keep:
            label = (known.get(b) or {}).get("nom") or names.get(b) or f"Acheteur public {b}"
            self.nodes[f"marche:{b}"] = {"id": f"marche:{b}", "kind": "market", "subtype": "market", "label": f"Marchés : {label}", "siren": b, "score": 0,
                                         "ca": totals[b] or None, "alertes": [], "gravite": None}
        for rows, kind, word in ((won, "marche", "marché(s) attribué(s)"), (subs, "sous_traitance", "sous-traitance(s) déclarée(s)")):
            for (cid, b), ms in rows.items():
                if b not in keep:
                    continue
                total = sum(m.get("montant") or 0 for m in ms)
                years = sorted(y for y in (_year(m.get("datenotification") or m.get("date")) for m in ms) if y)
                ends = [y + int((m.get("dureemois") or 0) // 12) for m in ms if (y := _year(m.get("datenotification") or m.get("date")))]
                self.edge(f"marche:{b}", cid, kind, "flux", f"{len(ms)} {word}" + (f", {_euros(total)}" if total else ""),
                          self.cited([((self.by_id[cid].data or {}).get("decp") or {}).get("source_id")]),
                          years[0] if years else None, max(ends) if ends else None, bool(years), key=f"{kind}:{b}:{cid}", montant=total or None,
                          lignes=[f"{fr(m.get('datenotification') or m.get('date'))} : {(m.get('objet') or 'objet non publié')[:140]}"
                                  + (f", {_euros(m['montant'])}" if m.get("montant") else "") for m in ms[:6]])

    def acts(self) -> None:
        """Actes lus. Seuls les faits lus nettement créent un lien ; chacun garde sa page et son extrait."""
        lectures = ((self.root.data or {}).get("lecture_actes") or {}).get("societes") or [] if self.root else []
        shown = 0
        for s in lectures:
            owner = self.names.siren.get(s.get("siren")) or s.get("entity_id")
            if owner not in self.nodes:
                continue
            for d in s.get("documents") or []:
                f = d.get("faits") or {}
                hits: dict[str, tuple] = {}
                flows = []

                def cite(p: dict, word: str, fact: dict):
                    who = p.get("entity_id") if p.get("entity_id") in self.nodes else self.names.party(p)
                    if who and who != owner and fact.get("statut") == "lu":
                        hits.setdefault(who, (word, fact))
                    return who

                for t in f.get("repartitions") or []:
                    for a in t.get("associes") or []:
                        cite(a, "associé cité", a)
                for a in f.get("associes_presents") or []:
                    cite(a, "associé présent", a)
                for m in f.get("mandats") or []:
                    cite(m.get("qui") or {}, m.get("fonction") or "mandat cité", m)
                for c in f.get("societes_citees") or []:
                    cite({"siren": c.get("siren"), "label": c.get("nom")}, c.get("role") or "société citée", c)
                for x in f.get("filiales") or []:
                    cite({"label": x.get("nom"), "entity_id": x.get("entity_id")}, "filiale citée", x)
                for c in f.get("cessions") or []:
                    a, b = cite(c.get("cedant") or {}, "cédant", c), cite(c.get("cessionnaire") or {}, "cessionnaire", c)
                    if a and b and c.get("statut") == "lu":
                        # l'argent va de l'acquéreur au vendeur
                        flows.append((b, a, "cession", f"Prix de {c['nombre']} {c['nature']}(s) cédée(s)" + (f" : {_euros(c['prix'])}" if c.get("prix") is not None else ", prix non lu"),
                                      c.get("prix"), c.get("date"), c))
                for m in f.get("mentions") or []:
                    if m.get("code") not in ("loyer", "convention") or m.get("statut") != "lu":
                        continue
                    text = f" {name_key(m.get('extrait'))} "
                    for other in self.ents:
                        k = name_key(other.label)
                        if other.kind == "company" and other.id != owner and len(k) >= 4 and f" {k} " in text:
                            hits.setdefault(other.id, (m["libelle"].lower(), m))
                            flows.append((owner, other.id, m["code"], f"{m['libelle']} (sens du paiement à vérifier)", None, None, m))
                if not hits and not flows:
                    continue
                if shown >= self.max_acts:
                    self.cut.append(f"Seuls {self.max_acts} actes sont affichés")
                    return
                shown += 1
                nid, y = f"acte:{d.get('document_id') or shown}", _year(d.get("exercice") or d.get("date_document"))
                self.nodes[nid] = {"id": nid, "kind": "act", "subtype": "act", "label": f"{d.get('document') or 'Acte'} ({fr(d.get('date_document'))})", "score": 0,
                                   "ca": None, "alertes": [], "gravite": None, "pdf": d.get("pdf")}

                def src(fact: dict) -> list[dict]:
                    page = fact.get("page")
                    return [{"nom": d.get("document") or "Acte INPI", "pdf": d["pdf"] + (f"#page={page}" if page else ""), "page": page, "extrait": fact.get("extrait"),
                             "url": None, "consulte_le": None}] if d.get("pdf") else []

                self.edge(nid, owner, "depot", "acte", "Acte déposé par la société", src({}), y, None, bool(y))
                for who, (word, fact) in hits.items():
                    self.edge(nid, who, "cite_dans", "acte", word[:1].upper() + word[1:], src(fact), y, None, bool(y))
                for a, b, kind, role, amount, when, fact in flows:
                    at = _year(when) or y
                    self.edge(a, b, kind, "flux", role, src(fact), at, at, bool(at), montant=amount)

    def namesakes(self) -> None:
        """Même nom et même premier prénom, sans que les dates de naissance permettent de trancher."""
        for same in self.names.people.values():
            for i, a in enumerate(same[:8]):
                for b in same[i + 1:8]:
                    x, y = ((e.data or {}).get("date_de_naissance") for e in (a, b))
                    if x and y and x[:7] != y[:7]:
                        continue  # deux personnes distinctes, c'est établi
                    self.edge(a.id, b.id, "homonyme", "homonyme", "Homonyme potentiel : même nom, naissance non publiée pour l'un des deux",
                              self.cited([*(a.source_ids or [])[:1], *(b.source_ids or [])[:1]]), incertain=True)

    # --- autres dossiers
    def other_dossiers(self) -> int:
        w = World(self.db, self.inv)
        if w.root is None:
            return 0
        ids = {(company_key(e.siren) if e.kind == "company" and e.siren else e.key[:300]): e.id for e in self.ents}
        w.expand({w.root})
        w.expand({k.source for k in w.controllers(w.root, former=True)} | {k.target for k in w.controlled(w.root)})
        found = bridges(w, circle(w, w.root))[:20]
        for b in found:
            for key in {b["cible_cle"], *(x for k in b["chemin"] for x in (k.source, k.target))}:
                target = key == b["cible_cle"]
                nid = ids.setdefault(key, f"index:{key}")
                if nid not in self.nodes:
                    self.nodes[nid] = {"id": nid, "kind": key.split(":", 1)[0], "subtype": "autre_dossier", "label": w.label(key), "siren": key[8:] if key.startswith("company:") else None,
                                       "score": 0, "ca": None, "alertes": [], "gravite": None}
                if target:
                    self.nodes[nid].update(dossier=b["dossier"], subtype="autre_cible")
            for k in b["chemin"]:
                a, z = ids[k.source], ids[k.target]
                if any({x["source"], x["target"]} == {a, z} and x["kind"] == k.kind for x in self.edges.values()):
                    continue
                self.edge(a, z, k.kind, FAMILY.get(k.kind, "mandat"), k.role, [{
                    "nom": k.document or "Autre dossier", "url": k.url, "consulte_le": k.at.isoformat() if k.at else None}], key=f"index:{k.kind}:{a}:{z}",
                    pourcentage=k.pct, dossier=k.inv if k.inv != self.inv.id else None, incertain=k.by_name)
        scores = {i: v for i, v in self.db.execute(select(Investigation.id, Investigation.risk_score).where(Investigation.id.in_([b["dossier"] for b in found])))}
        for n in self.nodes.values():
            if scores.get(n.get("dossier")) is not None:
                n["score"] = scores[n["dossier"]]
        return len(found)

    # --- alertes
    def alerts(self) -> list[dict]:
        """Chaque alerte colore les liens qu'elle vise. Si elle rapproche deux entités sans lien connu, elle devient un lien."""
        rank = {s: i for i, s in enumerate(("info", "low", *SEVERE))}
        pairs: dict[frozenset, list[dict]] = defaultdict(list)
        for x in self.edges.values():
            pairs[frozenset((x["source"], x["target"]))].append(x)

        def mark(item: dict, f: RedFlag):
            if f.id not in item["alertes"]:
                item["alertes"].append(f.id)
            if item["gravite"] is None or rank.get(f.severity, 0) > rank[item["gravite"]]:
                item["gravite"] = f.severity

        for f in self.flags:
            here = f.entity_id if f.entity_id in self.nodes else self.root.id if self.root else None
            if here is None:
                continue
            mark(self.nodes[here], f)
            if f.severity == "info" or f.code in COUNT_ONLY:
                continue
            address = f.code.startswith("ADRESSE_")  # elle ne met pas en cause le mandat du dirigeant commun
            for other in self.involved(f, here):
                known = pairs[frozenset((here, other))]
                direct = [x for x in known if x["famille"] not in ("acte", "homonyme") and (not address or x["famille"] == "adresse")]
                if address and not direct:
                    continue
                if not direct:
                    x = self.edge(here, other, "alerte", "alerte", f.title, [], key=f"alerte:{f.id}:{other}")
                    if x is None:
                        continue
                    known.append(x)
                    direct = [x]
                for x in direct:
                    mark(x, f)
        used = {i for n in self.nodes.values() for i in n["alertes"]}
        return [{"id": f.id, "title": f.title, "severity": f.severity, "code": f.code, "entity_id": f.entity_id,
                 "a_preuve": bool(f.evidence or f.source_ids)} for f in self.flags if f.id in used]

    def involved(self, f: RedFlag, here: str) -> list[str]:
        """Entités du graphe nommées par les justificatifs d'une alerte."""
        out: dict[str, None] = {}

        def walk(v, key="", depth=0):
            if depth > 4:
                return
            if isinstance(v, dict):
                for k, x in v.items():
                    walk(x, k, depth + 1)
            elif isinstance(v, list):
                for x in v[:40]:
                    walk(x, key, depth + 1)
            elif isinstance(v, str):
                hit = None
                if "siren" in key and re.fullmatch(r"\d{9}", v):
                    hit = self.names.siren.get(v) or (f"marche:{v}" if f"marche:{v}" in self.nodes else None)
                elif key == "dossier_lie":
                    hit = next((n["id"] for n in self.nodes.values() if n.get("dossier") == v), None)
                elif key in PEOPLE_KEYS or key.startswith("societe"):
                    hit = self.names.by_label(v)
                if hit and hit != here:
                    out.setdefault(hit)

        walk(f.evidence or [])
        return list(out)[:25]

    def build(self) -> dict:
        self.load_sources()
        self.entities()
        self.relations()
        self.addresses()
        self.markets()
        self.acts()
        self.namesakes()
        others = self.other_dossiers() if self.inv.status == "done" else 0
        flags = self.alerts()
        years = sorted({y for x in self.edges.values() if x["date_connue"] for y in (x["debut"], x["fin"]) if y and y <= date.today().year})
        return {"racine": self.root.id if self.root else None, "nodes": list(self.nodes.values()), "edges": list(self.edges.values()), "alertes": flags,
                "annees": [years[0], date.today().year] if years else None, "autres_dossiers": others, "limites": self.cut}


def explore(db: Session, inv: Investigation) -> dict:
    return Builder(db, inv).build()
