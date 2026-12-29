"""Score de risque global (0 à 100) d'une investigation, entièrement explicable.

Chaque signal a une force = poids de sa gravité × confiance × proximité avec la cible × ancienneté × concordance. Les
signaux se combinent sans s'additionner : chacun ne réduit que la marge restant jusqu'à 100. Dix petites anomalies ne
valent donc jamais un fait grave, et le détail (points par signal) retombe exactement sur le score.

Le même calcul, limité aux signaux d'une dimension, donne les quatre sous-scores. Le score global n'en est pas la somme.

Le score classe les dossiers à examiner. Il ne mesure ni une probabilité de fraude ni une culpabilité."""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date

from ..models import Entity, RedFlag

WEIGHT = {"critical": 0.60, "high": 0.30, "medium": 0.12, "low": 0.03, "info": 0.0}
# Distance à la cible : un signal sur une société liée compte, mais moins que sur la cible elle-même
PROXIMITY = {0: 1.0, 1: 0.5, 2: 0.25}
FAR = 0.12
REPEAT = 0.5        # même règle sur une autre entité : chaque répétition compte moitié moins que la précédente
CAP_MINOR = 40      # plafond tant qu'aucun signal n'est critique ou élevé
MAX_FORCE = 0.9     # aucun signal seul, même renforcé, ne mène à 100
LEVELS = ((75, "critique"), (50, "élevé"), (25, "modéré"), (0, "faible"))

# ------------------------------------------------------------------ dimensions
PENAL, GOUV, FIN, CONF = "penal", "gouvernance", "finances", "conformite"
DIMENSIONS = {PENAL: "Pénal et fraude", GOUV: "Gouvernance et mandats", FIN: "Santé financière et flux", CONF: "Conformité et sanctions"}
CODES = {
    PENAL: ("COMPTE_COURANT_DEBITEUR", "CAUTION_DONNEE", "CHARGES_EXTERNES_HAUSSE", "HOLDING_SANS_MOYENS", "DISTRIBUTION_CAPITAUX_INSUFFISANTS",
            "COMPTES_OUVERTURE_INCOHERENTS", "SOCIETE_CREEE_AUTOUR_PROCEDURE", "REPRISE_ACTIFS_SOCIETE_LIEE", "FONDS_CEDE_AVANT_PROCEDURE",
            "SIEGE_ET_DIRIGEANT_MODIFIES", "PROFIL_SOCIETE_EPHEMERE", "SOCIETES_EPHEMERES_DIRIGEANT", "CA_SANS_SALARIE_MAIN_OEUVRE",
            "FERMETURE_CAPITAUX_NEGATIFS", "APPORT_VALEUR_CONTESTEE", "ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS", "ELU_LIE_ATTRIBUTAIRE",
            "CARROUSEL_DIRIGEANT", "CARROUSEL_DOMICILIATION", "SCI_LIEE_AUTRE_DOSSIER", "SCI_MEME_ADRESSE", "DECISION_JUSTICE",
            "SOCIETE_RECENTE_CA_ELEVE", "INCOHERENCE_CA_EFFECTIF", "DONS_LIBERALITES"),
    GOUV: ("TURNOVER_DIRIGEANTS", "CHANGEMENT_CAC", "TRANSFERTS_SIEGE", "MULTI_MANDATS", "SOCIETES_DEFAILLANTES_DIRIGEANT", "ADRESSE_DOMICILIATION",
           "ADRESSE_COMMUNE_DIRIGEANTS", "ELU_DIRIGEANT", "ELU_ET_LOBBYISTE_ASSOCIES", "LOBBY_MARCHES_PUBLICS", "REPRESENTANT_INTERETS",
           "CONSEIL_UNIPERSONNEL", "STRUCTURE_COMPLEXE", "ANOMALIE_CHRONOLOGIQUE", "NOMINATIONS_AVANT_PROCEDURE", "MANDAT_EXPIRE",
           "REMPLACEMENT_COMPLET_DIRECTION", "CUMUL_MANDATS_SA", "ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT", "DETENTION_SOUS_SEUIL_RBE",
           "ASSOCIATION_DIRIGEANT_SOCIETE", "PONT_ENTRE_DOSSIERS", "PARTICIPATIONS_CIRCULAIRES", "PERSONNE_ACTES_HORS_REGISTRE",
           "REDUCTION_PUIS_AUGMENTATION"),
    FIN: ("PROCEDURE_COLLECTIVE", "PROCEDURE_COLLECTIVE_LIEE", "RADIATION", "DEGRADATION_CA", "PERTES_RECURRENTES", "AUTONOMIE_FAIBLE",
          "ENDETTEMENT_ELEVE", "CONTINUITE_EXPLOITATION", "CHARGES_EXCEPTIONNELLES_ELEVEES", "EXERCICE_ATYPIQUE", "DETTES_FISCALES_SOCIALES",
          "DETTES_FISCALES_TRESORERIE", "SUBVENTIONS_ELEVEES", "DISTRIBUTION_SUPERIEURE_RESULTAT", "FINANCEMENT_ASSOCIES_ELEVE",
          "CAPITAUX_PROPRES_MOITIE_CAPITAL", "AUTRES_CREANCES_HAUSSE", "TRESORERIE_NETTE_NEGATIVE", "BILAN_DESEQUILIBRE"),
    CONF: ("COMPTES_NON_DEPOSES", "DEPOT_TARDIF", "COMPTES_CONFIDENTIELS", "CAC_ABSENT_SEUILS", "RAPPORT_CAC_ABSENT", "CERTIFICATION_REFUSEE",
           "CERTIFICATION_RESERVES", "SIGNATURE_NON_IDENTIFIEE", "SANCTION_DIRIGEANT", "GEL_AVOIRS", "SANCTION_UE", "SANCTION_AMF",
           "SANCTION_H2A", "PRESSE_NEGATIVE", "APPORT_SANS_COMMISSAIRE", "APPORT_NATURE_IMPORTANT", "CAC_ACTIVITE_COMMERCIALE",
           "CAC_LIEN_DIRIGEANT", "CAC_INTERETS_COMMUNS", "ACTIVITE_REGLEMENTEE", "CONFIDENTIALITE_HORS_SEUILS", "OFFSHORE_LEAKS"),
}
DIMENSION = {code: dim for dim, codes in CODES.items() for code in codes}

# ------------------------------------------------------------------ ancienneté
# Faits datés dont l'effet s'éteint s'ils ne se reproduisent pas. Une situation toujours en cours (comptes non déposés,
# mandat échu…) ou une sanction n'y figure pas : son ancienneté ne l'atténue pas.
FADING = {"PROCEDURE_COLLECTIVE", "PROCEDURE_COLLECTIVE_LIEE", "CHANGEMENT_CAC", "NOMINATIONS_AVANT_PROCEDURE", "SIEGE_ET_DIRIGEANT_MODIFIES",
          "REPRISE_ACTIFS_SOCIETE_LIEE", "FONDS_CEDE_AVANT_PROCEDURE", "REMPLACEMENT_COMPLET_DIRECTION", "ANOMALIE_CHRONOLOGIQUE"}
# Constats comptables : régularisés seulement si des comptes plus récents sont connus et ne les reproduisent pas
FADING_ACCOUNTS = {"DEGRADATION_CA", "PERTES_RECURRENTES", "CHARGES_EXTERNES_HAUSSE", "CHARGES_EXCEPTIONNELLES_ELEVEES", "COMPTES_OUVERTURE_INCOHERENTS",
                   "DISTRIBUTION_CAPITAUX_INSUFFISANTS", "DISTRIBUTION_SUPERIEURE_RESULTAT", "AUTRES_CREANCES_HAUSSE", "DETTES_FISCALES_TRESORERIE",
                   "CERTIFICATION_REFUSEE", "CERTIFICATION_RESERVES", "RAPPORT_CAC_ABSENT", "CONTINUITE_EXPLOITATION", "DEPOT_TARDIF",
                   "TRESORERIE_NETTE_NEGATIVE", "BILAN_DESEQUILIBRE"}
AGE = ((10, 0.3), (5, 0.5), (3, 0.75))  # plus de N ans : coefficient
NOT_A_FACT = {"creation", "date_creation", "consulte_le", "date_naissance", "naissance", "debut_mandat"}

# ------------------------------------------------------------------ faisceaux d'indices
# (nom, indices : un code parmi chaque groupe). Trois indices ou deux seulement, sur la même période, renforcent leur poids.
CLUSTERS = (
    ("Holding sans moyens, charges externes en hausse et changement de commissaire aux comptes",
     (("HOLDING_SANS_MOYENS",), ("CHARGES_EXTERNES_HAUSSE",), ("CHANGEMENT_CAC", "CAC_ABSENT_SEUILS", "RAPPORT_CAC_ABSENT"))),
    ("Trésorerie tendue, sortie de fonds et comptes non publiés",
     (("DETTES_FISCALES_SOCIALES", "DETTES_FISCALES_TRESORERIE"), ("DISTRIBUTION_CAPITAUX_INSUFFISANTS", "DISTRIBUTION_SUPERIEURE_RESULTAT",
                                                                  "COMPTE_COURANT_DEBITEUR", "AUTRES_CREANCES_HAUSSE"),
      ("COMPTES_NON_DEPOSES", "CERTIFICATION_REFUSEE", "CERTIFICATION_RESERVES"))),
    ("Direction ou siège modifiés, procédure collective et société relais",
     (("NOMINATIONS_AVANT_PROCEDURE", "SIEGE_ET_DIRIGEANT_MODIFIES"), ("PROCEDURE_COLLECTIVE", "PROCEDURE_COLLECTIVE_LIEE"),
      ("SOCIETE_CREEE_AUTOUR_PROCEDURE", "REPRISE_ACTIFS_SOCIETE_LIEE", "FONDS_CEDE_AVANT_PROCEDURE", "CARROUSEL_DIRIGEANT"))),
)
BOOST = {3: 1.5, 2: 1.2}
PERIOD = 24  # mois


def level_of(score: float) -> str:
    return next(name for floor, name in LEVELS if score >= floor)


def proximity(ent: Entity | None) -> float:
    if ent is None or ent.is_root:
        return 1.0
    # Un dirigeant de la cible est collecté à la profondeur 0, comme elle ; il en reste distinct
    return PROXIMITY.get(max(ent.depth or 0, 1), FAR)


def fact_date(flag: RedFlag) -> date | None:
    """Date du fait le plus récent cité dans les justificatifs."""
    found: list[date] = []

    def visit(value, key=None):
        if isinstance(value, dict):
            for k, v in value.items():
                visit(v, k)
        elif isinstance(value, list):
            for v in value:
                visit(v, key)
        elif key not in NOT_A_FACT and isinstance(value, str) and re.match(r"\d{4}-\d{2}-\d{2}(?!\d)", value):
            try:
                found.append(date.fromisoformat(value[:10]))
            except ValueError:
                pass

    visit(flag.evidence or [])
    return max(found, default=None)


def ageing(flag: RedFlag, ent: Entity | None, today: date, last_accounts: date | None) -> float:
    """Décote d'un fait ancien et sans suite. Une société fermée n'a rien régularisé : pas de décote."""
    if flag.code not in FADING and flag.code not in FADING_ACCOUNTS:
        return 1.0
    data = (ent.data or {}) if ent is not None else {}
    if (data.get("identite") or data.get("profil_mandat") or {}).get("etat_administratif") == "C":
        return 1.0
    when = fact_date(flag)
    if when is None or (flag.code in FADING_ACCOUNTS and (last_accounts is None or last_accounts <= when)):
        return 1.0
    years = (today - when).days / 365.25
    return next((factor for limit, factor in AGE if years > limit), 1.0)


def concordance(flags: list[RedFlag]) -> tuple[dict[int, float], list[dict]]:
    """Coefficient des signaux qui concordent sur une même période, et faisceaux trouvés."""
    factors: dict[int, float] = {}
    found = []
    live = [f for f in flags if WEIGHT[f.severity] > 0]
    for name, groups in CLUSTERS:
        picks = [[(f, fact_date(f)) for f in live if f.code in g] for g in groups]
        dated = [d for p in picks for _, d in p if d]
        best: list[RedFlag] = []
        for ref in dated or [None]:  # une situation sans date (holding sans salarié) vaut pour toute période
            # Deux indices seulement : il faut deux dates, sinon rien ne dit qu'ils sont de la même période
            near = [[(f, d) for f, d in p if d is None or ref is None or 0 <= (ref - d).days <= PERIOD * 31] for p in picks]
            hit = [p for p in near if p]
            if len(hit) == 3 and dated or len(hit) == 2 and sum(any(d for _, d in p) for p in hit) == 2:
                if len(hit) > len({g for g in range(3) for f in best if f.code in groups[g]}):
                    best = [f for p in hit for f, _ in p]
        n = sum(any(f.code in g for f in best) for g in groups)
        if n >= 2:
            for f in best:
                factors[id(f)] = max(factors.get(id(f), 1.0), BOOST[n])
            found.append({"nom": name, "indices": n, "coefficient": BOOST[n], "signaux": list(dict.fromkeys(f.title for f in best))[:6]})
    return factors, found


def combine(flags: Iterable[RedFlag], by_id: dict[str, Entity] | None = None, today: date | None = None,
            last_accounts: dict[str, date] | None = None, boost: dict[int, float] | None = None) -> tuple[float, list[dict]]:
    """Score non plafonné et points de chaque signal, du plus lourd au plus léger."""
    items = []
    today = today or date.today()
    for f in flags:
        ent = by_id.get(f.entity_id) if by_id is not None else None
        near = proximity(ent) if by_id is not None else 1.0
        age = ageing(f, ent, today, (last_accounts or {}).get(f.entity_id)) if by_id is not None else 1.0
        up = (boost or {}).get(id(f), 1.0)
        items.append((min(MAX_FORCE, WEIGHT[f.severity] * f.confidence * near * age * up), near, age, up, f))
    items.sort(key=lambda x: (-x[0], x[4].code, x[4].title))
    margin, seen, out = 100.0, {}, []
    for force, near, age, up, f in items:
        rank = seen[f.code] = seen.get(f.code, -1) + 1
        points = margin * force * REPEAT ** rank
        margin -= points
        out.append({"flag_id": f.id, "code": f.code, "titre": f.title, "gravite": f.severity, "confiance": f.confidence,
                    "entity_id": f.entity_id, "proximite": near, "anciennete": age, "concordance": up, "repetition": rank,
                    "dimension": DIMENSION.get(f.code, GOUV), "points": points})
    return 100.0 - margin, out


def _capped(raw: float, flags: list[RedFlag]) -> float:
    return raw if any(f.severity in ("critical", "high") for f in flags) else min(raw, CAP_MINOR)


def entity_score(flags: Iterable[RedFlag]) -> float:
    """Score d'une société ou d'une personne prise seule, sur ses propres signaux (même échelle, même plafond)."""
    flags = list(flags)
    return round(_capped(combine(flags)[0], flags), 1)


def global_score(flags: Iterable[RedFlag], by_id: dict[str, Entity], missing: list[dict] | None = None, today: date | None = None,
                 last_accounts: dict[str, date] | None = None) -> dict:
    """Score de l'investigation, avec son détail. missing : sources essentielles sans données (le score est alors incomplet).
    last_accounts : clôture des derniers comptes connus de chaque entité, pour reconnaître une anomalie régularisée."""
    flags = list(flags)
    boost, clusters = concordance(flags)
    raw, items = combine(flags, by_id, today, last_accounts, boost)
    value = _capped(raw, flags)
    score = round(value)
    for it in items:  # détail ramené au plafond le cas échéant : la somme reste égale au score
        it["points"] = round(it["points"] * value / raw, 1) if raw else 0.0
        it["entite"] = by_id[it["entity_id"]].label if it["entity_id"] in by_id else None
    dims = []
    for key, name in DIMENSIONS.items():
        mine = [f for f in flags if DIMENSION.get(f.code, GOUV) == key]
        sub = round(_capped(combine(mine, by_id, today, last_accounts, boost)[0], mine))
        dims.append({"id": key, "nom": name, "score": sub, "niveau": level_of(sub), "signaux": sum(1 for f in mine if WEIGHT[f.severity] > 0)})
    counted = [it for it in items if it["points"] > 0]
    top = list({it["code"]: it for it in reversed(counted)}.values())  # le plus lourd de chaque règle
    top.sort(key=lambda it: -it["points"])
    return {"score": score, "niveau": level_of(score), "plafonne": raw > value,
            "incomplet": bool(missing), "sources_manquantes": [s["nom"] for s in missing or []],
            "dimensions": dims, "faisceaux": clusters,
            "facteurs": [{k: it[k] for k in ("flag_id", "titre", "gravite", "points", "dimension", "entite")} for it in top[:3]],
            "signaux": counted, "sans_effet": len(items) - len(counted)}
