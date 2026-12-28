"""Criblage des sanctions : AMF (sanctions et transactions), registre national des gels des avoirs (DG Trésor)
et liste consolidée des sanctions financières de l'Union européenne.

Les listes officielles sont chargées une fois, puis comparées localement aux sociétés et aux personnes
de l'investigation. Règles de prudence :
- société : la dénomination (sans la forme juridique) doit figurer mot pour mot ; les noms trop courts
  ou trop génériques sont ignorés ;
- personne : nom ET premier prénom doivent figurer ; pour le registre des gels, une date de naissance
  divergente écarte la correspondance (homonyme), une date concordante la confirme ;
- l'AMF ne publie pas de date de naissance : une correspondance sur une personne reste « à vérifier ».
Chaque correspondance devient un document « sanction » traçable (source, URL, décision PDF).

Le bilan (racine.data["sanctions"]) dit, source par source, ce qui a été interrogé, ce que la source couvre
et surtout ce qu'elle ne couvre pas : un criblage sans résultat n'est jamais un certificat d'honorabilité."""
from __future__ import annotations

import re

from ..config import get_settings
from ..connectors import registry
from ..connectors.bodacc import to_date
from ..models import Document, Entity
from .qualify import normalize

LEGAL_FORMS = r"\b(sa|sas|sasu|sarl|eurl|sci|snc|sca|scs|selarl|selas|scop|gie|sem|societe|ste|la|le|les|groupe|holding)\b"
GENERIC = {"france", "conseil", "gestion", "finance", "finances", "invest", "capital", "patrimoine", "services",
           "international", "consulting", "partners", "immobilier", "developpement", "participations"}


AVERTISSEMENT = (
    "Aucune correspondance ne prouve pas l'absence de sanction ni de condamnation. Elle signifie seulement qu'aucun nom "
    "du dossier ne figure, sous la même graphie, dans les listes publiques interrogées ce jour. Ces listes ne contiennent "
    "ni le casier judiciaire, ni les interdictions de gérer (FNIG, accès réservé), ni les décisions anonymisées, ni les "
    "sanctions d'autorités non interrogées automatiquement (ACPR, Autorité de la concurrence, CNIL, ordres professionnels). "
    "Un nom translittéré autrement (alphabet cyrillique, arabe…) ou une société renommée peuvent aussi échapper au criblage."
)

SOURCES: dict[str, dict] = {
    "amf": {
        "nom": "AMF – Commission des sanctions et transactions",
        "autorite": "Autorité des marchés financiers",
        "lien": "https://www.amf-france.org/fr/sanction-transaction/Decisions-de-la-commission-des-sanctions",
        "couvre": ["Décisions de sanction publiées par l'AMF et transactions homologuées (manquements boursiers, "
                   "obligations professionnelles, conseillers en investissements financiers)."],
        "ne_couvre_pas": ["Les décisions anonymisées ou retirées du site après leur durée de publication.",
                          "Les mises en garde et listes noires de sites non autorisés.",
                          "L'identité exacte des personnes physiques : l'AMF ne publie pas de date de naissance (homonymie possible)."],
    },
    "gels": {
        "nom": "Registre national des gels des avoirs (DG Trésor)",
        "autorite": "Direction générale du Trésor",
        "lien": "https://gels-avoirs.dgtresor.gouv.fr/",
        "couvre": ["Toutes les mesures de gel applicables en France : sanctions de l'ONU, de l'Union européenne et mesures nationales "
                   "(terrorisme, prolifération, régimes pays)."],
        "ne_couvre_pas": ["Les sanctions américaines (OFAC), britanniques (OFSI) ou d'autres pays tiers.",
                          "Les personnes dont la mesure a été levée : seule la liste en vigueur est publiée.",
                          "Les proches et sociétés contrôlées par une personne gelée qui ne sont pas nommément inscrits."],
    },
    "sanctions_ue": {
        "nom": "Sanctions financières de l'UE (liste consolidée)",
        "autorite": "Commission européenne",
        "lien": "https://www.sanctionsmap.eu/",
        "couvre": ["Toutes les personnes, entités et organismes visés par une mesure restrictive de l'UE, avec alias, "
                   "dates de naissance, nationalités et règlement de désignation."],
        "ne_couvre_pas": ["Les mesures purement nationales et les sanctions de pays tiers (OFAC, OFSI).",
                          "Les sociétés détenues ou contrôlées par une personne listée sans y être inscrites elles-mêmes "
                          "(interdiction indirecte de mise à disposition de fonds, à apprécier au cas par cas)."],
    },
    "h2a": {
        "nom": "H2A (ex-H3C) – commissaires aux comptes",
        "autorite": "Haute autorité de l'audit",
        "lien": "https://h2a-france.org/",
        "couvre": ["Décisions de sanction visant les commissaires aux comptes et leurs cabinets (détail dans l'onglet Auditeurs)."],
        "ne_couvre_pas": ["Les dirigeants d'entreprise qui ne sont pas commissaires aux comptes.", "Les décisions anonymes."],
    },
    "acpr": {
        "nom": "ACPR – Commission des sanctions",
        "autorite": "Autorité de contrôle prudentiel et de résolution",
        "lien": "https://acpr.banque-france.fr/fr/sanctions",
        "couvre": ["Sanctions des banques, assureurs, intermédiaires, établissements de paiement et de monnaie électronique, "
                   "changeurs manuels et prestataires sur actifs numériques."],
        "ne_couvre_pas": ["Rien n'est vérifié automatiquement : le site de l'ACPR refuse les accès automatisés (protection anti-robots). "
                          "Ouvrez le lien et cherchez les noms du dossier dans les décisions publiées."],
    },
    "judilibre": {
        "nom": "Judilibre – décisions de justice (Cour de cassation)",
        "autorite": "Cour de cassation",
        "lien": "https://www.courdecassation.fr/acces-rapide-judilibre",
        "couvre": ["Décisions publiées de la Cour de cassation, des cours d'appel et des tribunaux judiciaires, "
                   "recherchées sur la dénomination de la société."],
        "ne_couvre_pas": ["Les noms des personnes physiques : ils sont pseudonymisés, un dirigeant ne peut pas être recherché.",
                          "Les décisions non publiées en open data, les juridictions administratives et le casier judiciaire."],
        "activation": ("Créer un compte sur piste.gouv.fr, souscrire à l'API Judilibre (gratuite), créer une application "
                       "puis renseigner PISTE_CLIENT_ID et PISTE_CLIENT_SECRET dans les variables d'environnement du serveur "
                       "(Render : service API > Environment) et redéployer."),
    },
}


def coverage(source_id: str, statut: str, **extra) -> dict:
    """Fiche d'une source pour le bilan : statut (ok | inaccessible | manuel | non_configure), couverture, chiffres."""
    return {"id": source_id, **SOURCES[source_id], "statut": statut, "correspondances": 0, **extra}


def copy_state(res) -> dict:
    """Statut d'une liste lue : à jour, ou copie datée quand la source était en panne."""
    if not res.copy_reason:
        return {"statut": "ok"}
    day = res.fetched_at.date().isoformat()
    return {"statut": "copie", "mise_a_jour": day,
            "erreur": f"Source indisponible : noms comparés à la copie du {_fr(day)}. Les inscriptions publiées depuis n'ont pas été vérifiées."}


def _fr(iso: str) -> str:
    return "/".join(reversed(iso[:10].split("-")))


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


def eu_hits(entries: list[dict], companies: list[Entity], persons: list[Entity]) -> list[tuple[Entity, dict, str, str]]:
    """Correspondances avec la liste consolidée de l'UE : (entité, entrée, risque d'homonymie, nom listé retenu).
    Société : dénomination identique (hors forme juridique) à l'un des noms listés. Personne : nom et premier prénom
    présents dans un même nom listé ; date de naissance divergente = homonyme écarté, concordante = risque faible."""
    by_core: dict[str, list[tuple[dict, str]]] = {}
    person_aliases: list[tuple[dict, str, str]] = []
    for e in entries:
        for n in e["noms"]:
            if e.get("nature") == "personne":
                person_aliases.append((e, n["complet"], _words(n["complet"])))
            else:
                by_core.setdefault(company_core(n["complet"]), []).append((e, n["complet"]))
    out: list[tuple[Entity, dict, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for c in companies:
        ident = (c.data or {}).get("identite") or {}
        for name in {c.label, ident.get("nom_raison_sociale")} - {None}:
            core = company_core(name)
            if len(core) < 4 or core in GENERIC or (len(core.split()) == 1 and len(core) < 5):
                continue
            for e, listed in by_core.get(core, []):
                if (c.id, e["ref"]) not in seen:
                    seen.add((c.id, e["ref"]))
                    out.append((c, e, "moyen", listed))
    for p in persons:
        d = p.data or {}
        nom = _words(d.get("nom")).strip()
        if len(nom) < 2:
            continue
        for e, listed, words in person_aliases:
            if (p.id, e["ref"]) in seen or f" {nom} " not in words or not person_matches(d.get("nom"), d.get("prenoms"), listed):
                continue
            check = gel_birth_check(birth_month(p), e["naissances"])
            if check == "diverge":
                continue
            seen.add((p.id, e["ref"]))
            out.append((p, e, "faible" if check == "concorde" else "moyen", listed))
    return out


async def amf_listings() -> dict[str, object]:
    """Les deux listes de l'AMF, l'une après l'autre : réponse ou erreur de chacune. Site constaté en panne avec la
    première : un seul essai pour la seconde."""
    out, down = {}, False
    for kind in ("sanction", "transaction"):
        try:
            out[kind] = res = await registry.amf.listing(kind, **({"retries": 1} if down else {}))
            down = bool((res.payload or {}).get("copie_du"))
        except Exception as exc:  # rendue à l'étape, qui la note au journal
            out[kind], down = exc, True
    return out


async def _outcome(value):
    if isinstance(value, Exception):
        raise value
    return value


async def screen(inv_engine, root: Entity, max_persons: int = 40, max_companies: int = 60) -> dict:
    """Crible la racine, les sociétés et les personnes de l'investigation. Appelé par le moteur en fin de cascade.
    Enregistre le bilan par source dans racine.data["sanctions"] (voir SOURCES et AVERTISSEMENT)."""
    ents = list(inv_engine.entities.values())
    companies = sorted([e for e in ents if e.kind == "company" and e.label and not e.label.startswith(("SIREN ", "Entreprise non diffusible"))],
                       key=lambda e: (not e.is_root, e.depth))[:max_companies]
    persons = sorted([e for e in ents if e.kind == "person" and (e.data or {}).get("nom")], key=lambda e: e.depth)[:max_persons]
    db, inv = inv_engine.db, inv_engine.inv
    summary = {"amf": 0, "gels": 0, "ue": 0, "entites_criblees": len(companies) + len(persons)}
    cov: dict[str, dict] = {}
    unreachable = "La source n'a pas répondu : aucun nom n'a pu être vérifié, consultez-la avec le lien."

    # --- AMF
    amf_totals, amf_ok, amf_copy = 0, True, None
    listings = await inv_engine.safe("AMF (sanctions et transactions)", inv_engine.ahead.take("amf", amf_listings), timeout=120) or {}
    for kind in ("sanction", "transaction"):
        res = await inv_engine.safe(f"AMF ({kind}s)", _outcome(listings.get(kind)))
        if not res:
            amf_ok = False
            continue
        copy_date = (res.payload or {}).get("copie_du")
        if copy_date:
            amf_copy = min(copy_date, amf_copy or copy_date)
            inv_engine.logline(f"AMF ({kind}s) : site indisponible, criblage sur la copie du {_fr(copy_date)} "
                               f"({(res.payload or {}).get('erreur')})", "warning")
        amf_totals += len(res.data)
        sid = inv_engine.record(res)
        cov.setdefault("amf_sources", []).append(sid)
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
    if not amf_ok:
        amf_state = {"statut": "partiel" if amf_totals else "inaccessible",
                     "erreur": "L'une des deux listes (sanctions, transactions) n'a pas pu être lue." if amf_totals else unreachable}
    elif amf_copy:
        amf_state = {"statut": "copie", "erreur": f"Site de l'AMF indisponible : noms comparés à la copie du {_fr(amf_copy)}. "
                                                  "Les décisions publiées depuis n'ont pas été vérifiées."}
    else:
        amf_state = {"statut": "ok"}
    if amf_copy:
        amf_state["mise_a_jour"] = amf_copy
    sources = [coverage("amf", total=amf_totals, correspondances=summary["amf"], source_ids=cov.get("amf_sources", []), **amf_state)]

    # --- Registre national des gels (DG Trésor)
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
        sources.append(coverage("gels", total=len(res.data), correspondances=summary["gels"], source_ids=[sid], **copy_state(res)))
    else:
        sources.append(coverage("gels", "inaccessible", erreur=unreachable))

    # --- Liste consolidée de l'UE
    res = await inv_engine.safe("Sanctions financières de l'UE (liste consolidée)", registry.eu_sanctions.entries(), timeout=180)
    if res:
        sid = inv_engine.record(res)
        for ent, e, risk, listed in eu_hits(res.data, companies, persons)[:20]:
            reg = (e.get("reglements") or [{}])[0]
            db.add(Document(
                investigation_id=inv.id, entity_id=ent.id, kind="sanction",
                title=f"Sanction UE {e['ref']} – {listed}"[:500], url=reg.get("url") or res.public_url,
                date=to_date(reg.get("date")), publisher="Commission européenne (liste consolidée des sanctions financières)",
                excerpt=" ; ".join(x for x in (
                    ("Programme " + ", ".join(e["programmes"])) if e.get("programmes") else None,
                    ("Né(e) " + ", ".join(e["naissances"])) if e.get("naissances") else None,
                    ("Nationalité " + ", ".join(e["nationalites"])) if e.get("nationalites") else None,
                    e.get("remarque")) if x)[:1200],
                qualification="sanction_ue", homonym_risk=risk,
                data={"source": "sanctions_ue", **e, "nom_liste": listed, "entite": ent.label}, source_id=sid,
            ))
            summary["ue"] += 1
        sources.append(coverage("sanctions_ue", total=len(res.data), correspondances=summary["ue"], source_ids=[sid],
                                **{"mise_a_jour": (res.payload or {}).get("generationDate"), **copy_state(res)}))
    else:
        sources.append(coverage("sanctions_ue", "inaccessible", erreur=unreachable))

    # --- Sources vérifiées ailleurs ou manuellement
    sources.append(coverage("h2a", "voir_onglet"))
    sources.append(coverage("acpr", "manuel"))
    s = get_settings()
    if not (s.piste_client_id and s.piste_client_secret):
        jstat = "non_configure"
    elif root.kind == "person":
        jstat = "non_applicable"  # décisions pseudonymisées : une personne physique ne peut pas être recherchée
    elif not (getattr(inv_engine, "options", None) or {}).get("judicial", True):
        jstat = "desactive"
    else:
        jstat = "en_attente"  # interrogé plus tard (press_and_judicial), qui met la fiche à jour
    sources.append(coverage("judilibre", jstat))

    root.data = {**(root.data or {}), "sanctions": {
        "entites_criblees": summary["entites_criblees"],
        "societes": len(companies), "personnes": len(persons),
        "correspondances": summary["amf"] + summary["gels"] + summary["ue"],
        "sources": sources, "avertissement": AVERTISSEMENT,
    }}
    db.commit()
    return summary


def log_screening(engine, root: Entity, found: dict) -> None:
    """Bilan du criblage au journal : une source indisponible y est nommée, jamais comptée comme vérifiée."""
    labels = {"amf": "AMF", "gels": "gels des avoirs", "sanctions_ue": "liste consolidée de l'UE"}
    states = {s["id"]: s["statut"] for s in ((root.data or {}).get("sanctions") or {}).get("sources", []) if s["id"] in labels}
    notes = {"copie": " (copie antérieure)", "partiel": " (en partie)"}
    done = [labels[i] + notes.get(st, "") for i, st in states.items() if st != "inaccessible"]
    down = [labels[i] for i, st in states.items() if st == "inaccessible"]
    n = found["amf"] + found["gels"] + found["ue"]
    engine.logline(f"Sanctions : {found['entites_criblees']} entités criblées ({', '.join(done) or 'aucune source disponible'}), "
                   f"{n} correspondance(s)" + (f" ; NON VÉRIFIÉ, source indisponible : {', '.join(down)}" if down else "")
                   + " ; ACPR à consulter manuellement", "warning" if n or down else "info")


def set_source(root: Entity, source_id: str, **values) -> None:
    """Met à jour la fiche d'une source dans le bilan des sanctions (ex. Judilibre, interrogé plus tard)."""
    bilan = dict((root.data or {}).get("sanctions") or {})
    if not bilan:
        return
    bilan["sources"] = [{**src, **values} if src["id"] == source_id else src for src in bilan.get("sources", [])]
    root.data = {**(root.data or {}), "sanctions": bilan}
