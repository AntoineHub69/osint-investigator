"""Moteur de détection des signaux d'alerte (red flags).

Chaque règle est déterministe, documentée, et produit : un niveau de gravité, un
niveau de confiance (0-1), des éléments justificatifs (evidence) et les identifiants
des SourceRecord utilisées. L'IA n'intervient pas dans la détection : elle ne fait que
commenter les signaux, ce qui garantit leur reproductibilité."""
import logging
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import Document, Entity, Event, Financial, Investigation, RedFlag, Relation
from . import scoring, sources
from .cross_rules import RULES_CROSS, cross_flags
from .financial import comparable_rows
from .global_index import index_dossier
from .legal import CONTROLS_VERSION
from .legality import RULES_LEGALITY, _is_cac, legality_flags
from .normalize import TRANCHES_EFFECTIFS
from .offshore import offshore_flags
from .qualify import normalize

log = logging.getLogger(__name__)

RULES_DOC = {
    "PROCEDURE_COLLECTIVE": "Procédure collective publiée au BODACC (sauvegarde, redressement, liquidation).",
    "PROCEDURE_COLLECTIVE_LIEE": "Procédure collective visant une société liée (dirigeant commun, holding, filiale).",
    "RADIATION": "Société radiée ou cessée selon Sirene/BODACC.",
    "TURNOVER_DIRIGEANTS": "Au moins 3 annonces de modification de l'administration en 36 mois.",
    "COMPTES_NON_DEPOSES": "Aucun dépôt des comptes publié au BODACC pour au moins un des 2 derniers exercices attendus.",
    "CHANGEMENT_CAC": "Plusieurs changements de commissaire aux comptes publiés au BODACC.",
    "TRANSFERTS_SIEGE": "Au moins 2 transferts de siège en 36 mois.",
    "MULTI_MANDATS": "Dirigeant cumulant un nombre élevé de mandats.",
    "SOCIETES_DEFAILLANTES_DIRIGEANT": "Dirigeant lié à plusieurs sociétés en procédure collective ou radiées.",
    "ADRESSE_DOMICILIATION": "Siège chez un domiciliataire, ou partagé avec au moins 5 sociétés sans domiciliataire identifié.",
    "ADRESSE_COMMUNE_DIRIGEANTS": "Sociétés à la même adresse que la cible ayant un dirigeant commun ou du même nom de famille.",
    "ELU_DIRIGEANT": "Dirigeant du réseau titulaire d'un mandat électif en cours (nom, prénom et mois de naissance).",
    "ELU_MARCHES_PUBLICS": "Élu dirigeant d'une société titulaire de marchés publics passés par sa collectivité ou un acheteur de son territoire.",
    "ELU_ACHETEUR_MARCHES": "Dirigeant d'une société attributaire figurant parmi les élus de la collectivité acheteuse (liste de l'Annuaire).",
    "LOBBY_MARCHES_PUBLICS": "Société attributaire de marchés publics inscrite à la HATVP, cliente ou dirigée par un représentant d'intérêts.",
    "REPRESENTANT_INTERETS": "Société du réseau inscrite au répertoire des représentants d'intérêts (HATVP).",
    "ELU_ET_LOBBYISTE_ASSOCIES": "Un élu et un représentant d'intérêts (ou son dirigeant ou collaborateur) dirigent la même société.",
    "CONSEIL_UNIPERSONNEL": "SASU ou EURL de conseil sans salarié affichant un chiffre d'affaires élevé (création près d'un scrutin signalée).",
    "STRUCTURE_COMPLEXE": "Chaîne de personnes morales dirigeantes (holding de holding) ou détention circulaire.",
    "DEGRADATION_CA": "Baisse du chiffre d'affaires supérieure à 30 % sur un exercice.",
    "PERTES_RECURRENTES": "Résultat net négatif sur au moins 2 exercices consécutifs.",
    "AUTONOMIE_FAIBLE": "Autonomie financière (capitaux propres / total bilan) inférieure à 10 % ou négative.",
    "ENDETTEMENT_ELEVE": "Taux d'endettement supérieur à 200 %.",
    "INCOHERENCE_CA_EFFECTIF": "Chiffre d'affaires par salarié atypique au regard de la tranche d'effectif.",
    "ANOMALIE_CHRONOLOGIQUE": "Incohérence de dates (annonce postérieure à la radiation, dépôt avant création…).",
    "SOCIETE_RECENTE_CA_ELEVE": "Société de moins de 2 ans affichant un chiffre d'affaires élevé.",
    "PRESSE_NEGATIVE": "Mentions médiatiques à connotation contentieuse (simples mentions, non des décisions).",
    "DECISION_JUSTICE": "Décision de justice publiée mentionnant l'entreprise.",
    "CAC_ABSENT_SEUILS": "Deux des trois seuils de nomination obligatoire d'un commissaire aux comptes dépassés, sans CAC identifié dans les registres.",
    "RAPPORT_CAC_ABSENT": "Comptes déposés dont le texte ne contient pas de rapport du commissaire aux comptes alors qu'un CAC est attendu.",
    "CERTIFICATION_REFUSEE": "Refus ou impossibilité de certifier, ou opinion défavorable, dans le rapport du CAC déposé.",
    "CERTIFICATION_RESERVES": "Certification avec réserve(s) dans le rapport du CAC déposé.",
    "CONTINUITE_EXPLOITATION": "Incertitude sur la continuité d'exploitation ou procédure d'alerte mentionnée dans les comptes.",
    "SIGNATURE_NON_IDENTIFIEE": "Rapport du CAC présent mais aucun bloc de signature (lieu, date, signataire, signature électronique) détecté.",
    "DONS_LIBERALITES": "Mentions de dons, mécénat, libéralités ou abandons de créances dans les comptes déposés.",
    "CHARGES_EXCEPTIONNELLES_ELEVEES": "Charges exceptionnelles sur opérations de gestion élevées (peuvent inclure dons, libéralités, pénalités).",
    "COMPTES_CONFIDENTIELS": "Comptes ou rapport du CAC déposés sous option de confidentialité.",
    "DEPOT_TARDIF": "Comptes déposés plus de 8 mois après la clôture (délai légal : 7 mois).",
    "EXERCICE_ATYPIQUE": "Durée d'exercice différente de 12 mois.",
    "SANCTION_DIRIGEANT": "Jugement de faillite personnelle ou d'interdiction de gérer publié au BODACC au nom d'un dirigeant.",
    "REPRISE_ACTIFS_SOCIETE_LIEE": "Fonds ou actifs repris (plan de cession, vente de fonds) par une société du même réseau.",
    "NOMINATIONS_AVANT_PROCEDURE": "Changement de dirigeants dans les 6 mois précédant une procédure collective.",
    "GEL_AVOIRS": "Société ou personne du réseau inscrite au registre national des gels des avoirs (DG Trésor).",
    "SANCTION_UE": "Société ou personne du réseau inscrite sur la liste consolidée des sanctions financières de l'Union européenne.",
    "SANCTION_AMF": "Société ou personne du réseau visée par une décision de la Commission des sanctions de l'AMF ou une transaction homologuée.",
    "SANCTION_H2A": "Commissaire aux comptes, dirigeant ou société du dossier cité dans une décision de sanction de la H2A (ex-H3C).",
    "SOCIETES_EPHEMERES_DIRIGEANT": "Personne ayant dirigé au moins 2 sociétés fermées moins de 3 ans après leur création.",
    "DETTES_FISCALES_SOCIALES": "Dettes fiscales et sociales en forte hausse ou élevées au regard du chiffre d'affaires.",
    "SUBVENTIONS_ELEVEES": "Subventions d'exploitation reçues (liasse) d'au moins 50 000 € et 10 % du chiffre d'affaires.",
    "DISTRIBUTION_SUPERIEURE_RESULTAT": "Sortie de capitaux propres (dividendes estimés) supérieure au bénéfice de l'exercice précédent, ou pendant des pertes.",
    "FINANCEMENT_ASSOCIES_ELEVE": "Emprunts et dettes financières divers (comptes courants d'associés notamment) supérieurs à 30 % du bilan.",
    "BILAN_DESEQUILIBRE": "Total de l'actif différent du total du passif dans les comptes déposés.",
    "TRESORERIE_NETTE_NEGATIVE": "Fonds de roulement et trésorerie nette négatifs sur les deux derniers exercices.",
    "CONFIDENTIALITE_HORS_SEUILS": "Compte de résultat déclaré confidentiel alors que le bilan et l'effectif dépassent les seuils des petites entreprises.",
    "OFFSHORE_LEAKS": "Nom identique à une fiche de la base Offshore Leaks (ICIJ) liée à la France. Homonymie à lever.",
    **RULES_LEGALITY,
    **RULES_CROSS,
}


class FlagBuilder:
    def __init__(self, inv: Investigation):
        self.inv = inv
        self.items: list[RedFlag] = []
        self.skipped: list[dict] = []  # contrôles interrompus par une donnée inexploitable

    def add(self, code, category, severity, confidence, title, description, entity=None, evidence=None, sources=None):
        self.items.append(RedFlag(
            investigation_id=self.inv.id, entity_id=entity.id if entity else None, code=code, category=category,
            severity=severity, confidence=round(confidence, 2), title=title, description=description,
            evidence=evidence or [], source_ids=sorted({s for s in (sources or []) if s}),
        ))


    def guard(self, label: str, entity: Entity | None, rule, *args) -> None:
        """Exécute un contrôle. Une donnée inexploitable n'interrompt que ce contrôle, qui est noté comme non évalué ;
        les signaux déjà trouvés sont conservés. Une erreur de base de données reste une vraie erreur."""
        try:
            rule(self, *args)
        except SQLAlchemyError:
            raise
        except Exception as exc:
            log.exception("Contrôle « %s » interrompu", label)
            self.skipped.append({"controle": label, "entite": entity.label if entity else None, "erreur": f"{type(exc).__name__}: {exc}"[:200]})


NOTE_HOMONYMES = " Date de naissance non précisée : des homonymes peuvent être comptés."
# Formes tenues de déposer leurs comptes au greffe : commandites par actions, SARL, SA, SAS, société européenne.
# Une société civile ou une association n'en publie pas au BODACC ; une SNC seulement si tous ses associés sont des sociétés.
FORMES_DEPOT_COMPTES = ("53", "54", "55", "56", "57", "58")


def _identity(ent: Entity) -> tuple[dict, dict]:
    data = ent.data or {}
    return data.get("identite") or {}, data.get("bodacc") or {}


def _maybe_namesakes(person: Entity) -> bool:
    return not (person.data or {}).get("date_de_naissance")


def _d(value) -> date | None:
    if not value:
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _months_between(a: date, b: date) -> int:
    return abs((a.year - b.year) * 12 + a.month - b.month)


def store_score(db: Session, inv: Investigation, flags: list[RedFlag], by_id: dict[str, Entity], today: date | None = None) -> None:
    accounts = {eid: end for eid, end in db.execute(select(Financial.entity_id, func.max(Financial.fiscal_year_end))
                                                    .where(Financial.investigation_id == inv.id).group_by(Financial.entity_id))}
    detail = scoring.global_score(flags, by_id, sources.missing(inv.sources_state), today, accounts)
    root = next((e for e in by_id.values() if e.is_root), None)
    skipped = (((root.data if root else None) or {}).get("controles_legaux") or {}).get("non_evalues") or []
    detail["controles_interrompus"] = list(dict.fromkeys(s["controle"] for s in skipped))
    inv.risk_score, inv.risk_detail = detail["score"], detail


def backfill_scores(db: Session) -> int:
    """Score des investigations terminées avant sa forme actuelle (quatre dimensions), à partir de leurs signaux déjà enregistrés."""
    ids = [i for i, detail in db.execute(select(Investigation.id, Investigation.risk_detail).where(Investigation.status == "done"))
           if "dimensions" not in (detail or {})]
    for inv_id in ids:
        by_id = {e.id: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
        store_score(db, db.get(Investigation, inv_id), list(db.scalars(select(RedFlag).where(RedFlag.investigation_id == inv_id))), by_id)
        db.commit()
        db.expunge_all()  # mémoire limitée : un dossier à la fois
    return len(ids)


def collective_flags(fb: FlagBuilder, ent: Entity, evs: list[Event], linked_surely: bool):
    """Procédures collectives."""
    procs = [ev for ev in evs if ev.category == "bodacc_collective"]
    if procs:
        last = max(procs, key=lambda e: e.date or date.min)
        fb.add(
            "PROCEDURE_COLLECTIVE" if ent.is_root else "PROCEDURE_COLLECTIVE_LIEE", "juridique",
            "critical" if ent.is_root else "high", 0.95 if linked_surely else 0.5,
            f"Procédure collective : {ent.label}",
            f"{len(procs)} annonce(s) de procédure collective au BODACC, la plus récente le {last.date}"
            f" : {last.description or ''}"[:600]
            + ("" if linked_surely else NOTE_HOMONYMES),
            ent, [{"date": str(p.date), "texte": p.description, "url": p.url} for p in procs[:10]],
            [p.source_id for p in procs],
        )


def closure_flags(fb: FlagBuilder, ent: Entity, evs: list[Event]):
    """Radiation ou cessation."""
    ident, bod = _identity(ent)
    closed, struck = ident.get("etat_administratif") == "C", [x for x in map(_d, bod.get("radiations") or []) if x]
    if not closed and not struck:
        return
    evidence = [{"etat_administratif": ident.get("etat_administratif"), "radiations": bod.get("radiations")}]
    if ident.get("etat_administratif") == "A":
        # Toujours active : un transfert de siège radie la société de son ancien greffe, et ses annonces continuent ensuite
        last = max(struck)
        if any(ev.date and ev.date > last and ev.category.startswith("bodacc_") and ev.category != "bodacc_radiation" for ev in evs) \
                or any((_d(x) or last) > last for x in bod.get("depots_comptes") or []):
            return
        fb.add("RADIATION", "juridique", "low", 0.5, f"Radiation publiée, société toujours active à l'INSEE : {ent.label}",
               f"Radiation(s) BODACC : {', '.join(bod['radiations'])}, sans annonce postérieure. Il peut s'agir d'un transfert de siège vers un "
               "autre greffe ou d'une radiation d'office : vérifier l'immatriculation actuelle.", ent, evidence, ent.source_ids)
        return
    fb.add("RADIATION", "juridique", "medium" if ent.is_root else "low", 0.9, f"Société cessée ou radiée : {ent.label}",
           f"État administratif : {ident.get('etat_administratif') or '?'} ; radiation(s) BODACC : "
           f"{', '.join(bod.get('radiations') or []) or 'aucune'} ; date de fermeture : {ident.get('date_fermeture') or '-'}.",
           ent, evidence, ent.source_ids)


def turnover_flags(fb: FlagBuilder, ent: Entity, evs: list[Event], today: date):
    """Turnover des dirigeants (BODACC, modifications portant sur l'administration)."""
    admin_changes = [
        ev for ev in evs if ev.category == "bodacc_modification" and "administration" in normalize(ev.description)
    ]
    recent = [ev for ev in admin_changes if ev.date and (today - ev.date).days <= 3 * 365]
    if len(recent) >= 3:
        fb.add("TURNOVER_DIRIGEANTS", "gouvernance", "high" if len(recent) >= 5 else "medium", 0.85,
               f"Changements fréquents de dirigeants ({len(recent)} en 36 mois)",
               "Les annonces BODACC de modification de l'administration sont nombreuses sur la période récente.",
               ent, [{"date": str(e.date), "texte": e.description, "url": e.url} for e in recent],
               [e.source_id for e in recent])


def auditor_change_flags(fb: FlagBuilder, ent: Entity):
    """Changements de commissaire aux comptes."""
    cac_seq = []
    for g in (ent.data or {}).get("gouvernance") or []:
        cacs = sorted({normalize(r["nom"]) for r in g.get("roles") or [] if r.get("nom") and "commissaire" in normalize(r.get("role"))
                       and "suppleant" not in normalize(r.get("role"))})
        if cacs:
            cac_seq.append((g.get("date"), tuple(cacs), g.get("url")))
    changes = [cac_seq[i] for i in range(1, len(cac_seq)) if cac_seq[i][1] != cac_seq[i - 1][1]]
    if len(changes) >= 2:
        fb.add("CHANGEMENT_CAC", "gouvernance", "medium", 0.75, f"Changements de commissaire aux comptes ({len(changes)})",
               "La désignation du commissaire aux comptes titulaire a changé à plusieurs reprises selon le BODACC.",
               ent, [{"date": c[0], "cac": list(c[1]), "url": c[2]} for c in changes], ent.source_ids)


def seat_flags(fb: FlagBuilder, ent: Entity, today: date):
    """Transferts de siège."""
    _, bod = _identity(ent)
    transferts = [d for d in bod.get("transferts_siege") or [] if _d(d) and (today - _d(d)).days <= 3 * 365]
    if len(transferts) >= 2:
        fb.add("TRANSFERTS_SIEGE", "gouvernance", "medium", 0.8, f"Transferts de siège répétés ({len(transferts)} en 36 mois)",
               "Des transferts de siège fréquents peuvent traduire une instabilité ou une recherche de juridiction.",
               ent, [{"date": d} for d in transferts], ent.source_ids)


def filing_flags(fb: FlagBuilder, ent: Entity, today: date):
    """Absence de dépôt des comptes."""
    ident, bod = _identity(ent)
    # « Aucun dépôt trouvé » suppose d'avoir lu le BODACC, et une société tenue de déposer ses comptes au greffe
    # (par sa forme, ou parce qu'elle l'a déjà fait, comme les coopératives agricoles)
    must_publish = "depots_comptes" in bod and bool(
        bod["depots_comptes"] or str(ident.get("nature_juridique") or "55")[:2] in FORMES_DEPOT_COMPTES)
    created = _d(ident.get("date_creation"))
    if ent.is_root and created and must_publish and ident.get("etat_administratif") == "A" and (today - created).days > 2 * 365:
        deposits = {_d(x).year for x in bod.get("depots_comptes") or [] if _d(x)}
        expected = [today.year - 2, today.year - 1] if today.month >= 9 else [today.year - 3, today.year - 2]
        expected = [y for y in expected if y > created.year]
        missing = [y for y in expected if y not in deposits]
        if missing:
            fb.add("COMPTES_NON_DEPOSES", "financier", "high" if len(missing) == len(expected) else "medium", 0.6,
                   f"Absence de dépôt des comptes publiée pour {', '.join(map(str, missing))}",
                   "Aucune annonce BODACC de dépôt des comptes n'a été trouvée pour ces exercices. À vérifier : "
                   "décalage de publication, clôture décalée, comptes déposés sous une autre forme.",
                   ent, [{"exercices_avec_depot": sorted(deposits), "exercices_attendus": expected}], ent.source_ids)


def chronology_flags(fb: FlagBuilder, ent: Entity, evs: list[Event]):
    """Anomalies chronologiques."""
    ident, bod = _identity(ent)
    created = _d(ident.get("date_creation"))
    rad = [_d(x) for x in bod.get("radiations") or [] if _d(x)]
    if rad:
        last_rad = max(rad)
        after = [ev for ev in evs if ev.date and ev.date > last_rad and ev.category.startswith("bodacc_")
                 and ev.category not in ("bodacc_radiation", "bodacc_collective")]
        if after and ident.get("etat_administratif") == "C":
            fb.add("ANOMALIE_CHRONOLOGIQUE", "chronologie", "medium", 0.6, "Annonces postérieures à la radiation",
                   f"{len(after)} annonce(s) publiée(s) après la radiation du {last_rad}.",
                   ent, [{"date": str(e.date), "titre": e.title, "url": e.url} for e in after[:10]], [e.source_id for e in after])
    if created:
        before = [ev for ev in evs if ev.date and ev.category.startswith("bodacc_") and ev.date < created.replace(day=1)
                  and ev.category not in ("bodacc_creation", "bodacc_immatriculation")]
        if before and (created - min(e.date for e in before)).days > 60:
            fb.add("ANOMALIE_CHRONOLOGIQUE", "chronologie", "low", 0.4, "Annonces antérieures à la date de création",
                   "Des annonces BODACC précèdent la date de création Sirene (reprise d'activité, changement de forme ou erreur de registre).",
                   ent, [{"date": str(e.date), "titre": e.title} for e in before[:5]], [e.source_id for e in before])


def finance_flags(fb: FlagBuilder, ent: Entity, rows: list[Financial]):
    """Évolution et structure des comptes publiés."""
    rows, _ = comparable_rows(rows)
    weight = 1.0 if ent.is_root else 0.6
    for prev, cur in zip(rows, rows[1:]):
        a, b = prev.metrics.get("chiffre_d_affaires"), cur.metrics.get("chiffre_d_affaires")
        if a and b is not None and a > 100_000 and (b - a) / a <= -0.30:
            fb.add("DEGRADATION_CA", "financier", "high" if (b - a) / a <= -0.5 else "medium", 0.9 * weight,
                   f"Chute du chiffre d'affaires de {abs((b - a) / a) * 100:.0f} % ({cur.fiscal_year_end.year}) – {ent.label}",
                   f"CA passé de {a:,.0f} € à {b:,.0f} € entre les exercices clos le {prev.fiscal_year_end} et le {cur.fiscal_year_end}.".replace(",", " "),
                   ent, [{"exercice": str(prev.fiscal_year_end), "ca": a}, {"exercice": str(cur.fiscal_year_end), "ca": b}],
                   [prev.source_id, cur.source_id])
    losses = [r for r in rows if (r.metrics.get("resultat_net") or 0) < 0]
    streak, best = 0, 0
    for r in rows:
        streak = streak + 1 if (r.metrics.get("resultat_net") or 0) < 0 else 0
        best = max(best, streak)
    if best >= 2:
        fb.add("PERTES_RECURRENTES", "financier", "high" if best >= 3 else "medium", 0.9 * weight,
               f"Pertes sur {best} exercices consécutifs – {ent.label}", "Résultat net négatif de manière répétée.",
               ent, [{"exercice": str(r.fiscal_year_end), "resultat_net": r.metrics.get("resultat_net")} for r in losses],
               [r.source_id for r in losses])
    last = rows[-1]
    af = last.metrics.get("autonomie_financiere")
    if af is not None and af < 10:
        fb.add("AUTONOMIE_FAIBLE", "financier", "high" if af < 0 else "medium", 0.85 * weight,
               f"Autonomie financière faible ({af:.1f} %) – {ent.label}",
               "Capitaux propres faibles ou négatifs rapportés au total du bilan (dernier exercice disponible).",
               ent, [{"exercice": str(last.fiscal_year_end), "autonomie_financiere": af}], [last.source_id])
    te = last.metrics.get("taux_d_endettement")
    if te is not None and te > 200:
        fb.add("ENDETTEMENT_ELEVE", "financier", "medium", 0.8 * weight, f"Endettement élevé ({te:.0f} %) – {ent.label}",
               "Taux d'endettement (dettes financières / capitaux propres) supérieur à 200 %.",
               ent, [{"exercice": str(last.fiscal_year_end), "taux_d_endettement": te}], [last.source_id])
    ident = (ent.data or {}).get("identite") or {}
    tranche = TRANCHES_EFFECTIFS.get(ident.get("tranche_effectif_salarie") or "")
    ca = last.metrics.get("chiffre_d_affaires")
    if ent.is_root and tranche and ca:
        lo, hi, label = tranche
        if lo == 0 and hi == 0 and ca > 2_000_000:
            fb.add("INCOHERENCE_CA_EFFECTIF", "coherence", "medium", 0.55, "CA élevé sans salarié déclaré",
                   f"CA de {ca:,.0f} € pour une tranche « {label} » (Sirene, {ident.get('annee_tranche_effectif_salarie') or '?'})."
                   " Possible société de négoce, holding ou sous-traitance intégrale — à vérifier.".replace(",", " "),
                   ent, [{"ca": ca, "tranche": label}], [last.source_id, *ent.source_ids])
        elif lo and hi and ca / max(hi, 1) > 3_000_000:
            fb.add("INCOHERENCE_CA_EFFECTIF", "coherence", "low", 0.45, "CA par salarié atypique",
                   f"CA de {ca:,.0f} € pour la tranche « {label} », soit plus de 3 M€ par salarié.".replace(",", " "),
                   ent, [{"ca": ca, "tranche": label}], [last.source_id, *ent.source_ids])
        elif hi and lo and lo >= 50 and ca / lo < 20_000:
            fb.add("INCOHERENCE_CA_EFFECTIF", "coherence", "low", 0.45, "CA par salarié anormalement bas",
                   f"CA de {ca:,.0f} € pour la tranche « {label} ».".replace(",", " "),
                   ent, [{"ca": ca, "tranche": label}], [last.source_id, *ent.source_ids])
    created = _d(ident.get("date_creation"))
    if ent.is_root and created and ca and (last.fiscal_year_end - created).days < 730 and ca > 5_000_000:
        fb.add("SOCIETE_RECENTE_CA_ELEVE", "coherence", "medium", 0.6, "Société récente au chiffre d'affaires élevé",
               f"CA de {ca:,.0f} € moins de 2 ans après la création ({created}).".replace(",", " "),
               ent, [{"ca": ca, "date_creation": str(created)}], [last.source_id])


def person_flags(fb: FlagBuilder, person: Entity, rels: list[Relation], by_id: dict[str, Entity], failing: set):
    """Mandats multiples, sociétés défaillantes ou éphémères d'une même personne."""
    n = len({r.target_id for r in rels})
    # Sans date de naissance, les mandats de plusieurs homonymes peuvent être mélangés
    unsure = _maybe_namesakes(person)
    k = 0.5 if unsure else 1.0
    note = NOTE_HOMONYMES if unsure else ""
    if n >= 8:
        fb.add("MULTI_MANDATS", "reseau", "medium" if n < 20 or unsure else "high", 0.7 * k, f"{person.label} : {n} mandats identifiés",
               "Nombre élevé de mandats sociaux (identifiés par nom, prénom et mois de naissance)." + note, person,
               [{"societe": by_id[r.target_id].label, "siren": by_id[r.target_id].siren, "role": r.role} for r in rels[:30]],
               [s for r in rels for s in r.source_ids])
    bad = [by_id[r.target_id] for r in rels if r.target_id in failing or
           ((by_id[r.target_id].data or {}).get("identite") or {}).get("etat_administratif") == "C"]
    bad_proc = [b for b in bad if b.id in failing]
    if len(bad_proc) >= 2:
        fb.add("SOCIETES_DEFAILLANTES_DIRIGEANT", "reseau", "medium" if unsure else "high", 0.8 * k,
               f"{person.label} : {len(bad_proc)} sociétés en procédure collective",
               "Le dirigeant est ou a été lié à plusieurs sociétés ayant fait l'objet d'une procédure collective." + note,
               person, [{"societe": b.label, "siren": b.siren} for b in bad_proc], [s for b in bad_proc for s in b.source_ids])
    ephemeral = []
    for tid in {r.target_id for r in rels}:
        c = by_id[tid]
        ci = (c.data or {}).get("identite") or (c.data or {}).get("profil_mandat") or {}
        c0, c1 = _d(ci.get("date_creation")), _d(ci.get("date_fermeture"))
        if ci.get("etat_administratif") == "C" and c0 and c1 and 0 <= (c1 - c0).days < 3 * 365:
            ephemeral.append({"societe": c.label, "siren": c.siren, "creation": str(c0), "fermeture": str(c1),
                              "duree_mois": round((c1 - c0).days / 30.4), "_src": c.source_ids or []})
    if len(ephemeral) >= 2:
        fb.add("SOCIETES_EPHEMERES_DIRIGEANT", "reseau", "high" if len(ephemeral) >= 4 and not unsure else "medium", 0.7 * k,
               f"{person.label} : {len(ephemeral)} sociétés de courte durée (moins de 3 ans)",
               "Création puis fermeture rapide de plusieurs sociétés : schéma parfois associé aux sociétés éphémères "
               "(dettes fiscales et sociales laissées impayées). Peut aussi s'expliquer par des projets abandonnés." + note,
               person, [{k: v for k, v in x.items() if k != "_src"} for x in sorted(ephemeral, key=lambda x: x["creation"])],
               [s for x in ephemeral for s in x["_src"]])


def structure_flags(fb: FlagBuilder, root: Entity, relations: list[Relation], by_id: dict[str, Entity]):
    """Structure complexe : chaînes de personnes morales dirigeantes, et boucles (A dirige B, B dirige C, C dirige A)."""
    parents = defaultdict(set)  # société -> ses dirigeants personnes morales
    for r in relations:
        if r.kind == "dirigeant_pm" and r.source_id in by_id and r.target_id in by_id:
            parents[r.target_id].add(r.source_id)
    srcs = [s for r in relations if r.kind == "dirigeant_pm" for s in r.source_ids or []]

    depth, path, loop = {}, [], None  # profondeur déjà calculée de chaque société, chemin en cours, première boucle trouvée

    def climb(node: str) -> int:
        nonlocal loop
        path.append(node)
        best = 0
        for parent in sorted(parents.get(node, ())):
            if parent in path:
                loop = loop or path[path.index(parent):]
            else:
                best = max(best, 1 + (depth[parent] if parent in depth else climb(parent)))
        path.pop()
        depth[node] = best
        return best

    levels = climb(root.id)
    if loop:
        names = [by_id[i].label for i in loop]
        fb.add("STRUCTURE_COMPLEXE", "reseau", "high", 0.7, "Direction circulaire entre sociétés",
               "Chaque société est dirigée par la suivante, et la dernière par la première : " + " ← ".join([*names, names[0]])
               + ". Personne physique responsable et contrôle réel à identifier.",
               root, [{"boucle": [{"societe": by_id[i].label, "siren": by_id[i].siren} for i in loop]}], srcs)
    elif levels >= 2:
        fb.add("STRUCTURE_COMPLEXE", "reseau", "medium", 0.7, f"Chaîne de {levels} niveaux de personnes morales dirigeantes",
               "Les dirigeants de l'entreprise sont eux-mêmes des sociétés dirigées par d'autres sociétés.", root, [{"niveaux": levels}], srcs)


def press_flags(fb: FlagBuilder, root: Entity | None, docs: list[Document]):
    """Presse et décisions de justice."""
    neg = [d for d in docs if d.kind == "presse" and d.qualification == "mention_mediatique" and d.homonym_risk != "eleve"]
    if neg:
        kw = Counter(k for d in neg for k in (d.data or {}).get("keywords", []))
        fb.add("PRESSE_NEGATIVE", "presse", "medium" if len(neg) >= 3 else "low", 0.4,
               f"{len(neg)} article(s) de presse à connotation contentieuse",
               "Simples mentions médiatiques (pas des décisions de justice). Mots-clés : "
               + ", ".join(f"{k} ({v})" for k, v in kw.most_common(6)) + ". Vérifier les homonymes.",
               root, [{"titre": d.title, "url": d.url, "date": str(d.date), "homonymie": d.homonym_risk} for d in neg[:15]],
               [d.source_id for d in neg])
    decisions = [d for d in docs if d.kind == "decision" and d.homonym_risk != "eleve"]
    if decisions:
        fb.add("DECISION_JUSTICE", "judiciaire", "medium", 0.6, f"{len(decisions)} décision(s) de justice mentionnant l'entreprise",
               "Décisions publiques Judilibre. Qualification : " + ", ".join(sorted({d.qualification or '?' for d in decisions})),
               root, [{"titre": d.title, "url": d.url, "date": str(d.date), "qualification": d.qualification} for d in decisions[:15]],
               [d.source_id for d in decisions])


def sanction_flags(fb: FlagBuilder, d: Document, by_id: dict[str, Entity]):
    """Gels des avoirs, sanctions de l'UE, de la H2A et de l'AMF."""
    ent = by_id.get(d.entity_id)
    is_person = bool(ent and ent.kind == "person")
    sure = d.homonym_risk == "faible"
    if d.qualification == "gel_avoirs":
        fb.add("GEL_AVOIRS", "sanctions", "critical" if sure else "high", 0.9 if sure else 0.5,
               f"Gel des avoirs : {ent.label if ent else d.title}",
               ("Date de naissance concordante : correspondance très probable. " if sure and is_person else
                "Correspondance sur le nom uniquement : vérifier l'identité (date et lieu de naissance, nationalité). ")
               + "Toute mise à disposition de fonds à une personne gelée est interdite.",
               ent, [{"titre": d.title, "url": d.url, "motifs": (d.excerpt or "")[:300],
                      "fondements": (d.data or {}).get("fondements")}], [d.source_id])
    elif d.qualification == "sanction_ue":
        dd = d.data or {}
        fb.add("SANCTION_UE", "sanctions", "critical" if sure else "high", 0.9 if sure else 0.5,
               f"Sanction de l'UE : {ent.label if ent else d.title} (liste consolidée, réf. {dd.get('ref')})",
               ("Date de naissance concordante : correspondance très probable. " if sure and is_person else
                "Correspondance sur le nom uniquement : vérifier l'identité (date et lieu de naissance, nationalité, alias). ")
               + "Gel des fonds et interdiction de mise à disposition de fonds ou de ressources économiques dans toute l'UE.",
               ent, [{"titre": d.title, "url": d.url, "programmes": dd.get("programmes"), "naissances": dd.get("naissances"),
                      "nationalites": dd.get("nationalites")}], [d.source_id])
    elif (d.qualification or "").startswith(("sanction_h2a", "decision_h2a")):
        if d.qualification != "sanction_h2a":
            return  # mise hors de cause, sursis à statuer : information, pas un signal
        role = (d.data or {}).get("role") or ""
        fb.add("SANCTION_H2A", "sanctions", "medium" if is_person or not sure else "high", 0.4 if is_person or not sure else 0.8,
               f"Sanction H2A : {ent.label if ent else d.title} ({role})" if role else f"Sanction H2A : {d.title}",
               (d.excerpt or "") + (" — Nom cité sans date de naissance : homonymie possible, lire la décision." if is_person else ""),
               ent, [{"titre": d.title, "url": d.url, "date": str(d.date), "decision_pdf": (d.data or {}).get("pdf")}],
               [d.source_id])
    else:
        fb.add("SANCTION_AMF", "sanctions", "high" if sure and not is_person else "medium", 0.8 if sure else 0.4,
               f"{d.title}",
               (d.excerpt or "") + (" — Personne citée sans date de naissance : homonymie possible, lire la décision."
                                    if is_person else "" if sure else
                                    " — La dénomination n'apparaît que dans un nom plus long (filiale ou homonyme) : à vérifier.")
               # L'AMF publie un montant et des thèmes par décision, même quand elle vise plusieurs personnes
               + " — Le montant et le manquement sont ceux de toute la décision : lire la part propre à chaque personne sanctionnée.",
               ent, [{"titre": d.title, "url": d.url, "date": str(d.date), "decision_pdf": (d.data or {}).get("pdf")}],
               [d.source_id])


def detect_red_flags(db: Session, inv: Investigation, today: date | None = None) -> list[RedFlag]:
    today = today or date.today()
    db.execute(delete(RedFlag).where(RedFlag.investigation_id == inv.id))
    entities = list(db.scalars(select(Entity).where(Entity.investigation_id == inv.id)))
    by_id = {e.id: e for e in entities}
    relations = list(db.scalars(select(Relation).where(Relation.investigation_id == inv.id)))
    events = list(db.scalars(select(Event).where(Event.investigation_id == inv.id)))
    fins = list(db.scalars(select(Financial).where(Financial.investigation_id == inv.id)))
    docs = list(db.scalars(select(Document).where(Document.investigation_id == inv.id)))
    root = next((e for e in entities if e.is_root), None)
    fb = FlagBuilder(inv)

    events_by_entity, fins_by_entity, person_companies = defaultdict(list), defaultdict(list), defaultdict(list)
    for ev in events:
        events_by_entity[ev.entity_id].append(ev)
    for f in fins:
        fins_by_entity[f.entity_id].append(f)
    # Dirigeants personnes physiques. Un commissaire aux comptes contrôle ses clients, il ne les dirige pas.
    run_by = defaultdict(list)
    for r in relations:
        if r.kind == "dirigeant" and r.source_id in by_id and r.target_id in by_id and by_id[r.source_id].kind == "person" and not _is_cac(r.role):
            person_companies[r.source_id].append(r)
            run_by[r.target_id].append(by_id[r.source_id])

    for ent in (e for e in entities if e.kind == "company"):
        evs = events_by_entity.get(ent.id, [])
        # Reliée au dossier par le seul nom d'une personne sans date de naissance : peut-être la société d'un homonyme
        surely = ent.is_root or not run_by[ent.id] or not all(_maybe_namesakes(p) for p in run_by[ent.id])
        fb.guard("procédures collectives", ent, collective_flags, ent, evs, surely)
        fb.guard("radiation", ent, closure_flags, ent, evs)
        if not ent.is_root and not _identity(ent)[1]:
            continue
        fb.guard("changements de dirigeants", ent, turnover_flags, ent, evs, today)
        fb.guard("changements de commissaire aux comptes", ent, auditor_change_flags, ent)
        fb.guard("transferts de siège", ent, seat_flags, ent, today)
        fb.guard("dépôt des comptes", ent, filing_flags, ent, today)
        fb.guard("chronologie", ent, chronology_flags, ent, evs)
    for ent_id, rows in fins_by_entity.items():
        if ent_id in by_id:
            fb.guard("comptes", by_id[ent_id], finance_flags, by_id[ent_id], rows)
    failing = {e.entity_id for e in events if e.category == "bodacc_collective"}
    for pid, rels in person_companies.items():
        fb.guard("mandats", by_id[pid], person_flags, by_id[pid], rels, by_id, failing)

    if root:
        fb.guard("adresse", root, address_flags, root, relations)
    for e in entities:
        fb.guard("société de conseil unipersonnelle", e, consulting_flags, [e], relations)
    fb.guard("élus, marchés publics et représentants d'intérêts", root, public_role_flags, root, entities, relations)
    if root:
        fb.guard("structure", root, structure_flags, root, relations, by_id)
    fb.guard("presse et justice", root, press_flags, root, docs)
    for d in docs:
        if d.kind == "sanction" and d.homonym_risk != "eleve":
            fb.guard("sanctions", by_id.get(d.entity_id), sanction_flags, d, by_id)

    fb.guard("fuites offshore", root, offshore_flags, docs, by_id)

    # Société recherchée, et sociétés liées dont les comptes détaillés ont été obtenus au passage
    for ent in entities:
        if ent.kind == "company" and (ent.is_root or (ent.data or {}).get("comptes_inpi")):
            fb.guard("comptes déposés", ent, audit_accounts, ent, relations, fins_by_entity.get(ent.id, []))
    fb.guard("légalité", root, legality_flags, root, entities, relations, events, fins, today)
    index_dossier(db, inv, entities, relations, events)
    cross_flags(fb, db, inv, entities, root)
    if root:
        fb.guard("pistes", root, leads_flags, db, inv, root)

    for f in fb.items:
        db.add(f)
    db.flush()  # identifiants des signaux, repris dans le détail du score
    per_entity = defaultdict(list)
    for f in fb.items:
        per_entity[f.entity_id].append(f)
    for e in entities:
        e.risk_score = scoring.entity_score(per_entity.get(e.id, []))
    if root:
        root.data = {**(root.data or {}), "controles_legaux": {"version": CONTROLS_VERSION, "date": today.isoformat(), "non_evalues": fb.skipped}}
    store_score(db, inv, fb.items, by_id, today)
    db.commit()
    return fb.items


# ---------------------------------------------------------------- audit des comptes déposés (INPI)
# Scrutins nationaux et locaux (premier tour) : repères pour les sociétés créées juste avant ou après une élection
ELECTIONS = [("2012-04-22", "présidentielle"), ("2012-06-10", "législatives"), ("2014-03-23", "municipales"),
             ("2014-05-25", "européennes"), ("2015-03-22", "départementales"), ("2015-12-06", "régionales"),
             ("2017-04-23", "présidentielle"), ("2017-06-11", "législatives"), ("2019-05-26", "européennes"),
             ("2020-03-15", "municipales"), ("2021-06-20", "régionales et départementales"), ("2022-04-10", "présidentielle"),
             ("2022-06-12", "législatives"), ("2024-06-09", "européennes"), ("2024-06-30", "législatives"),
             ("2026-03-15", "municipales")]
NAF_CONSEIL = {"70.22Z": "conseil pour les affaires et la gestion", "70.21Z": "conseil en relations publiques",
               "73.20Z": "études de marché et sondages", "74.90B": "activités spécialisées, scientifiques et techniques diverses"}
UNIPERSONNEL = {"5720": "SASU", "5498": "EURL"}


def near_election(created: date | None, months: int = 6) -> dict | None:
    if not created:
        return None
    best = None
    for d, label in ELECTIONS:
        e = date.fromisoformat(d)
        delta = round((created - e).days / 30.4)
        if abs(delta) <= months and (best is None or abs(delta) < abs(best["ecart_mois"])):
            best = {"scrutin": label, "date": d, "ecart_mois": delta}
    return best


def consulting_flags(fb: FlagBuilder, ents: list[Entity], relations: list[Relation]):
    """Société unipersonnelle de conseil sans salarié au chiffre d'affaires élevé : schéma à vérifier (pantouflage,
    rémunération déguisée, financement politique), qui peut aussi être un consultant indépendant très demandé."""
    from .normalize import latest_finances

    # Sociétés du réseau seulement : la cible et les sociétés reliées par un dirigeant ou une participation,
    # pas les simples voisines d'adresse
    network = {x for r in relations if r.kind != "adresse_partagee" for x in (r.source_id, r.target_id)}
    for e in ents:
        if e.kind != "company" or not (e.is_root or e.id in network):
            continue
        data = e.data or {}
        ident = data.get("identite") or data.get("profil_mandat") or {}
        forme = UNIPERSONNEL.get(str(ident.get("nature_juridique") or ""))
        naf = ident.get("activite_principale")
        if not forme or naf not in NAF_CONSEIL or ident.get("tranche_effectif_salarie") not in (None, "", "NN", "00"):
            continue
        fin = latest_finances(data.get("finances_resume")) or (data.get("profil_mandat") or {}).get("finances") or {}
        ca = fin.get("ca")
        if not ca or ca < 150_000:
            continue
        created = _d(ident.get("date_creation"))
        elec = near_election(created)
        young = created and fin.get("annee") and fin["annee"] - created.year <= 2
        severity = "medium" if ca >= 500_000 or elec or young else "low"
        detail = (f"{forme} ({NAF_CONSEIL[naf]}, NAF {naf}) sans salarié déclaré, chiffre d'affaires de {_fmt(ca)} en {fin.get('annee')}"
                  + (f", créée le {created}" if created else "") + ".")
        if elec:
            when = "avant" if elec["ecart_mois"] < 0 else "après"
            detail += f" Création {abs(elec['ecart_mois'])} mois {when} les {elec['scrutin']} du {elec['date']}."
        detail += (" Le chiffre d'affaires d'une société sans salarié rémunère essentiellement son dirigeant : identifier les "
                   "clients (marchés publics, annexes des comptes, presse) et le parcours du dirigeant (fonctions publiques, mandats).")
        fb.add("CONSEIL_UNIPERSONNEL", "conflit_interets", severity, 0.5, f"{e.label} : société de conseil unipersonnelle à {_fmt(ca)} de CA",
               detail, e, [{"forme": forme, "naf": naf, "ca": ca, "annee": fin.get("annee"), "date_creation": str(created) if created else None,
                            "scrutin_proche": elec}], e.source_ids)


MANDATE_RANK = {"Député": 0, "Sénateur": 1, "Député européen": 2, "Maire": 3, "Conseiller régional": 4,
                "Conseiller départemental": 5, "Membre d'une assemblée de collectivité": 6, "Conseiller communautaire": 7,
                "Conseiller d'arrondissement": 8, "Conseiller municipal": 9}


def _territory_words(m: dict) -> list[str]:
    """Noms de territoire comparables à un nom d'acheteur public (« Commune de Lyon », « Département du Rhône »)."""
    import re as _re

    t = (m.get("territoire") or "").split(" (")[0]
    core = normalize(t)
    core = _re.sub(r"\b(cc|ca|cu|communaute de communes|communaute d agglomeration|metropole)\b", " ", core.replace("'", " "))
    core = _re.sub(r"\s+", " ", core.replace("-", " ")).strip()
    return [core] if len(core) >= 4 else []


def public_role_flags(fb: FlagBuilder, root: Entity | None, ents: list[Entity], relations: list[Relation]):
    by_id = {e.id: e for e in ents}
    directors = defaultdict(list)  # société -> dirigeants (personnes et personnes morales)
    for r in relations:
        if r.kind in ("dirigeant", "dirigeant_pm", "ancien_dirigeant") and r.source_id in by_id and r.target_id in by_id:
            directors[r.target_id].append((by_id[r.source_id], r))
    elected = {e.id: e for e in ents if e.kind == "person" and (e.data or {}).get("mandats_electifs")}

    buyers = []
    if root is not None and root.kind == "company":
        rd = root.data or {}
        buyers = [(m.get("acheteur_nom") or "", m) for m in ((rd.get("decp") or {}).get("marches") or [])]
        buyers += [(a.get("acheteur") or "", a) for a in ((rd.get("boamp") or {}).get("avis") or [])]
    commande = ((root.data or {}).get("commande_publique") or {}).get("acheteurs") if root is not None else None

    for pid, p in elected.items():
        mandats = sorted(p.data["mandats_electifs"], key=lambda m: MANDATE_RANK.get(m["mandat"], 50))
        societes = [by_id[r.target_id] for r in relations if r.source_id == pid and r.kind in ("dirigeant", "ancien_dirigeant")
                    and r.target_id in by_id]
        labels = "; ".join(f"{m['mandat']}" + (f" ({m['fonction']})" if m.get("fonction") and m["mandat"] != "Maire" else "")
                           + (f" – {m['territoire']}" if m.get("territoire") else "") for m in mandats[:4])
        private = [x for x in societes if not _public_body(x)]
        fb.add("ELU_DIRIGEANT", "conflit_interets", "medium" if private else "info", 0.85,
               f"{p.label} : mandat électif en cours ({mandats[0]['mandat']})",
               f"{labels}. Rapprochement sur le nom, le premier prénom et le mois de naissance publiés au RNE (Répertoire national "
               f"des élus, ministère de l'Intérieur). Mandats sociaux dans le réseau : {', '.join(s.label for s in societes[:6]) or 'aucun'}. "
               + ("Ces mandats concernent des organismes publics ou associatifs, souvent exercés au titre du mandat électif. "
                  if societes and not private else "")
               + "Un mandat électif n'interdit pas d'être dirigeant : vérifier les déclarations d'intérêts (HATVP) et les décisions "
               "prises par la collectivité au profit de ces sociétés.",
               p, [{k: m.get(k) for k in ("mandat", "fonction", "territoire", "debut_mandat", "date_naissance")} for m in mandats[:6]],
               p.source_ids)
        if root is not None and any(x.id == root.id for x in private) and buyers and not commande:
            # Investigations antérieures (sans acheteurs identifiés) et avis BOAMP : rapprochement sur le nom du territoire
            hits = []
            for m in mandats:
                for w in _territory_words(m):
                    for name, b in buyers:
                        if f" {w} " in f" {normalize(name).replace('-', ' ')} ":
                            hits.append({"mandat": mandate_text(m), "acheteur": name, "objet": (b.get("objet") or "")[:160],
                                         "date": b.get("datenotification") or b.get("date"), "montant": b.get("montant"), "url": b.get("url")})
            if hits:
                fb.add("ELU_MARCHES_PUBLICS", "conflit_interets", "high", 0.6,
                       f"Marchés publics d'un acheteur du territoire de {p.label}",
                       f"{p.label} dirige la société et détient un mandat sur un territoire dont un acheteur lui a attribué un ou "
                       "plusieurs marchés (rapprochement sur le nom du territoire). À vérifier : participation de l'élu à la "
                       "décision (prise illégale d'intérêts, art. 432-12 du code pénal), déport, déclaration d'intérêts.",
                       root, hits[:10], [*p.source_ids, *root.source_ids])

    if commande:
        contract_flags(fb, ents, relations, by_id, commande)

    for e in ents:
        if e.kind == "company" and (e.data or {}).get("hatvp"):
            h = e.data["hatvp"]
            if h.get("client_de"):
                fb.add("REPRESENTANT_INTERETS", "conflit_interets", "info", 0.9, f"{e.label} : cliente de représentant(s) d'intérêts",
                       f"Déclarée comme cliente au répertoire de la HATVP par : {', '.join(h.get('clients_de') or [h['client_de']])}. "
                       "Elle fait donc mener des actions d'influence auprès de responsables publics pour son compte.", e, [h], e.source_ids)
            else:
                fb.add("REPRESENTANT_INTERETS", "conflit_interets", "info", 0.95, f"{e.label} : représentant d'intérêts inscrit à la HATVP",
                       "Société inscrite au répertoire des représentants d'intérêts" + (f" ({h['categorie']})" if h.get("categorie") else "")
                       + " : elle déclare des actions d'influence auprès de responsables publics. Le détail de ses activités déclarées "
                       "figure sur le site de la HATVP.", e, [h], e.source_ids)

    for cid, ds in directors.items():
        company = by_id[cid]
        elus = [p for p, _ in ds if p.id in elected]
        lobby = [(x, "société inscrite") for x, _ in ds if x.kind == "company" and (x.data or {}).get("hatvp")
                 and not x.data["hatvp"].get("client_de")]
        lobby += [(x, f"{(x.data['hatvp_personnes'][0]['role'])} de {x.data['hatvp_personnes'][0]['organisation']}")
                  for x, _ in ds if x.kind == "person" and (x.data or {}).get("hatvp_personnes") and x.id not in {p.id for p in elus}]
        if (company.data or {}).get("hatvp") and not company.data["hatvp"].get("client_de"):
            lobby.append((company, "la société elle-même est inscrite"))
        if elus and lobby:
            certain = any(x.kind == "company" for x, _ in lobby)  # société inscrite : rapprochement par SIREN
            fb.add("ELU_ET_LOBBYISTE_ASSOCIES", "conflit_interets", "high" if certain else "medium", 0.7 if certain else 0.35,
                   f"{company.label} : un élu et un représentant d'intérêts à la même table",
                   f"Élu(s) : {', '.join(p.label for p in elus)}. Représentant(s) d'intérêts : "
                   + ", ".join(f"{x.label} ({why})" for x, why in lobby[:4])
                   + ". Une personne rapprochée de la HATVP l'est sur son seul nom (pas de date de naissance publiée) : "
                   "confirmer l'identité avant toute conclusion.",
                   company, [{"elus": [p.label for p in elus], "representants": [x.label for x, _ in lobby]}],
                   [s for p in elus for s in (p.source_ids or [])] + [s for x, _ in lobby for s in (x.source_ids or [])])


def contract_flags(fb: FlagBuilder, ents: list[Entity], relations: list[Relation], by_id: dict, buyers: dict):
    """Marchés publics (DECP) des sociétés du réseau croisés avec les élus et les représentants d'intérêts.

    1. Le dirigeant d'une société attributaire figure parmi les élus de la collectivité acheteuse (liste de l'Annuaire :
       nom, prénoms, mois de naissance) : rapprochement fort, même sans Répertoire national des élus chargé.
    2. Le dirigeant détient un mandat (Répertoire national des élus) dont le code de territoire est celui de l'acheteur
       (la collectivité elle-même) ou de sa localisation (acheteur situé sur le territoire).
    3. Société attributaire inscrite à la HATVP, cliente d'un représentant d'intérêts, ou dirigée par l'un d'eux."""
    from .public_contracts import buyer_totals, contract_line, contracts_by_buyer, seat_in_buyer, territory_match

    for c in ents:
        decp = (c.data or {}).get("decp") or {}
        if c.kind != "company" or not decp.get("total") or _public_body(c):
            continue
        totals, lines = buyer_totals(c), contracts_by_buyer(c)
        bought = {s: buyers[s] for s in set(totals) | set(lines) if s in buyers}

        def evidence(bsiren, extra):
            t = totals.get(bsiren) or {}
            return {**extra, "acheteur": bought[bsiren].get("nom"), "acheteur_siren": bsiren, "nombre_marches": t.get("n"),
                    "montant_total": t.get("total"), "marches": [contract_line(m) for m in (lines.get(bsiren) or [])[:5]]}

        for r in relations:
            if r.target_id != c.id or r.kind not in ("dirigeant", "ancien_dirigeant") or r.source_id not in by_id:
                continue
            p = by_id[r.source_id]
            if p.kind != "person":
                continue
            pdata = p.data or {}
            former = r.kind == "ancien_dirigeant"
            seats = [evidence(b, {"lien": "élu de l'acheteur", "fonction": (e.get("fonction") or "Conseiller")})
                     for b in bought if (e := seat_in_buyer(pdata, bought[b]))]
            src = sorted({*(p.source_ids or []), *(c.source_ids or []), decp.get("source_id"),
                          *(bought[x["acheteur_siren"]].get("source_id") for x in seats)} - {None})
            if seats:
                amount = sum(x["montant_total"] or 0 for x in seats)
                fb.add("ELU_ACHETEUR_MARCHES", "conflit_interets", "medium" if former else "high", 0.8 if not former else 0.6,
                       f"{p.label} siège dans l'assemblée de l'acheteur public de {c.label}",
                       f"{p.label} {'a dirigé' if former else 'dirige'} {c.label} et figure parmi les élus de "
                       + ", ".join(x["acheteur"] or x["acheteur_siren"] for x in seats[:4])
                       + f" (liste publiée par l'Annuaire des entreprises : nom, prénoms et mois de naissance identiques), qui "
                       f"lui {'ont' if len(seats) > 1 else 'a'} attribué {sum(x['nombre_marches'] or 0 for x in seats)} marché(s)"
                       + (f" pour {_fmt(amount)}" if amount else "") + ". À vérifier : dates du mandat et des marchés, "
                       "participation de l'élu à la commission d'appel d'offres ou à la délibération, déport (prise illégale "
                       "d'intérêts, art. 432-12 du code pénal)." + (" Mandat social passé : comparer les dates." if former else ""),
                       c, seats[:10], src)
            seated = {x["acheteur_siren"] for x in seats}
            terr = []
            for m in pdata.get("mandats_electifs") or []:
                for b in bought:
                    if b in seated:
                        continue
                    level = territory_match(m, bought[b])
                    if level:
                        terr.append(evidence(b, {"lien": "collectivité de l'élu" if level == "collectivite" else "acheteur situé sur son territoire",
                                                 "niveau": level, "mandat": mandate_text(m)}))
            if terr:
                strong = any(x["niveau"] == "collectivite" for x in terr)
                terr.sort(key=lambda x: (x["niveau"] != "collectivite", -(x["montant_total"] or 0)))
                fb.add("ELU_MARCHES_PUBLICS", "conflit_interets", "high" if strong and not former else "medium",
                       0.7 if strong else 0.45, f"{c.label} : marchés publics sur le territoire de l'élu {p.label}",
                       f"{p.label} ({terr[0]['mandat']}) {'a dirigé' if former else 'dirige'} {c.label}, attributaire de marchés de "
                       + ", ".join(f"{x['acheteur']} ({x['lien']})" for x in terr[:4])
                       + ". Rapprochement sur les codes officiels du territoire (commune, intercommunalité, département, région). "
                       + ("L'acheteur est la collectivité de l'élu : vérifier sa participation à l'attribution et son déport "
                          "(prise illégale d'intérêts, art. 432-12 du code pénal). " if strong else
                          "L'acheteur est un organisme distinct situé sur son territoire : lien d'influence possible, sans pouvoir "
                          "de décision établi. ")
                       + "Vérifier la déclaration d'intérêts de l'élu (HATVP).", c, terr[:10],
                       sorted({*src, *(bought[x["acheteur_siren"]].get("source_id") for x in terr)} - {None}))

        lobby = []
        h = (c.data or {}).get("hatvp")
        if h and not h.get("client_de"):
            lobby.append(f"{c.label} est inscrite au répertoire des représentants d'intérêts")
        elif h:
            lobby.append(f"{c.label} est cliente de représentant(s) d'intérêts ({', '.join((h.get('clients_de') or [h['client_de']])[:3])})")
        for r in relations:
            if r.target_id == c.id and r.kind in ("dirigeant", "dirigeant_pm") and r.source_id in by_id:
                d = by_id[r.source_id]
                if d.kind == "company" and (d.data or {}).get("hatvp") and not d.data["hatvp"].get("client_de"):
                    lobby.append(f"son dirigeant {d.label} est inscrit au répertoire des représentants d'intérêts")
                elif d.kind == "person" and (d.data or {}).get("hatvp_personnes"):
                    hp = d.data["hatvp_personnes"][0]
                    lobby.append(f"son dirigeant {d.label} est {hp['role']} de {hp['organisation']} (rapprochement sur le nom seul)")
        if lobby:
            top = sorted(totals.values(), key=lambda b: -(b.get("total") or 0))[:5]
            fb.add("LOBBY_MARCHES_PUBLICS", "conflit_interets", "low" if h and not h.get("client_de") else "info", 0.7 if h else 0.35,
                   f"{c.label} : attributaire de marchés publics et liée à la représentation d'intérêts",
                   _upper_first("; ".join(lobby[:4])) + f". Elle a obtenu {decp['total']} marché(s) public(s) pour {_fmt(decp.get('montant_total') or 0)}"
                   + (" (principaux acheteurs : " + ", ".join(f"{b.get('nom') or b['siren']} ({_fmt(b.get('total') or 0)})" for b in top) + ")" if top else "")
                   + ". Rien d'illégal en soi : comparer les actions d'influence déclarées à la HATVP (responsables publics visés, "
                   "objets) avec les acheteurs et les objets des marchés.", c,
                   [{"liens": lobby[:4], "marches": decp["total"], "montant_total": decp.get("montant_total"), "principaux_acheteurs": top}],
                   sorted({*(c.source_ids or []), decp.get("source_id")} - {None}))


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def _public_body(e: Entity) -> bool:
    """Personne morale de droit public (4xxx, 7xxx), association ou fondation (9xxx), société publique locale ou
    société d'économie mixte (reconnue à sa dénomination)."""
    ident = (e.data or {}).get("identite") or (e.data or {}).get("profil_mandat") or {}
    nj = str(ident.get("nature_juridique") or "")
    name = f" {normalize(e.label)} "
    return nj[:1] in ("4", "7", "9") or any(k in name for k in (" spl ", " sem ", " spla ", "societe publique locale", "economie mixte"))


def mandate_text(m: dict) -> str:
    return m["mandat"] + (f" – {m['territoire']}" if m.get("territoire") else "")


def address_flags(fb: FlagBuilder, root: Entity, relations: list[Relation]):
    shared = (root.data or {}).get("adresse_partagee") or {}
    n = shared.get("nombre_societes") or 0
    srcs = [s for r in relations if r.kind == "adresse_partagee" for s in r.source_ids] or root.source_ids
    approx = "environ " if shared.get("estimation") else ""
    if shared.get("centre_de_domiciliation"):
        dom = shared.get("domiciliataire") or []
        fb.add("ADRESSE_DOMICILIATION", "reseau", "low", 0.8, f"Siège chez un domiciliataire ({approx}{n} sociétés à l'adresse)",
               f"Adresse : {shared.get('adresse')}. "
               + (f"Domiciliataire identifié : {dom[0]['nom']} (SIREN {dom[0]['siren']}). " if dom else
                  f"{shared.get('societes_au_point')} sociétés recensées au même point : centre de domiciliation probable. ")
               + "Légal en soi ; vérifier que la société dispose de locaux ou d'une activité réelle.", root, [shared], srcs)
    elif n >= 5:
        fb.add("ADRESSE_DOMICILIATION", "reseau", "high" if n >= 20 else "medium", 0.7,
               f"Siège partagé avec {approx}{n} sociétés, sans domiciliataire identifié",
               f"Adresse : {shared.get('adresse')}. Aucune société de domiciliation (NAF 82.11Z) à cette adresse : regroupement "
               "à expliquer (groupe, cabinet, montage familial, domiciliation chez un particulier).", root, [shared], srcs)
    links = shared.get("liens_dirigeants") or []
    common = [l for l in links if l["motif"] == "dirigeant_commun"]
    family = [l for l in links if l["motif"] == "meme_nom"]
    if common or family:
        fb.add("ADRESSE_COMMUNE_DIRIGEANTS", "reseau", "medium" if common else "low", 0.75 if common else 0.4,
               f"{len(common) + len(family)} société(s) à la même adresse liée(s) par les dirigeants"
               + (f" ({len(common)} dirigeant commun)" if common else " (même nom de famille)"),
               "Sociétés domiciliées à la même adresse que la cible et dirigées par la même personne, la même société, ou par "
               "une personne du même nom de famille. Indice d'un groupe d'intérêts communs ou d'un montage familial"
               + ("" if common else " ; un nom de famille courant peut être une coïncidence") + ".",
               root, links[:20], srcs)


def _has_cac(root: Entity, relations: list[Relation]) -> bool:
    import json

    if any(r.kind == "commissaire_aux_comptes" and r.target_id == root.id for r in relations):
        return True
    data = root.data or {}
    blob = normalize(json.dumps([data.get("dirigeants_source"), (data.get("rne") or {}).get("dirigeants")], ensure_ascii=False))
    return "commissaire aux comptes" in blob


def _fmt(v) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def audit_accounts(fb: FlagBuilder, root: Entity, relations: list[Relation], fins: list[Financial]):
    from .accounts_audit import cac_thresholds_exceeded
    from .balance_reading import balance_flags

    data = root.data or {}
    inpi = data.get("comptes_inpi") or {}
    sid_inpi = inpi.get("source_id")
    saisis = sorted(inpi.get("bilans_saisis") or [], key=lambda b: b.get("date_cloture") or "")
    audits = data.get("audit_documents") or []
    has_cac = _has_cac(root, relations)

    # Seuils CAC : dernier bilan saisi, sinon ratios publics
    last = saisis[-1] if saisis else None
    postes = (last or {}).get("postes") or {}
    rows, _ = comparable_rows(fins)
    m = rows[-1].metrics if rows else {}
    ca = postes.get("chiffre_affaires") or m.get("chiffre_d_affaires")
    tb = postes.get("total_bilan")
    tranche = TRANCHES_EFFECTIFS.get(((data.get("identite") or {}).get("tranche_effectif_salarie")) or "")
    eff = tranche[0] if tranche and tranche[0] else None
    cloture = (last or {}).get("date_cloture") if postes.get("chiffre_affaires") or tb else str(rows[-1].fiscal_year_end) if rows else None
    over = cac_thresholds_exceeded(tb, ca, eff, cloture)
    cac_attendu = has_cac or len(over) >= 2
    if len(over) >= 2 and not has_cac:
        fb.add("CAC_ABSENT_SEUILS", "gouvernance", "medium", 0.55,
               "Aucun commissaire aux comptes identifié malgré le dépassement des seuils",
               "Seuils dépassés (2 sur 3 suffisent, art. D. 221-5 C. com.) : " + " ; ".join(over)
               + ". Aucun CAC n'apparaît dans l'Annuaire, le RNE ni les relations collectées. À vérifier : un CAC peut "
               "être nommé sans figurer dans ces sources, et l'effectif retenu est celui de la tranche Sirene.",
               root, [{"seuils_depasses": over, "exercice": (last or {}).get("date_cloture") or (str(rows[-1].fiscal_year_end) if rows else None)}],
               [sid_inpi, *(r.source_id for r in rows[-1:])])

    # Confidentialité, durée, délais de dépôt
    conf = [b for b in saisis if b.get("code_confidentialite") in ("1", "2", "4")]
    if conf:
        cac_conf = [b for b in conf if b["code_confidentialite"] == "4"]
        fb.add("COMPTES_CONFIDENTIELS", "transparence", "low" if cac_conf else "info", 0.9,
               f"Option de confidentialité sur {len(conf)} dépôt(s) de comptes"
               + (" dont le rapport du CAC" if cac_conf else ""),
               "Option légale (petites et moyennes entreprises), qui limite néanmoins l'audit public des comptes.",
               root, [{"exercice": b.get("date_cloture"), "confidentialite": b.get("confidentialite")} for b in conf], [sid_inpi])
    atyp = [b for b in saisis if b.get("duree_mois") and b["duree_mois"] != 12]
    if atyp:
        fb.add("EXERCICE_ATYPIQUE", "financier", "low", 0.8, f"{len(atyp)} exercice(s) d'une durée différente de 12 mois",
               "Un changement de date de clôture rend les comparaisons d'un exercice à l'autre trompeuses.",
               root, [{"exercice": b.get("date_cloture"), "duree_mois": b["duree_mois"]} for b in atyp], [sid_inpi])
    late = []
    for dep in inpi.get("depots") or []:
        c, d = _d(dep.get("date_cloture")), _d(dep.get("date"))
        if c and d and _months_between(c, d) > 8:
            late.append({"exercice": str(c), "date_depot": str(d), "mois_apres_cloture": _months_between(c, d)})
    if late:
        fb.add("DEPOT_TARDIF", "transparence", "medium" if len(late) >= 2 else "low", 0.8,
               f"Comptes déposés tardivement ({len(late)} exercice(s))",
               "Dépôt au greffe plus de 8 mois après la clôture (approbation sous 6 mois puis dépôt sous 1 mois).",
               root, late[:10], [sid_inpi])

    # Charges exceptionnelles de gestion (le compte 6713 « dons, libéralités » y figure)
    for b in saisis[-3:]:
        p = b.get("postes") or {}
        he, base_ca = p.get("charges_exc_gestion"), p.get("chiffre_affaires")
        if he and he > 50_000 and (not base_ca or he > 0.05 * base_ca):
            fb.add("CHARGES_EXCEPTIONNELLES_ELEVEES", "financier", "medium", 0.5,
                   f"Charges exceptionnelles de gestion élevées ({_fmt(he)}, exercice {b.get('date_cloture')})",
                   "Poste HE de la liasse : peut contenir des dons et libéralités, des pénalités et amendes, des "
                   "créances abandonnées. Le détail figure dans l'annexe des comptes."
                   + (f" Soit {he / base_ca * 100:.1f} % du chiffre d'affaires." if base_ca else ""),
                   root, [{"exercice": b.get("date_cloture"), "charges_exc_gestion": he, "chiffre_affaires": base_ca,
                           "resultat_exceptionnel": p.get("resultat_exceptionnel")}], [sid_inpi])

    flows_flags(fb, root, saisis, audits, sid_inpi)
    balance_flags(fb, root, saisis, eff, sid_inpi)

    # Analyse du texte des PDF déposés
    for a in audits:
        mk = a.get("marqueurs") or {}
        ex = a.get("date_cloture")
        src = [a.get("source_id")]

        def ev(key, n=4):
            return [{"exercice": ex, "page": x["page"], "extrait": x["extrait"], "url": a.get("url")} for x in mk.get(key, [])[:n]]

        if not a.get("texte_exploitable"):
            continue  # document numérisé : rien ne peut être affirmé sur son contenu
        if mk.get("refus"):
            fb.add("CERTIFICATION_REFUSEE", "audit", "critical", 0.75, f"Refus ou impossibilité de certifier (comptes {ex})",
                   "Formulation relevée dans le texte des comptes déposés. Lire le rapport complet pour en connaître le motif.",
                   root, ev("refus"), src)
        elif mk.get("reserve") and mk.get("rapport_cac"):
            fb.add("CERTIFICATION_RESERVES", "audit", "high", 0.65, f"Certification avec réserve(s) (comptes {ex})",
                   "Formulation de réserve relevée à proximité du rapport du commissaire aux comptes.", root, ev("reserve"), src)
        if mk.get("continuite"):
            fb.add("CONTINUITE_EXPLOITATION", "audit", "high", 0.65, f"Doute sur la continuité d'exploitation (comptes {ex})",
                   "Mention d'une incertitude sur la continuité d'exploitation ou d'une procédure d'alerte.", root, ev("continuite"), src)
        cac_conf = any(b.get("date_cloture") == ex and b.get("code_confidentialite") == "4" for b in saisis)
        if cac_attendu and not mk.get("rapport_cac") and not cac_conf:
            fb.add("RAPPORT_CAC_ABSENT", "audit", "medium", 0.5 if a.get("pages_analysees") == a.get("pages_total") else 0.35,
                   f"Rapport du commissaire aux comptes introuvable dans les comptes {ex}",
                   ("Un CAC est identifié pour la société" if has_cac else "Les seuils de nomination d'un CAC sont dépassés")
                   + f", mais aucun rapport n'apparaît dans le texte des {a.get('pages_analysees')} page(s) analysée(s) du dépôt."
                   " Le rapport peut avoir été déposé séparément ou sous forme numérisée : à vérifier sur le document.",
                   root, [{"exercice": ex, "pages": a.get("pages_total"), "url": a.get("url")}], src)
        if mk.get("rapport_cac") and not mk.get("signature") and not a.get("signature_numerique"):
            fb.add("SIGNATURE_NON_IDENTIFIEE", "audit", "low", 0.35, f"Signature du rapport du CAC non identifiée (comptes {ex})",
                   "Aucun bloc « Fait à …, le … », nom de signataire ni signature électronique détecté. Une signature "
                   "manuscrite numérisée n'est pas détectable automatiquement : vérifier visuellement le document.",
                   root, ev("rapport_cac", 2), src)
        if mk.get("dons"):
            fb.add("DONS_LIBERALITES", "financier", "low", 0.5, f"Dons, mécénat ou libéralités mentionnés (comptes {ex})",
                   "Mentions relevées dans les comptes déposés. Elles peuvent être licites (mécénat) : vérifier montants, "
                   "bénéficiaires et lien éventuel avec les dirigeants (conventions réglementées).",
                   root, ev("dons", 6) + ev("conventions", 2), src)


def flows_flags(fb: FlagBuilder, root: Entity, saisis: list[dict], audits: list[dict], sid_inpi):
    """Argent public reçu, distributions et dépendance aux financements d'associés (liasse INPI)."""
    from .accounts_audit import flows_series

    rows = flows_series(saisis)[-4:]
    for r in rows[-3:]:
        sub, ca = r.get("subventions_exploitation"), r.get("chiffre_affaires")
        if sub and sub >= 50_000 and (not ca or sub >= 0.10 * ca):
            pct = r.get("subventions_pct_ca")
            fb.add("SUBVENTIONS_ELEVEES", "argent_public", "medium" if (pct or 100) >= 30 else "low", 0.8,
                   f"Subventions d'exploitation : {_fmt(sub)} (exercice {r['exercice']})",
                   "Poste FO de la liasse (subventions reçues de l'État, des collectivités ou d'organismes publics)"
                   + (f", soit {pct} % du chiffre d'affaires" if pct is not None else "")
                   + ". Le financeur n'est pas nommé dans la liasse : l'annexe des comptes, les délibérations des "
                   "collectivités et les fichiers d'aides publiques permettent de l'identifier.",
                   root, [{k: r.get(k) for k in ("exercice", "subventions_exploitation", "chiffre_affaires", "subventions_pct_ca",
                                                  "subventions_investissement")}], [sid_inpi])
    for r in rows:
        dist, prev, rn = r.get("distribution_estimee"), r.get("resultat_precedent"), r.get("resultat_net")
        if not dist or dist < 50_000:
            continue
        reasons = []
        if prev is not None and prev <= 0:
            reasons.append(f"l'exercice précédent était en perte ({_fmt(prev)})")
        elif prev is not None and dist > 1.1 * prev:
            reasons.append(f"elle dépasse le bénéfice de l'exercice précédent ({_fmt(prev)})")
        if rn is not None and rn < 0:
            reasons.append(f"l'exercice est lui-même en perte ({_fmt(rn)})")
        if not reasons:
            continue
        fb.add("DISTRIBUTION_SUPERIEURE_RESULTAT", "financier", "high" if rn is not None and rn < 0 else "medium",
               0.35 if r.get("distribution_indicative") else 0.55,
               f"Sortie de capitaux propres d'environ {_fmt(dist)} (exercice {r['exercice']})",
               "Estimation : capitaux propres de l'exercice précédent + résultat − capitaux propres de l'exercice. Ce montant "
               "correspond le plus souvent à des dividendes ; " + " ; ".join(reasons) + "."
               + (" Le capital ou les primes ont varié la même année : estimation seulement indicative." if r.get("distribution_indicative") else "")
               + " À confirmer dans le procès-verbal d'approbation des comptes (affectation du résultat) déposé au greffe.",
               root, [{k: r.get(k) for k in ("exercice", "distribution_estimee", "resultat_precedent", "resultat_net", "capitaux_propres")}],
               [sid_inpi])
    if rows:
        r = rows[-1]
        dfd, pct = r.get("dettes_financieres_diverses"), r.get("dfd_pct_bilan")
        if dfd and dfd >= 100_000 and pct is not None and pct >= 30:
            cca = [{"exercice": a.get("date_cloture"), "page": x["page"], "extrait": x["extrait"], "url": a.get("url")}
                   for a in audits for x in (a.get("marqueurs") or {}).get("comptes_courants", [])[:2]]
            fb.add("FINANCEMENT_ASSOCIES_ELEVE", "financier", "high" if pct >= 50 else "medium", 0.6,
                   f"Emprunts et dettes financières divers : {_fmt(dfd)}, {pct} % du bilan ({r['exercice']})",
                   "Poste DV de la liasse, où figurent notamment les comptes courants d'associés : la société dépend des "
                   "avances de ses associés ou de son groupe. L'annexe (dettes envers les entreprises liées, parties liées) "
                   "peut nommer le prêteur." + (" Mention des comptes courants relevée dans les comptes déposés." if cca else ""),
                   root, [{k: r.get(k) for k in ("exercice", "dettes_financieres_diverses", "total_bilan", "dfd_pct_bilan")}] + cca,
                   [sid_inpi, *(a.get("source_id") for a in audits if (a.get("marqueurs") or {}).get("comptes_courants"))])


def leads_flags(fb: FlagBuilder, db: Session, inv: Investigation, root: Entity):
    """Signaux issus des pistes d'investigation automatisées (voir services/leads.py)."""
    from .leads import Context

    c = Context(db, inv)
    fb.guard("reprises d'actifs", root, takeover_flags, root, c)
    fb.guard("nominations avant procédure", root, nomination_flags, root, c)
    fb.guard("sanctions des dirigeants", root, director_sanction_flags, root, c)
    if root.kind == "company":
        fb.guard("dettes fiscales et sociales", root, tax_debt_flags, root, c)


def takeover_flags(fb: FlagBuilder, root: Entity, c):
    from .leads import procedures_and_takeovers

    p = procedures_and_takeovers(c)
    linked = [r for r in p.get("reprises", []) if r.get("societe_liee")]
    if linked:
        fb.add("REPRISE_ACTIFS_SOCIETE_LIEE", "juridique", "high", 0.7,
               f"Reprise d'actifs par une société du réseau ({len(linked)})",
               "Le BODACC mentionne une reprise (plan de cession ou vente de fonds) au profit d'une société présente "
               "dans le réseau de l'entreprise. Schéma à examiner : reprise des actifs sans les dettes par les mêmes intérêts.",
               root, linked[:10], root.source_ids)


def nomination_flags(fb: FlagBuilder, root: Entity, c):
    from .leads import nominations_timeline

    n = nominations_timeline(c)
    before = [x for x in n["constats"] if "précédant le jugement" in x["texte"]]
    if before:
        fb.add("NOMINATIONS_AVANT_PROCEDURE", "gouvernance", "medium", 0.6, "Changement de dirigeants peu avant une procédure collective",
               "Un changement de dirigeants intervenu dans les 6 mois précédant un jugement peut traduire une mise en place "
               "de dirigeant de paille ou un départ anticipé. À expliquer.", root, before, root.source_ids)


def director_sanction_flags(fb: FlagBuilder, root: Entity, c):
    from .leads import directors_track_record

    d = directors_track_record(c)
    for item in d.get("dirigeants", []):
        for s_ in item.get("sanctions") or []:
            strong = bool(s_.get("societe_citee_liee"))
            fb.add("SANCTION_DIRIGEANT", "gouvernance", "critical" if strong else "medium", 0.85 if strong else 0.35,
                   f"{s_.get('nature') or 'Sanction personnelle'} publiée au nom de {item['personne']}",
                   ("Le jugement cite une société du réseau : identité très probable." if strong else
                    "Correspondance sur le nom et le prénom seulement (le BODACC ne publie pas la date de naissance) : "
                    "homonymie possible, à vérifier avant toute conclusion."),
                   root, [{k: s_.get(k) for k in ("date", "personne", "nature", "tribunal", "url", "complement")}], root.source_ids)


def tax_debt_flags(fb: FlagBuilder, root: Entity, c):
    from .leads import working_capital

    w = working_capital(c)
    if any(x.get("alerte") and "fiscales" in x["texte"] for x in w["constats"]):
        fb.add("DETTES_FISCALES_SOCIALES", "financier", "medium", 0.6, "Dettes fiscales et sociales préoccupantes",
               " ; ".join(x["texte"] for x in w["constats"] if "fiscales" in x["texte"])
               + ". Des dettes fiscales et sociales qui s'accumulent peuvent donner lieu à des inscriptions de privilèges.",
               root, w["series"][-3:], [(root.data or {}).get("comptes_inpi", {}).get("source_id")])
