"""Historique des sociétés : état conservé d'un passage à l'autre et journal des changements.

À chaque passage (fin d'investigation, vérification de surveillance), l'état comparable de chaque société
(dénomination, forme, activité, état, siège, dirigeants, capital, procédures collectives, comptes déposés,
radiations) est enregistré dans un instantané (CompanySnapshot). Il est comparé à l'état connu
précédemment ; chaque différence devient une ligne du journal des changements (CompanyChange) et, si la
société est surveillée, une alerte.

Règles de comparaison (fonctions pures, testées) :
- un champ inconnu lors d'un passage (None : source indisponible, BODACC partiel…) n'est jamais comparé ;
  l'état de référence d'un champ est sa dernière valeur connue ;
- les listes (procédures, comptes, radiations) sont cumulatives : seule une nouvelle entrée est signalée,
  car une vérification de surveillance ne relit que les annonces BODACC récentes ;
- le premier passage d'une société sert de référence et ne produit aucun changement."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Alert, CompanyChange, CompanySnapshot, Watch
from .qualify import normalize

PROCEDURE_FAMILIES = {"collective", "conciliation", "retablissement_professionnel"}
SCALARS = ("denomination", "forme_juridique", "activite", "etat", "siege", "capital", "dirigeants")
LISTS = ("procedures", "depots_comptes", "radiations")
ETATS = {"A": "active", "C": "cessée"}
REFERENCE_DEPTH = 30  # instantanés relus pour reconstituer la dernière valeur connue de chaque champ


# ------------------------------------------------------------------ construction de l'état
def officer_set(dirigeants: list[dict]) -> dict[str, str]:
    """Clé stable par dirigeant -> libellé lisible (nom, prénom, qualité)."""
    out = {}
    for d in dirigeants or []:
        if d.get("type_dirigeant") == "personne morale":
            name = d.get("denomination") or d.get("siren") or "?"
            key = f"pm:{d.get('siren') or normalize(name)}"
        else:
            name = f"{(d.get('prenoms') or '').split(' ')[0]} {d.get('nom') or ''}".strip()
            key = f"pp:{normalize(d.get('nom'))}|{normalize((d.get('prenoms') or '').split(' ')[0])}|{(d.get('date_de_naissance') or '')[:7]}"
        out[key] = f"{name} ({d.get('qualite') or 'dirigeant'})"
    return out


def _capital(annonces: list[dict] | None) -> dict | None:
    """Dernier capital publié au BODACC (avec la date et l'annonce qui le portent)."""
    for a in sorted(annonces or [], key=lambda x: x.get("date") or "", reverse=True):
        raw = a.get("capital")
        if raw in (None, ""):
            continue
        try:
            value = float(str(raw).replace(" ", "").replace("\u00a0", "").replace(",", "."))
        except ValueError:
            continue
        return {"montant": value, "date": a.get("date"), "url": a.get("url")}
    return None


def build_state(company: dict | None, annonces: list[dict] | None, bodacc: str = "complet") -> dict:
    """État comparable d'une société.

    company : fiche de l'Annuaire des entreprises (format brut de l'API, ou celui stocké par l'investigation) ;
    annonces : annonces BODACC déjà analysées (parse_announcement), ou None si le BODACC n'a pas été lu ;
    bodacc : étendue de la lecture du BODACC —
      « complet » : tout l'historique (société enquêtée, première vérification de surveillance) ;
      « recent » : annonces publiées depuis le passage précédent (vérification de surveillance) ;
      « procedures » : procédures et radiations seulement (sociétés liées d'une investigation).
    Une liste n'est comparée que si la référence a été lue en entier au moins une fois (clé « complet ») :
    sinon des annonces anciennes paraîtraient nouvelles."""
    state: dict = {k: None for k in SCALARS + LISTS}
    state["complet"] = []
    if company:
        siege = company.get("siege") or {}
        state.update(
            denomination=company.get("nom_complet") or None,
            forme_juridique=company.get("nature_juridique") or None,
            activite=company.get("activite_principale") or None,
            etat=company.get("etat_administratif") or None,
            siege=({"siret": siege.get("siret"), "adresse": siege.get("adresse"),
                    "commune": siege.get("libelle_commune") or siege.get("commune")}
                   if (siege.get("siret") or siege.get("adresse")) else None),
            dirigeants=officer_set(company.get("dirigeants") or []),
        )
    if annonces is not None:
        if bodacc != "procedures":  # le dernier capital publié n'est fiable que si toutes les familles ont été lues
            state["capital"] = _capital(annonces)
            state["depots_comptes"] = sorted({a["date_cloture_comptes"] for a in annonces if a.get("date_cloture_comptes")})
        state["procedures"] = [
            {"id": a.get("id"), "date": a.get("date"), "nature": (a.get("jugement") or {}).get("nature") or a.get("famille_lib"),
             "url": a.get("url")} for a in annonces if a.get("famille") in PROCEDURE_FAMILIES]
        state["radiations"] = [{"id": a.get("id"), "date": a.get("date"), "url": a.get("url")}
                               for a in annonces if a.get("famille") == "radiation"]
        state["complet"] = {"complet": list(LISTS), "procedures": ["procedures", "radiations"]}.get(bodacc, [])
    return state


def state_from_entity(data: dict, annonces: list[dict] | None, bodacc: str = "complet") -> dict | None:
    """État d'une société à partir des données d'une entité d'investigation (Entity.data)."""
    ident = data.get("identite")
    if not ident:
        return None
    siege = data.get("siege") or {}
    company = {**ident, "dirigeants": data.get("dirigeants_source") or [],
               "siege": {"siret": siege.get("siret"), "adresse": siege.get("adresse"), "commune": siege.get("commune")}}
    return build_state(company, annonces, bodacc)


# ------------------------------------------------------------------ comparaison
def _id(item: dict) -> str:
    return str(item.get("id") or f"{item.get('date')}|{item.get('nature')}")


def merge_reference(states: list[dict]) -> dict:
    """État de référence : dernière valeur connue de chaque champ ; listes cumulées. states : du plus récent au plus ancien."""
    ref: dict = {}
    for k in SCALARS:
        ref[k] = next((s[k] for s in states if s.get(k) is not None), None)
    for k in LISTS:
        known = [s[k] for s in states if s.get(k) is not None]
        if not known:
            ref[k] = None
            continue
        if k == "depots_comptes":
            ref[k] = sorted({d for lst in known for d in lst})
        else:
            seen, merged = set(), []
            for lst in known:
                for it in lst:
                    if _id(it) not in seen:
                        seen.add(_id(it))
                        merged.append(it)
            ref[k] = sorted(merged, key=lambda x: x.get("date") or "")
    ref["complet"] = sorted({k for s in states for k in (s.get("complet") or [])})
    return ref


def cumulate(ref: dict, current: dict) -> dict:
    """État enregistré : l'état courant, dont les listes intègrent les entrées déjà connues."""
    out = {**current, "complet": sorted(set(ref.get("complet") or []) | set(current.get("complet") or []))}
    for k in LISTS:
        if current.get(k) is None:
            continue
        out[k] = merge_reference([current, {k: ref.get(k)}])[k]
    return out


def _fmt_eur(v: float) -> str:
    return f"{v:,.2f}".rstrip("0").rstrip(".").replace(",", "\u202f") + " €"


def _fr(d: str | None) -> str:
    """AAAA-MM-JJ -> JJ/MM/AAAA (inchangé sinon)."""
    if d and len(d) >= 10 and d[4] == "-" and d[7] == "-":
        return f"{d[8:10]}/{d[5:7]}/{d[:4]}"
    return d or "?"


def _siege_label(s: dict) -> str:
    return ", ".join(x for x in (s.get("adresse"), s.get("commune")) if x) or (f"SIRET {s.get('siret')}" if s.get("siret") else "?")


def diff_states(ref: dict, cur: dict) -> list[dict]:
    """Changements entre l'état de référence et l'état courant (champs inconnus ignorés)."""
    if not ref:
        return []
    out: list[dict] = []

    def both(k):
        return ref.get(k) is not None and cur.get(k) is not None

    if both("denomination") and normalize(ref["denomination"]) != normalize(cur["denomination"]):
        out.append({"kind": "denomination", "severity": "medium", "title": "Changement de dénomination",
                    "before": ref["denomination"], "after": cur["denomination"],
                    "detail": f"{ref['denomination']} → {cur['denomination']}"})
    if both("forme_juridique") and str(ref["forme_juridique"]) != str(cur["forme_juridique"]):
        out.append({"kind": "forme_juridique", "severity": "medium", "title": "Changement de forme juridique",
                    "before": ref["forme_juridique"], "after": cur["forme_juridique"],
                    "detail": f"Catégorie juridique {ref['forme_juridique']} → {cur['forme_juridique']}"})
    if both("activite") and ref["activite"] != cur["activite"]:
        out.append({"kind": "activite", "severity": "low", "title": "Changement d'activité principale",
                    "before": ref["activite"], "after": cur["activite"], "detail": f"NAF {ref['activite']} → {cur['activite']}"})
    if both("etat") and ref["etat"] != cur["etat"]:
        out.append({"kind": "etat", "severity": "high",
                    "title": "Entreprise cessée" if cur["etat"] == "C" else "Changement d'état administratif",
                    "before": ref["etat"], "after": cur["etat"],
                    "detail": f"{ETATS.get(ref['etat'], ref['etat'])} → {ETATS.get(cur['etat'], cur['etat'])}"})
    if both("siege"):
        old, new = ref["siege"], cur["siege"]
        if old.get("siret") and new.get("siret") and old["siret"] != new["siret"]:
            out.append({"kind": "siege", "severity": "medium", "title": "Transfert du siège social",
                        "before": old, "after": new, "detail": f"{_siege_label(old)} → {_siege_label(new)}"})
        elif old.get("adresse") and new.get("adresse") and normalize(old["adresse"]) != normalize(new["adresse"]):
            out.append({"kind": "siege", "severity": "low", "title": "Adresse du siège modifiée",
                        "before": old, "after": new, "detail": f"{_siege_label(old)} → {_siege_label(new)}"})
    if both("dirigeants"):
        old, new = ref["dirigeants"], cur["dirigeants"]
        gone = [old[k] for k in old if k not in new]
        came = [new[k] for k in new if k not in old]
        if gone or came:
            parts = ([f"arrivée : {', '.join(came)}"] if came else []) + ([f"départ : {', '.join(gone)}"] if gone else [])
            out.append({"kind": "dirigeants", "severity": "medium", "title": "Changement de dirigeants",
                        "before": sorted(old.values()), "after": sorted(new.values()), "detail": " ; ".join(parts)})
    if both("capital") and abs(ref["capital"]["montant"] - cur["capital"]["montant"]) >= 0.01:
        a, b = ref["capital"]["montant"], cur["capital"]["montant"]
        out.append({"kind": "capital", "severity": "high" if b < a else "medium",
                    "title": "Réduction de capital" if b < a else "Augmentation de capital",
                    "before": a, "after": b, "url": cur["capital"].get("url"),
                    "detail": f"{_fmt_eur(a)} → {_fmt_eur(b)}" + (f" (BODACC du {_fr(cur['capital']['date'])})" if cur["capital"].get("date") else "")})
    complete = set(ref.get("complet") or [])
    if cur.get("procedures") is not None and "procedures" in complete:
        known = {_id(p) for p in ref.get("procedures") or []}
        for p in cur["procedures"]:
            if _id(p) not in known:
                out.append({"kind": "procedure", "severity": "high", "title": f"Procédure : {p.get('nature') or 'procédure collective'}",
                            "before": None, "after": p, "url": p.get("url"),
                            "detail": f"Publiée au BODACC le {_fr(p.get('date'))}"})
    if cur.get("radiations") is not None and "radiations" in complete:
        known = {_id(r) for r in ref.get("radiations") or []}
        for r in cur["radiations"]:
            if _id(r) not in known:
                out.append({"kind": "radiation", "severity": "high", "title": "Radiation publiée au BODACC",
                            "before": None, "after": r, "url": r.get("url"), "detail": f"Publiée le {_fr(r.get('date'))}"})
    if cur.get("depots_comptes") is not None and "depots_comptes" in complete:
        new_dep = sorted(set(cur["depots_comptes"]) - set(ref["depots_comptes"]))
        for d in new_dep:
            out.append({"kind": "depot_comptes", "severity": "info", "title": "Nouveaux comptes déposés",
                        "before": (ref.get("depots_comptes") or [None])[-1], "after": d,
                        "detail": f"Exercice clos le {_fr(d)}"})
    return out


# ------------------------------------------------------------------ persistance
def reference_for(db: Session, siren: str) -> tuple[dict, CompanySnapshot | None]:
    snaps = list(db.scalars(select(CompanySnapshot).where(CompanySnapshot.siren == siren)
                            .order_by(CompanySnapshot.taken_at.desc()).limit(REFERENCE_DEPTH)))
    if not snaps:
        return {}, None
    return merge_reference([s.state or {} for s in snaps]), snaps[0]


def record(db: Session, siren: str, state: dict, origin: str, investigation_id: str | None = None,
           label: str | None = None, alert_watch: bool = True) -> list[CompanyChange]:
    """Enregistre l'instantané, compare à l'état connu et inscrit les changements au journal.
    Si la société est surveillée (et alert_watch), chaque changement devient aussi une alerte. Ne valide pas la session."""
    ref, previous = reference_for(db, siren)
    items = diff_states(ref, state)
    now = datetime.now(timezone.utc)
    snap = CompanySnapshot(siren=siren, label=(label or state.get("denomination") or siren)[:300], origin=origin,
                           investigation_id=investigation_id, taken_at=now, state=cumulate(ref, state))
    db.add(snap)
    db.flush()
    changes = []
    watch = db.scalar(select(Watch).where(Watch.siren == siren)) if alert_watch and items else None
    for it in items:
        c = CompanyChange(siren=siren, label=snap.label, origin=origin, investigation_id=investigation_id, detected_at=now,
                          snapshot_id=snap.id, previous_snapshot_id=previous.id if previous else None,
                          previous_at=previous.taken_at if previous else None, **{k: it.get(k) for k in
                          ("kind", "severity", "title", "detail", "url", "before", "after")})
        db.add(c)
        changes.append(c)
        if watch:
            db.add(Alert(watch_id=watch.id, kind=it["kind"], severity=it["severity"], title=it["title"],
                         detail=(it.get("detail") or "") + (" (détecté par une investigation)" if origin == "enquete" else ""),
                         url=it.get("url")))
    db.flush()
    return changes


def change_out(c: CompanyChange) -> dict:
    return {"id": c.id, "siren": c.siren, "label": c.label, "origin": c.origin, "investigation_id": c.investigation_id,
            "detected_at": c.detected_at, "previous_at": c.previous_at, "kind": c.kind, "severity": c.severity,
            "title": c.title, "detail": c.detail, "url": c.url, "before": c.before, "after": c.after}


def snapshot_out(s: CompanySnapshot) -> dict:
    st = s.state or {}
    return {"id": s.id, "siren": s.siren, "label": s.label, "origin": s.origin, "investigation_id": s.investigation_id,
            "taken_at": s.taken_at, "state": {**st, "dirigeants": sorted((st.get("dirigeants") or {}).values())
                                              if st.get("dirigeants") is not None else None}}
