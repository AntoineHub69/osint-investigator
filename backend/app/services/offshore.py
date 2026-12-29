"""Rapprochement du dossier avec les fuites offshore publiées par l'ICIJ (Panama Papers, Pandora Papers…).

La base ne donne ni date de naissance ni SIREN : aucune correspondance n'est certaine. On ne retient qu'un nom identique
(dénomination hors forme juridique ; nom et premier prénom, sans autre mot inconnu), puis on regarde le pays de la fiche :
- fiche liée à la France : « à vérifier » (homonymie moyenne), signal faible ;
- autre pays ou pays inconnu : simple piste affichée dans l'onglet, sans signal ni effet sur le score.
Figurer dans ces fichiers n'est pas une infraction : détenir une société à l'étranger est légal si elle est déclarée."""
from __future__ import annotations

import re
from urllib.parse import quote

from ..connectors import registry
from ..connectors.offshore_leaks import BASE, node_url
from ..models import Document, Entity
from .sanctions import GENERIC, _words, company_core

AVERTISSEMENT = (
    "Figurer dans la base Offshore Leaks ne signifie pas avoir commis une infraction : une société à l'étranger est légale si elle est "
    "déclarée. La base ne publie ni date de naissance ni SIREN, donc une correspondance de nom peut être un homonyme. À l'inverse, "
    "l'absence de résultat ne prouve rien : ces fuites ne couvrent que quelques cabinets et s'arrêtent au plus tard en 2020.")
# Les fiches donnent le pays sur deux lettres (« FR »), la documentation de l'API sur trois (« FRA ») : les deux sont reconnus
FRANCE = {"FR", "GP", "MQ", "GF", "RE", "YT", "BL", "MF", "PM", "PF", "NC", "WF",
          "FRA", "GLP", "MTQ", "GUF", "REU", "MYT", "BLM", "MAF", "SPM", "PYF", "NCL", "WLF"}  # France et outre-mer
FOREIGN_FORMS = r"\b(ltd|limited|inc|incorporated|corp|corporation|llc|plc|gmbh|ag|bv|nv|spa|srl)\b"
CIVILITY = {"m", "mr", "mme", "mrs", "ms", "miss", "mlle", "monsieur", "madame", "dr", "de", "du", "la", "le", "des", "d", "et"}
TYPES = {"Entity": "Société ou structure offshore", "Officer": "Dirigeant, actionnaire ou bénéficiaire", "Intermediary": "Intermédiaire",
         "Address": "Adresse", "Other": "Autre"}
MAX_DETAILS = 25


def _core(name: str | None) -> str:
    joined = re.sub(r"\b(?:[A-Za-z]\.){2,}(?!\w)", lambda m: m.group().replace(".", ""), name or "")  # « S.A. » : « SA »
    return re.sub(r"\s+", " ", re.sub(FOREIGN_FORMS, " ", company_core(joined))).strip()


def company_same(names: list[str | None], listed: str) -> bool:
    target = _core(listed)
    for n in filter(None, names):
        core = _core(re.sub(r"\s*\(.*?\)", "", n))
        if core == target and len(core) >= 4 and core not in GENERIC and (len(core.split()) > 1 or len(core) >= 6):
            return True
    return False


def person_same(nom: str | None, prenoms: str | None, listed: str) -> bool:
    """Nom de famille complet et premier prénom présents ; tout autre mot doit être un des prénoms connus ou une civilité."""
    family = _words(nom).split()
    given = _words((prenoms or "").replace(",", " ")).split()
    words = _words(listed).split()
    if not family or not given or len(" ".join(family)) < 2 or len(given[0]) < 2:
        return False
    first = _words((prenoms or "").replace(",", " ").split()[0]).split()  # « Jean-Marc » compte pour deux mots
    if f" {' '.join(family)} " not in _words(listed) or not set(first) <= set(words):
        return False
    return not set(words) - set(family) - set(given) - CIVILITY


def search_links(label: str) -> list[dict]:
    """Recherches manuelles préremplies dans les autres bases d'enquête (compte ou licence nécessaires pour les automatiser)."""
    q = quote(label)
    return [{"label": "Offshore Leaks (ICIJ)", "url": f"{BASE}/search?q={q}"},
            {"label": "Aleph (OCCRP)", "url": f"https://aleph.occrp.org/search?q={q}"},
            {"label": "OpenSanctions", "url": f"https://www.opensanctions.org/search/?q={q}"}]


def _query(e: Entity) -> str:
    d = e.data or {}
    if e.kind == "person":
        return " ".join(filter(None, [(d.get("prenoms") or "").replace(",", " ").split(" ")[0], d.get("nom")])).strip()
    return ((d.get("identite") or {}).get("nom_raison_sociale") or re.sub(r"\s*\(.*?\)", "", e.label)).strip()


async def screen(engine, root: Entity, max_persons: int = 40, max_companies: int = 60) -> dict | None:
    """Cherche les sociétés et personnes du dossier. Écrit le bilan dans racine.data["offshore"] et un document par nom à vérifier."""
    ents = list(engine.entities.values())
    companies = sorted((e for e in ents if e.kind == "company" and e.label and not e.label.startswith(("SIREN ", "Entreprise non diffusible"))),
                       key=lambda e: (not e.is_root, e.depth))[:max_companies]
    persons = sorted((e for e in ents if e.kind == "person" and (e.data or {}).get("nom") and (e.data or {}).get("prenoms")),
                     key=lambda e: e.depth)[:max_persons]
    targets = [(e, _query(e)) for e in [*companies, *persons]]
    targets = [(e, q) for e, q in targets if len(q) >= 3]
    bilan = {"societes": sum(e.kind == "company" for e, _ in targets), "personnes": sum(e.kind == "person" for e, _ in targets),
             "avertissement": AVERTISSEMENT, "correspondances": [], "liens": search_links(_query(root)), "statut": "ok"}
    if not targets:
        root.data = {**(root.data or {}), "offshore": {**bilan, "statut": "sans_objet"}}
        engine.db.commit()
        return root.data["offshore"]
    res = await engine.safe("Offshore Leaks (ICIJ)", registry.offshore_leaks.match(list(dict.fromkeys(q for _, q in targets))), timeout=180)
    if not res:
        root.data = {**(root.data or {}), "offshore": {**bilan, "statut": "inaccessible",
                     "erreur": "La base de l'ICIJ n'a pas répondu : aucun nom n'a été vérifié. Utilisez les liens de recherche."}}
        engine.db.commit()
        return root.data["offshore"]
    sid = engine.record(res)
    if res.copy_reason:
        bilan |= {"statut": "copie", "erreur": f"Base indisponible : résultats tirés de la copie du {res.fetched_at.date().strftime('%d/%m/%Y')}."}
    kept, seen = [], set()
    for e, q in targets:
        d = e.data or {}
        for c in res.data.get(q) or []:
            same = (person_same(d.get("nom"), d.get("prenoms"), c["nom"]) if e.kind == "person" else
                    company_same([e.label, (d.get("identite") or {}).get("nom_raison_sociale")], c["nom"]))
            if same and c["type"] != "Address" and (e.id, c["id"]) not in seen:
                seen.add((e.id, c["id"]))
                kept.append((e, c))
    details: dict[str, tuple[dict, str]] = {}
    for _, c in kept:
        if c["id"] not in details and len(details) < MAX_DETAILS:
            det = await engine.safe(f"Offshore Leaks (ICIJ), fiche {c['id']}", registry.offshore_leaks.node(c["id"]), timeout=30)
            details[c["id"]] = (det.data, engine.record(det)) if det else ({}, sid)
    for e, c in kept:
        info, dsid = details.get(c["id"], ({}, sid))
        french = bool(FRANCE & set(info.get("pays") or []))
        item = {"entity_id": e.id, "entite": e.label, "nature": e.kind, "id": c["id"], "nom": c["nom"], "url": node_url(c["id"]),
                "type": TYPES.get(c["type"], c["type"]), **info, "enquete": info.get("enquete") or c.get("description"),
                "lien_france": french, "homonymie": "moyen" if french else "eleve", "source_id": dsid}
        bilan["correspondances"].append(item)
        if french:
            engine.db.add(Document(
                investigation_id=engine.inv.id, entity_id=e.id, kind="offshore", title=f"Offshore Leaks – {c['nom']}"[:500], url=item["url"],
                date=None, publisher="ICIJ – Offshore Leaks Database",
                excerpt=" ; ".join(x for x in (item["type"], item["enquete"], "pays " + ", ".join(info["pays"]),
                                               f"juridiction {info['juridiction']}" if info.get("juridiction") else None) if x)[:800],
                qualification="fuite_offshore", homonym_risk="moyen", data={"source": "offshore_leaks", **item}, source_id=dsid))
    bilan["correspondances"].sort(key=lambda x: (not x["lien_france"], x["entite"]))
    bilan["source_id"] = sid
    root.data = {**(root.data or {}), "offshore": bilan}
    engine.db.commit()
    return bilan


def log_result(engine, bilan: dict) -> None:
    n, fr = len(bilan["correspondances"]), sum(x["lien_france"] for x in bilan["correspondances"])
    if bilan["statut"] == "inaccessible":
        engine.logline("Offshore Leaks (ICIJ) : NON VÉRIFIÉ, base indisponible", "warning")
    elif bilan["statut"] != "sans_objet":
        engine.logline(f"Offshore Leaks (ICIJ) : {bilan['societes'] + bilan['personnes']} noms recherchés, {n} nom(s) identique(s)"
                       + (f", dont {fr} lié(s) à la France, à vérifier" if fr else ""), "warning" if fr else "info")


def offshore_flags(fb, docs: list[Document], by_id: dict[str, Entity]) -> None:
    """Un signal par société ou personne, quel que soit le nombre de fiches à son nom."""
    grouped: dict[str, list[Document]] = {}
    for d in docs:
        if d.kind == "offshore" and d.homonym_risk != "eleve":
            grouped.setdefault(d.entity_id, []).append(d)
    for eid, items in grouped.items():
        ent = by_id.get(eid)
        leaks = sorted({(d.data or {}).get("enquete") for d in items} - {None})
        fb.add("OFFSHORE_LEAKS", "offshore", "low", 0.35,
               f"Nom présent dans Offshore Leaks : {ent.label if ent else items[0].title}",
               f"{len(items)} fiche(s) de l'ICIJ liée(s) à la France portent ce nom" + (f" ({', '.join(leaks)})" if leaks else "")
               + ". Correspondance sur le nom et le pays seulement : homonyme possible. Une société à l'étranger est légale si elle est déclarée.",
               ent, [{"titre": d.title, "url": d.url, "detail": d.excerpt} for d in items[:10]], [d.source_id for d in items])
