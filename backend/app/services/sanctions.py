"""Criblage des sanctions : AMF (sanctions et transactions) et registre national des gels des avoirs.

Les listes officielles sont chargées une fois, puis comparées localement aux sociétés et aux personnes
de l'investigation. Règles de prudence :
- société : la dénomination (sans la forme juridique) doit figurer mot pour mot ; les noms trop courts
  ou trop génériques sont ignorés ;
- personne : nom ET premier prénom doivent figurer ; pour le registre des gels, une date de naissance
  divergente écarte la correspondance (homonyme), une date concordante la confirme ;
- l'AMF ne publie pas de date de naissance : une correspondance sur une personne reste « à vérifier ».
Chaque correspondance devient un document « sanction » traçable (source, URL, décision PDF)."""
from __future__ import annotations

import re

from ..connectors import registry
from ..connectors.bodacc import to_date
from ..models import Document, Entity
from .qualify import normalize

LEGAL_FORMS = r"\b(sa|sas|sasu|sarl|eurl|sci|snc|sca|scs|selarl|selas|scop|gie|sem|societe|ste|la|le|les|groupe|holding)\b"
GENERIC = {"france", "conseil", "gestion", "finance", "finances", "invest", "capital", "patrimoine", "services",
           "international", "consulting", "partners", "immobilier", "developpement", "participations"}


def _words(text: str | None) -> str:
    t = re.sub(r"[^a-z0-9]+", " ", normalize(text))
    return f" {re.sub(r'\s+', ' ', t).strip()} "


def company_core(name: str | None) -> str:
    """Dénomination comparable : minuscules, sans accents, sans forme juridique ni ponctuation."""
    core = re.sub(LEGAL_FORMS, " ", _words(name))
    return re.sub(r"\s+", " ", core).strip()


def company_matches(name: str | None, text: str | None) -> bool:
    core = company_core(name)
    if len(core) < 4 or core in GENERIC or (len(core.split()) == 1 and len(core) < 5):
        return False
    return f" {core} " in _words(text)


def company_match_level(names: list[str | None], line: str) -> str | None:
    """'faible' (risque d'homonymie faible) si un segment de la ligne est exactement la dénomination,
    'moyen' si la dénomination n'apparaît qu'à l'intérieur d'un nom plus long (filiale, homonyme), None sinon."""
    names = [n for n in names if n]
    if not any(company_matches(n, line) for n in names):
        return None
    cores = {company_core(n) for n in names}
    for seg in re.split(r",|;| et |\n", line):
        seg = re.sub(r"\b(m|mme|mlle)\b\.?", " ", seg, flags=re.I)
        if company_core(seg) in cores or re.sub(r"\s*\(.*?\)", "", company_core(seg)).strip() in cores:
            return "faible"
    return "moyen"


def person_matches(nom: str | None, prenoms: str | None, text: str | None) -> bool:
    n = _words(nom).strip()
    first = _words((prenoms or "").replace(",", " ").split(" ")[0] if prenoms else "").strip()
    if len(n) < 2 or len(first) < 2:
        return False
    t = _words(text)
    return f" {n} " in t and f" {first} " in t


def birth_month(person: Entity) -> str | None:
    d = person.data or {}
    b = d.get("date_de_naissance") or ""
    return b[:7] if len(b) >= 7 else (str(d.get("annee_de_naissance")) if d.get("annee_de_naissance") else None)


def gel_birth_check(person_birth: str | None, gel_births: list[str]) -> str | None:
    """'concorde' | 'diverge' | None (impossible à vérifier)."""
    if not person_birth or not gel_births:
        return None
    for g in gel_births:
        if len(g) >= 7 and len(person_birth) >= 7:
            if g[:7] == person_birth[:7]:
                return "concorde"
        elif g[:4] == person_birth[:4]:
            return "concorde"
    return "diverge"


def amf_hits(items: list[dict], companies: list[Entity], persons: list[Entity]) -> list[tuple[Entity, dict, str]]:
    hits = []
    for it in items:
        for line in it["personnes_visees"]:
            for c in companies:
                ident = (c.data or {}).get("identite") or {}
                level = company_match_level([c.label, ident.get("nom_raison_sociale"), re.sub(r"\s*\(.*?\)", "", c.label or "")], line)
                if level:
                    hits.append((c, {**it, "personne_citee": line}, level))
            for p in persons:
                d = p.data or {}
                if person_matches(d.get("nom"), d.get("prenoms"), line):
                    hits.append((p, {**it, "personne_citee": line}, "moyen"))
    # une seule entrée par (entité, décision)
    seen, out = set(), []
    for ent, it, risk in hits:
        k = (ent.id, it["reference"])
        if k not in seen:
            seen.add(k)
            out.append((ent, it, risk))
    return out


def gel_candidates(names: list[dict], companies: list[Entity], persons: list[Entity]) -> list[tuple[Entity, dict]]:
    by_core: dict[str, list[dict]] = {}
    by_nom: dict[str, list[dict]] = {}
    for row in names:
        if row.get("nature") == "Personne physique":
            by_nom.setdefault(_words(row.get("nom")).strip(), []).append(row)
        else:
            by_core.setdefault(company_core(row.get("nom")), []).append(row)
    out = []
    for c in companies:
        core = company_core(c.label)
        if len(core) >= 4 and core not in GENERIC:
            out += [(c, r) for r in by_core.get(core, [])]
    for p in persons:
        out += [(p, r) for r in by_nom.get(_words((p.data or {}).get("nom")).strip(), [])]
    return out


async def screen(inv_engine, root: Entity, max_persons: int = 40, max_companies: int = 60) -> dict:
    """Crible la racine, les sociétés et les personnes de l'investigation. Appelé par le moteur en fin de cascade."""
    ents = list(inv_engine.entities.values())
    companies = sorted([e for e in ents if e.kind == "company" and e.label and not e.label.startswith(("SIREN ", "Entreprise non diffusible"))],
                       key=lambda e: (not e.is_root, e.depth))[:max_companies]
    persons = sorted([e for e in ents if e.kind == "person" and (e.data or {}).get("nom")], key=lambda e: e.depth)[:max_persons]
    db, inv = inv_engine.db, inv_engine.inv
    summary = {"amf": 0, "gels": 0, "entites_criblees": len(companies) + len(persons)}

    for kind in ("sanction", "transaction"):
        res = await inv_engine.safe(f"AMF ({kind}s)", registry.amf.listing(kind), timeout=60)
        if not res:
            continue
        sid = inv_engine.record(res)
        for ent, it, risk in amf_hits(res.data, companies, persons):
            label = "Sanction AMF" if kind == "sanction" else "Transaction AMF"
            db.add(Document(
                investigation_id=inv.id, entity_id=ent.id, kind="sanction",
                title=f"{label} {it['reference']} – {it['personne_citee']}"[:500], url=it["url"] or it["pdf"],
                date=to_date(it["date"]), publisher="Autorité des marchés financiers",
                excerpt=f"{it['theme']} : {it['sanction']}" + (" (recours formé)" if (it.get("recours") or "").lower() == "oui" else ""),
                qualification="sanction_administrative" if kind == "sanction" else "transaction_homologuee",
                homonym_risk=risk,
                data={"source": "amf", **it, "entite": ent.label}, source_id=sid,
            ))
            summary["amf"] += 1

    res = await inv_engine.safe("Gels des avoirs (DG Trésor)", registry.gels.names(), timeout=60)
    if res:
        sid = inv_engine.record(res)
        for ent, row in gel_candidates(res.data, companies, persons)[:20]:
            det = await inv_engine.safe(f"Gels des avoirs, fiche {row['idregistre']}", registry.gels.detail(row["idregistre"]), timeout=30)
            if not det:
                continue
            d = det.data
            risk = "moyen"
            if ent.kind == "person":
                pd = ent.data or {}
                if not any(person_matches(pd.get("nom"), pd.get("prenoms"), f"{d['nom']} {p}") for p in d["prenoms"] or [""]):
                    continue  # nom identique, prénom différent : homonyme
                check = gel_birth_check(birth_month(ent), d["naissances"])
                if check == "diverge":
                    continue
                risk = "faible" if check == "concorde" else "moyen"
            dsid = inv_engine.record(det)
            db.add(Document(
                investigation_id=inv.id, entity_id=ent.id, kind="sanction",
                title=f"Gel des avoirs – {' '.join([*d['prenoms'][:1], d['nom'] or ''])}".strip()[:500],
                url=det.public_url, date=None, publisher="Direction générale du Trésor",
                excerpt=(d.get("motifs") or "")[:800], qualification="gel_avoirs", homonym_risk=risk,
                data={"source": "gels", **d, "entite": ent.label, "source_liste": sid}, source_id=dsid,
            ))
            summary["gels"] += 1
    db.commit()
    return summary
