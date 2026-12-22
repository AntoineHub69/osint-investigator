"""Synthèse des faits lus dans les actes d'une société, et liens qu'ils créent dans la cartographie.

Seuls les faits au statut « lu » créent un lien. Une société citée par son SIREN est rattachée avec certitude ; citée
par son nom seul, elle ne l'est que si une seule société du registre porte exactement ce nom, et le lien le précise."""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from sqlalchemy import select

from ..connectors import registry
from ..connectors.bodacc import to_date
from ..models import Entity, Event, Relation
from .act_facts import key_of
from .normalize import company_key, person_key, person_label, split_prenoms
from .qualify import normalize

FORM_WORDS = re.compile(r"\b(sas|sasu|sarl|eurl|sa|sci|snc|sc|societe|ste)\b")
FACT_KEYS = ("repartitions", "associes_presents", "cessions", "mandats", "autres_mandats", "societes_citees", "filiales", "mentions",
             "durees_mandats", "apports_nature", "commissaire_apports")


def name_key(name: str | None) -> str:
    return re.sub(r"\s+", " ", FORM_WORDS.sub(" ", normalize(name))).strip()


def fr(d: str | None) -> str:
    """AAAA-MM-JJ → JJ/MM/AAAA."""
    return "/".join(reversed(d[:10].split("-"))) if d else "?"


def _title(p: dict) -> str:
    return p.get("label") or "?"


def same_holder(a: dict, b: dict) -> bool:
    """Même personne ou société, en tolérant une lettre d'écart dans le nom (faute de frappe de l'acte, OCR)."""
    if a["type"] != b["type"]:
        return False
    if a["type"] == "societe":
        return bool(a.get("siren") and a.get("siren") == b.get("siren")) or name_key(a["label"]) == name_key(b["label"])
    if a.get("naissance") and b.get("naissance") and a["naissance"] != b["naissance"]:
        return False
    if normalize(split_prenoms(a.get("prenoms"))) != normalize(split_prenoms(b.get("prenoms"))):
        return False
    na, nb = (re.sub(r"[^a-z]", "", normalize(x["nom"])) for x in (a, b))
    return na == nb or (min(len(na), len(nb)) >= 6 and SequenceMatcher(None, na, nb).ratio() >= 0.92)


def summarize(readings: list[dict]) -> dict:
    """Capital actuel et anciens associés d'après les actes, du plus ancien au plus récent."""
    readings = sorted(readings, key=lambda r: r.get("date_document") or "")
    sure, sirens = set(), {}
    for r in readings:
        for x in [a for t in r["faits"]["repartitions"] for a in t["associes"]] + r["faits"]["associes_presents"]:
            if x["statut"] == "lu":
                sure.add(key_of(x))
        for c in r["faits"]["cessions"]:
            for p in (c["cedant"], c["cessionnaire"]):
                if c["statut"] == "lu":
                    sure.add(key_of(p))
                if p.get("siren"):
                    sirens[key_of(p)] = p["siren"]
        for c in r["faits"]["societes_citees"]:
            if c.get("nom"):
                sirens.setdefault(key_of({"type": "societe", "label": c["nom"]}), c["siren"])
    latest, former, transfers = None, {}, []
    for r in readings:
        ref = {k: r.get(k) for k in ("document", "date_document", "pdf", "source_id")}
        for t in r["faits"]["repartitions"]:
            table = {**ref, "page": t["page"], "total": t["total"], "complet": t["complet"], "moment": t["moment"], "associes": t["associes"]}
            if latest:
                for a in latest["associes"]:
                    former.setdefault(key_of(a), {**a, "document": latest["document"], "date_document": latest["date_document"],
                                                  "pdf": latest["pdf"], "source_id": latest["source_id"]})
            if t["complet"] or latest is None or not latest["complet"]:
                latest = table
        for c in r["faits"]["cessions"]:
            for p in (c["cedant"], c["cessionnaire"]):
                p["siren"] = p.get("siren") or sirens.get(key_of(p)) if p["type"] == "societe" else None
            dup = next((x for x in transfers if key_of(x["cedant"]) == key_of(c["cedant"]) and key_of(x["cessionnaire"]) == key_of(c["cessionnaire"])
                        and x["nombre"] == c["nombre"] and (not x["date"] or not c["date"] or x["date"] == c["date"])), None)
            if dup:
                dup["date"] = dup["date"] or c["date"]
                if dup["prix"] is None and c["prix"] is not None:
                    dup.update(prix=c["prix"], prix_unitaire=c["prix_unitaire"])
                continue
            transfers.append({**c, **ref, "pdf": f"{r['pdf']}#page={c['page']}"})
            if c["statut"] == "lu":
                for p in (c["cedant"], c["cessionnaire"]):
                    former.setdefault(key_of(p), {**p, "statut": "lu", **ref, "page": c["page"]})
    present = {}
    for r in readings:
        if latest and (r.get("date_document") or "") < (latest["date_document"] or ""):
            continue
        for p in r["faits"]["associes_presents"]:
            present[key_of(p)] = {**p, **{k: r.get(k) for k in ("document", "date_document", "source_id")}, "pdf": f"{r['pdf']}#page={p['page']}"}
    for table in [latest] if latest else []:
        for a in table["associes"]:
            a["siren"] = a.get("siren") or sirens.get(key_of(a)) if a["type"] == "societe" else None
            if a["statut"] != "lu" and table["complet"] and key_of(a) in sure:
                a["statut"] = "lu"  # même nom lu nettement dans une autre page ou un autre acte
    outside = [p for p in present.values() if not any(same_holder(p, x) for x in (latest or {}).get("associes", []))]
    transfers.sort(key=lambda c: c["date"] or "")
    return {"capital": latest, "anciens": [{**v, "siren": v.get("siren") or sirens.get(k)} for k, v in former.items()
                                          if not any(same_holder(v, x) for x in (*(latest or {}).get("associes", []), *present.values()))],
            "cessions": transfers, "presents_hors_tableau": outside, "a_creuser": leads(latest, outside, transfers, readings)}


def leads(latest, outside, transfers, readings) -> list[dict]:
    """Rapprochements entre actes qui méritent une vérification. Ce sont des questions, pas des conclusions."""
    out = []
    if latest:
        for p in outside:
            out.append({"texte": f"{_title(p)} participe à l'assemblée comme associé ({p['document']}, déposé le {fr(p['date_document'])}) mais ne figure pas "
                        f"dans la dernière répartition du capital lue ({latest['document']}, {fr(latest['date_document'])}). Quand et à quel prix ses titres "
                        "ont-ils été acquis ? Dans une SAS ou une SA, les cessions d'actions ne sont pas déposées au greffe.", "pdf": p["pdf"]})
    for i, a in enumerate(transfers):
        for b in transfers[i + 1:]:
            if key_of(a["cedant"]) == key_of(b["cessionnaire"]) and key_of(a["cessionnaire"]) == key_of(b["cedant"]) and a["nombre"] == b["nombre"]:
                prix = f" au même prix ({a['prix']:g} €)" if a["prix"] and a["prix"] == b["prix"] else ""
                out.append({"texte": f"Aller-retour : {a['nombre']} {a['nature']}s passent de {_title(a['cedant'])} à {_title(a['cessionnaire'])} "
                            f"({fr(a['date']) if a['date'] else 'date non lue'}), puis reviennent{prix} ({fr(b['date']) if b['date'] else 'date non lue'}). Quel était l'objet de cette entrée au capital ?",
                            "pdf": b["pdf"]})
    for r in readings:
        f = r["faits"]
        cc = next((m for m in f["mentions"] if m["code"] == "compte_courant"), None)
        c = next((c for c in f["cessions"] if c["origine"] == "acte" and c["prix"]), None)
        if cc and c and not any(x.get("code") == "compte_courant" for x in out):
            out.append({"code": "compte_courant", "texte": f"L'acte de cession fixe un prix de {c['prix']:g} € et mentionne aussi des sommes versées en compte courant : le prix ne "
                        "représente peut-être pas tout l'argent apporté. Montant à chercher dans le procès-verbal joint (souvent manuscrit) et dans les comptes.",
                        "pdf": f"{r['pdf']}#page={cc['page']}"})
    return out


async def match_company(engine, name: str) -> tuple[dict | None, str | None]:
    """Société du registre portant exactement ce nom, si elle est seule dans ce cas."""
    key = name_key(name)
    if len(key) < 3:
        return None, None
    res = await engine.safe(f"Recherche « {name} »", registry.annuaire.search(name, per_page=10), timeout=30)
    hits = [c for c in (res.data if res else []) if key in (name_key(c.get("nom_raison_sociale")), name_key(c.get("nom_complet")))]
    return (hits[0], engine.record(res)) if len(hits) == 1 else (None, None)


async def link_facts(engine, ent: Entity, bucket: dict) -> None:
    readings = [d for d in bucket["documents"] if d.get("faits")]
    if not readings:
        return
    syn = bucket["synthese"] = summarize(readings)
    # Relecture d'un acte : les liens tirés des lectures précédentes de cette société sont remplacés
    for rel in engine.db.scalars(select(Relation).where(Relation.investigation_id == engine.inv.id)):
        if (rel.data or {}).get("lu_dans") == ent.id:
            engine.db.delete(rel)
    for ev in engine.db.scalars(select(Event).where(Event.investigation_id == engine.inv.id, Event.category == "acte_capital")):
        if (ev.data or {}).get("lu_dans") == ent.id:
            engine.db.delete(ev)
    engine.db.flush()
    mark = {"lu_dans": ent.id}
    created = 0
    looked: dict[str, tuple] = {}

    async def company(p: dict, sid):
        """(entité, précision) pour une société lue dans un acte ; (None, None) si elle ne peut pas être identifiée."""
        name = p.get("label") or p.get("nom")
        siren, via = p.get("siren"), ""
        if siren == ent.siren:
            return None, None
        if not siren:
            known = [e for e in engine.entities.values() if e.kind == "company" and e.siren and e.id != ent.id and name_key(e.label) == name_key(name)]
            if len(known) == 1:
                siren, via = known[0].siren, ", rapprochée par le nom"
            else:
                k = name_key(name)
                if k not in looked:
                    looked[k] = await match_company(engine, name) if len(looked) < 15 else (None, None)
                hit, hsid = looked[k]
                if not hit or hit.get("siren") == ent.siren:
                    return None, None
                siren, name, via, sid = hit["siren"], hit.get("nom_complet") or name, ", rapprochée par le nom", hsid
        other, new = engine.upsert_entity("company", company_key(siren), name or f"SIREN {siren}", ent.depth + 1, sid, siren=siren)
        if other and new and engine.options["expand_pm"] and ent.depth + 1 <= engine.max_depth:
            engine.queue.append((siren, ent.depth + 1))
        return other, via

    def human(p: dict, sid):
        for e in engine.entities.values():
            d = e.data or {}
            if e.kind == "person" and d.get("nom") and same_holder(p, {"type": "personne", "nom": d["nom"], "prenoms": d.get("prenoms"),
                                                                       "naissance": (d.get("date_de_naissance") or "")[:7]}):
                return e
        e, _ = engine.upsert_entity("person", person_key(p["nom"], p.get("prenoms"), p.get("naissance")), person_label(p["nom"], p.get("prenoms")), ent.depth, sid)
        if e:
            e.data = {**(e.data or {}), "nom": p["nom"], "prenoms": p.get("prenoms"), "date_de_naissance": p.get("naissance"),
                      "nom_usage": p.get("nom_usage"), "origine": "Acte déposé (INPI)"}
        return e

    async def holder(p: dict, kind: str, role: str, sid, **data):
        nonlocal created
        if p.get("statut") != "lu":
            return
        other, via = await company(p, sid) if p["type"] == "societe" else (human(p, sid), "")
        if other and engine.add_relation(other, ent, kind, (role + (via or ""))[:200], sid, **mark, **data):
            p["entity_id"] = other.id
            created += 1

    cap = syn["capital"]
    if cap:
        for a in cap["associes"]:
            pct = f" ({a['pourcentage']:g} %)" if a.get("pourcentage") else ""
            await holder(a, "actionnaire", f"{a['nombre']} {a['nature']}(s) sur {cap['total'] or '?'}{pct}, acte déposé le {fr(cap['date_document'])}",
                         cap["source_id"], pourcentage=a.get("pourcentage"))
    for p in syn["presents_hors_tableau"]:
        await holder(p, "actionnaire", f"Associé présent à l'assemblée, part non précisée, acte déposé le {fr(p['date_document'])}", p["source_id"])
    for p in syn["anciens"]:
        await holder(p, "ancien_actionnaire", f"Ancien associé selon l'acte déposé le {fr(p.get('date_document'))}", p.get("source_id"))
    for c in syn["cessions"]:
        if c["statut"] == "lu" and to_date(c["date"]):
            price = f" pour {c['prix']:g} €" if c["prix"] is not None else ""
            engine.add_event(ent, to_date(c["date"]), "acte_capital",
                             f"{ent.label} : {c['nombre']} {c['nature']}(s) cédée(s) par {_title(c['cedant'])} à {_title(c['cessionnaire'])}{price}",
                             c.get("extrait"), c["pdf"], c["source_id"], **mark)
    linked = set(engine.entities)
    for r in sorted(readings, key=lambda r: r.get("date_document") or "", reverse=True):
        sid = r["source_id"]
        when = f"comptes clos le {fr(r['exercice'])}" if r.get("exercice") else f"acte déposé le {fr(r.get('date_document'))}"
        for f in r["faits"]["filiales"]:
            if f["statut"] != "lu":
                continue
            other, via = await company({"label": f["nom"]}, sid)
            if other and not any(x.get("nom") == f["nom"] and x.get("entity_id") for q in readings for x in q["faits"]["filiales"] if q is not r):
                engine.add_relation(ent, other, "participation", f"{f['pourcentage']:g} % du capital, {when}{via}", sid,
                                    pourcentage=f["pourcentage"], **mark)
                f["entity_id"] = other.id
                created += 1
        for m in r["faits"]["autres_mandats"]:
            if m["statut"] != "lu":
                continue
            other, via = await company({"label": m["societe"]}, sid)
            if other:
                engine.add_relation(human(m["qui"], sid), other, "mandat_declare", f"{m['fonction']}, déclaré : {when}{via}"[:200], sid, **mark)
                created += 1
        for c in r["faits"]["societes_citees"][:10]:
            if c["statut"] == "lu" and c["role"] != "banque" and company_key(c["siren"]) not in linked:
                other, _ = await company(c, sid)
                if other:
                    linked.add(other.key)
                    engine.add_relation(ent, other, "cite_acte", f"Citée dans un acte{' : ' + c['role'] if c['role'] else ''}", sid, **mark)
                    created += 1
    if created:
        engine.logline(f"Actes de {ent.label} : {created} lien(s) établi(s) (associés, cessions, filiales, mandats déclarés, sociétés citées)")
    for x in syn["a_creuser"]:
        engine.logline(f"À creuser ({ent.label}) : {x['texte'][:220]}", "warning")
    engine.db.flush()
