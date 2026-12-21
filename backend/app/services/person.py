"""Investigation sur une personne physique : identités homonymes, mandats et parcours.

Sources (publiques et gratuites) :
- dirigeants du Registre national des entreprises (INPI), repris par l'API Recherche d'entreprises :
  mandats actuels de la personne, et dernière composition connue des sociétés cessées ;
- BODACC : compositions publiées depuis 2008 (mandats passés dans des sociétés toujours actives),
  procédures collectives, radiations, jugements d'interdiction de gérer ou de faillite personnelle.

Le RNE publie le mois et l'année de naissance des dirigeants : c'est ce qui permet de distinguer deux
homonymes. Le BODACC ne les publie pas : une mention BODACC seule reste une piste à confirmer."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Entity, Event, Investigation, Relation
from .normalize import TRANCHES_EFFECTIFS, latest_finances, person_label, split_prenoms
from .qualify import normalize

MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
SHORT_LIFE_DAYS = 3 * 365


def birth_label(birth: str | None) -> str | None:
    """« 1959-07 » -> « juillet 1959 »."""
    if not birth or len(birth) < 4:
        return None
    if len(birth) >= 7 and birth[5:7].isdigit() and 1 <= int(birth[5:7]) <= 12:
        return f"{MOIS[int(birth[5:7]) - 1]} {birth[:4]}"
    return birth[:4]


_MOIS_NORM = {"janvier": 1, "janv": 1, "fevrier": 2, "fevr": 2, "fev": 2, "mars": 3, "avril": 4, "avr": 4, "mai": 5,
              "juin": 6, "juillet": 7, "juil": 7, "aout": 8, "septembre": 9, "sept": 9, "sep": 9, "octobre": 10, "oct": 10,
              "novembre": 11, "nov": 11, "decembre": 12, "dec": 12}


def parse_birth(text: str | None) -> str | None:
    """Saisie libre -> « AAAA-MM » ou « AAAA ». Accepte « juillet 1959 », « 07/1959 », « 7-1959 », « 1959-07 »,
    « 12/07/1959 », « 1959 ». Lève ValueError si la saisie n'est pas reconnue."""
    import re

    t = normalize(text or "").strip()
    if not t:
        return None
    m = re.fullmatch(r"(\d{4})[-/. ](\d{1,2})(?:[-/. ]\d{1,2})?", t)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
    else:
        m = re.fullmatch(r"(?:\d{1,2}[-/. ])?(\d{1,2})[-/. ](\d{4})", t)
        if m:
            mo, y = int(m.group(1)), int(m.group(2))
        else:
            m = re.fullmatch(r"(?:\d{1,2}(?:er)?\s+)?([a-z]+)\.?\s+(\d{4})", t)
            if m and m.group(1) in _MOIS_NORM:
                mo, y = _MOIS_NORM[m.group(1)], int(m.group(2))
            elif re.fullmatch(r"\d{4}", t):
                y, mo = int(t), None
            else:
                raise ValueError(text)
    if not 1900 <= y <= 2030 or (mo is not None and not 1 <= mo <= 12):
        raise ValueError(text)
    return f"{y}-{mo:02d}" if mo else str(y)


def same_person_name(dg: dict, nom: str, prenoms: str | None) -> bool:
    """Même nom et même premier prénom (sans accents ni casse)."""
    if normalize(dg.get("nom")) != normalize(nom):
        return False
    if not prenoms:
        return True
    want = normalize(split_prenoms(prenoms))
    have = normalize(dg.get("prenoms") or "").replace(",", " ").split()
    return bool(have) and have[0] == want


def identities(results: list[dict], nom: str, prenoms: str | None) -> list[dict]:
    """Regroupe les mandats trouvés par identité (nom, premier prénom, mois de naissance).
    Deux groupes distincts = au moins deux personnes différentes portant le même nom."""
    groups: dict[tuple, dict] = {}
    for company in results:
        for dg in company.get("dirigeants") or []:
            if dg.get("type_dirigeant") != "personne physique" or not same_person_name(dg, nom, prenoms):
                continue
            birth = (dg.get("date_de_naissance") or "")[:7] or None
            k = (normalize(dg.get("nom")), normalize(split_prenoms(dg.get("prenoms"))), birth)
            g = groups.setdefault(k, {
                "nom": dg.get("nom"), "prenoms": dg.get("prenoms"), "date_de_naissance": birth,
                "naissance": birth_label(birth), "label": person_label(dg.get("nom"), (dg.get("prenoms") or "").title()), "societes": [],
            })
            if any(s["siren"] == company.get("siren") for s in g["societes"]):
                continue
            g["societes"].append({
                "siren": company.get("siren"), "nom": company.get("nom_complet"), "qualite": dg.get("qualite"),
                "etat_administratif": company.get("etat_administratif"), "date_creation": company.get("date_creation"),
                "date_fermeture": company.get("date_fermeture"),
                "commune": (company.get("siege") or {}).get("libelle_commune"),
            })
    out = sorted(groups.values(), key=lambda g: -len(g["societes"]))
    for g in out:
        g["nb_societes"] = len(g["societes"])
        g["nb_actives"] = sum(1 for s in g["societes"] if s["etat_administratif"] == "A")
        communes = sorted({s["commune"] for s in g["societes"] if s.get("commune")})
        g["communes"] = communes[:6]
    return out


def _d(v) -> date | None:
    if not v:
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def activity_profile(data: dict, ident: dict) -> dict:
    """Activité réelle d'une société : dernier CA et résultat publiés, tranche d'effectif, code NAF, forme.
    « Sans activité apparente » = société active, dernier CA publié inférieur à 10 000 € et aucun salarié déclaré."""
    fin = latest_finances(data.get("finances_resume")) or (data.get("profil_mandat") or {}).get("finances")
    tranche = ident.get("tranche_effectif_salarie")
    lo, hi, label = TRANCHES_EFFECTIFS.get(tranche or "", (None, None, None))
    ca = (fin or {}).get("ca")
    sans_salarie = tranche in (None, "", "NN", "00")
    etat = ident.get("etat_administratif") or data.get("etat_administratif")
    return {
        "chiffre_affaires": ca, "resultat_net": (fin or {}).get("resultat_net"), "annee_comptes": (fin or {}).get("annee"),
        "effectif": label, "activite_principale": ident.get("activite_principale"), "nature_juridique": ident.get("nature_juridique"),
        "sans_activite_apparente": etat != "C" and ca is not None and ca < 10_000 and sans_salarie,
    }


def build_profile(db: Session, inv: Investigation, root: Entity) -> dict:
    """Fiche de la personne : chaque mandat qualifié (en cours ou passé, société active ou fermée,
    courte durée de vie, procédure collective), sanctions personnelles et risque d'homonymie."""
    ents = {e.id: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv.id))}
    rels = [r for r in db.scalars(select(Relation).where(Relation.investigation_id == inv.id))
            if r.source_id == root.id and r.kind in ("dirigeant", "ancien_dirigeant", "mention_bodacc") and r.target_id in ents]
    events = defaultdict(list)
    for ev in db.scalars(select(Event).where(Event.investigation_id == inv.id)):
        events[ev.entity_id].append(ev)
    pdata = root.data or {}
    birth = pdata.get("date_de_naissance")
    by_company: dict[str, dict] = {}
    for r in rels:
        e = ents[r.target_id]
        row = by_company.setdefault(e.id, {
            "entity_id": e.id, "siren": e.siren, "denomination": e.label, "fonctions": [], "sources": set(),
            "identite_confirmee": False, "naissance_registre": None, "periode": None, "source_ids": [],
        })
        d = r.data or {}
        if r.role and r.role not in row["fonctions"]:
            row["fonctions"].append(r.role)
        if r.kind == "dirigeant":
            row["sources"].add("RNE")
            row["en_fonction_registre"] = True
            row["identite_confirmee"] = row["identite_confirmee"] or bool(d.get("identite_confirmee", birth))
            row["naissance_registre"] = d.get("naissance_registre") or row["naissance_registre"]
        else:
            row["sources"].add("BODACC")
        if d.get("premiere_mention") or d.get("derniere_mention"):
            row["sources"].add("BODACC")
            row["periode"] = {"premiere_mention": d.get("premiere_mention"), "derniere_mention": d.get("derniere_mention"),
                              "dernier_statut": d.get("dernier_statut")}
            row["extraits"] = d.get("extraits") or []
        row["source_ids"] = sorted(set(row["source_ids"]) | set(r.source_ids or []))

    mandats = []
    for eid, row in by_company.items():
        e = ents[eid]
        data = e.data or {}
        ident = data.get("identite") or data.get("profil_mandat") or {}
        etat = ident.get("etat_administratif") or data.get("etat_administratif")
        created, closed = _d(ident.get("date_creation")), _d(ident.get("date_fermeture"))
        radiations = (data.get("bodacc") or {}).get("radiations") or []
        if not closed and etat == "C" and radiations:
            closed = _d(max(radiations))
        procs = [{"date": str(ev.date) if ev.date else None, "nature": ((ev.data or {}).get("jugement") or {}).get("nature")
                  or ev.description, "url": ev.url} for ev in sorted(events.get(eid, []), key=lambda x: x.date or date.min)
                 if ev.category == "bodacc_collective"]
        duree = (closed - created).days if created and closed else None
        dernier = (row.get("periode") or {}).get("dernier_statut")
        en_cours = bool(row.get("en_fonction_registre")) and etat != "C"
        row.update({
            "sources": sorted(row["sources"]),
            "etat_administratif": etat, "date_creation": str(created) if created else None,
            "date_fermeture": str(closed) if closed else None,
            "duree_vie_jours": duree, "courte_duree": duree is not None and duree < SHORT_LIFE_DAYS,
            "procedures": procs, "procedure_collective": bool(procs),
            "statut_mandat": "en cours" if en_cours else ("terminé (départ publié)" if dernier == "depart" else
                                                          "passé" if etat == "C" or not row.get("en_fonction_registre") else "en cours"),
            "a_confirmer": not row["identite_confirmee"],
        })
        row.update(activity_profile(data, ident))
        row.pop("en_fonction_registre", None)
        mandats.append(row)
    mandats.sort(key=lambda m: (m["statut_mandat"] != "en cours", not m["identite_confirmee"],
                                -(int((m["date_creation"] or "0000")[:4]))))

    confirmed = [m for m in mandats if m["identite_confirmee"]]
    stats = {
        "mandats": len(mandats), "confirmes": len(confirmed), "a_confirmer": len(mandats) - len(confirmed),
        "en_cours": sum(1 for m in mandats if m["statut_mandat"] == "en cours"),
        "passes": sum(1 for m in mandats if m["statut_mandat"] != "en cours"),
        "societes_fermees": sum(1 for m in mandats if m["etat_administratif"] == "C"),
        "courte_duree": sum(1 for m in mandats if m["courte_duree"]),
        "procedures_collectives": sum(1 for m in mandats if m["procedure_collective"]),
        "sans_activite": sum(1 for m in mandats if m.get("sans_activite_apparente")),
    }
    sanctions = ((pdata.get("sanctions_bodacc") or {}).get("resultats")) or []
    homonymie = homonym_assessment(pdata, mandats)
    return {"personne": {"nom": pdata.get("nom"), "prenoms": pdata.get("prenoms"), "date_de_naissance": birth,
                         "naissance": birth_label(birth)},
            "mandats": mandats, "stats": stats, "sanctions_bodacc": sanctions, "homonymie": homonymie,
            "identites_homonymes": pdata.get("identites_homonymes") or [],
            "participations": pdata.get("participations") or [],
            "mandats_electifs": pdata.get("mandats_electifs") or [], "hatvp_personnes": pdata.get("hatvp_personnes") or []}


def homonym_assessment(pdata: dict, mandats: list[dict]) -> dict:
    birth = pdata.get("date_de_naissance")
    others = [i for i in pdata.get("identites_homonymes") or [] if i.get("date_de_naissance") != birth]
    if not birth:
        niveau, texte = "eleve", ("Date de naissance non renseignée : les mandats ci-dessous peuvent appartenir à plusieurs "
                                  "personnes portant le même nom et le même prénom. Relancez la recherche en précisant le mois "
                                  "et l'année de naissance pour écarter les homonymes.")
        if len({m.get("naissance_registre") for m in mandats if m.get("naissance_registre")}) > 1:
            texte += " Plusieurs dates de naissance différentes figurent au registre : il s'agit de personnes distinctes."
    elif others:
        niveau, texte = "moyen", (f"{len(others)} autre(s) personne(s) portent le même nom et le même prénom avec une date de "
                                  "naissance différente : leurs mandats ont été écartés. Les mentions BODACC (sans date de "
                                  "naissance) restent à confirmer.")
    else:
        niveau, texte = "faible", ("Mandats du registre rapprochés par nom, prénom et mois de naissance. Les mentions BODACC "
                                   "(sans date de naissance) restent à confirmer.")
    return {"niveau": niveau, "texte": texte, "autres_identites": others[:10]}
