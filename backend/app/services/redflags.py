"""Moteur de détection des signaux d'alerte (red flags).

Chaque règle est déterministe, documentée, et produit : un niveau de gravité, un
niveau de confiance (0-1), des éléments justificatifs (evidence) et les identifiants
des SourceRecord utilisées. L'IA n'intervient pas dans la détection : elle ne fait que
commenter les signaux, ce qui garantit leur reproductibilité."""
from collections import Counter, defaultdict
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Document, Entity, Event, Financial, Investigation, RedFlag, Relation
from .financial import comparable_rows
from .normalize import TRANCHES_EFFECTIFS
from .qualify import normalize

SEVERITY_WEIGHT = {"info": 0, "low": 1, "medium": 3, "high": 6, "critical": 10}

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
    "ADRESSE_DOMICILIATION": "Siège partagé avec de nombreuses sociétés (domiciliation de masse possible).",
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
    "SANCTION_AMF": "Société ou personne du réseau visée par une décision de la Commission des sanctions de l'AMF ou une transaction homologuée.",
    "SANCTION_H2A": "Commissaire aux comptes, dirigeant ou société du dossier cité dans une décision de sanction de la H2A (ex-H3C).",
    "SOCIETES_EPHEMERES_DIRIGEANT": "Personne ayant dirigé au moins 2 sociétés fermées moins de 3 ans après leur création.",
    "DETTES_FISCALES_SOCIALES": "Dettes fiscales et sociales en forte hausse ou élevées au regard du chiffre d'affaires.",
}


class FlagBuilder:
    def __init__(self, inv: Investigation):
        self.inv = inv
        self.items: list[RedFlag] = []

    def add(self, code, category, severity, confidence, title, description, entity=None, evidence=None, sources=None):
        self.items.append(RedFlag(
            investigation_id=self.inv.id, entity_id=entity.id if entity else None, code=code, category=category,
            severity=severity, confidence=round(confidence, 2), title=title, description=description,
            evidence=evidence or [], source_ids=sorted({s for s in (sources or []) if s}),
        ))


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

    events_by_entity = defaultdict(list)
    for ev in events:
        events_by_entity[ev.entity_id].append(ev)

    # ---------------------------------------------------------------- sociétés
    for ent in (e for e in entities if e.kind == "company"):
        data = ent.data or {}
        ident = data.get("identite") or {}
        bod = data.get("bodacc") or {}
        evs = events_by_entity.get(ent.id, [])
        is_root = ent.is_root

        # Procédures collectives
        procs = [ev for ev in evs if ev.category == "bodacc_collective"]
        if procs:
            last = max(procs, key=lambda e: e.date or date.min)
            fb.add(
                "PROCEDURE_COLLECTIVE" if is_root else "PROCEDURE_COLLECTIVE_LIEE", "juridique",
                "critical" if is_root else "high", 0.95,
                f"Procédure collective : {ent.label}",
                f"{len(procs)} annonce(s) de procédure collective au BODACC, la plus récente le {last.date}"
                f" : {last.description or ''}"[:600],
                ent, [{"date": str(p.date), "texte": p.description, "url": p.url} for p in procs[:10]],
                [p.source_id for p in procs],
            )

        # Radiation / cessation
        if ident.get("etat_administratif") == "C" or bod.get("radiations"):
            fb.add("RADIATION", "juridique", "medium" if is_root else "low", 0.9, f"Société cessée ou radiée : {ent.label}",
                   f"État administratif : {ident.get('etat_administratif') or '?'} ; radiation(s) BODACC : "
                   f"{', '.join(bod.get('radiations') or []) or 'aucune'} ; date de fermeture : {ident.get('date_fermeture') or '-'}.",
                   ent, [{"etat_administratif": ident.get("etat_administratif"), "radiations": bod.get("radiations")}],
                   ent.source_ids)

        if not is_root and not bod:
            continue

        # Turnover des dirigeants (BODACC modifications portant sur l'administration)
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

        # Changements de commissaire aux comptes
        cac_seq = []
        for g in data.get("gouvernance") or []:
            cacs = sorted({normalize(r["nom"]) for r in g["roles"] if "commissaire" in normalize(r["role"]) and "suppleant" not in normalize(r["role"])})
            if cacs:
                cac_seq.append((g["date"], tuple(cacs), g.get("url")))
        changes = [cac_seq[i] for i in range(1, len(cac_seq)) if cac_seq[i][1] != cac_seq[i - 1][1]]
        if len(changes) >= 2:
            fb.add("CHANGEMENT_CAC", "gouvernance", "medium", 0.75, f"Changements de commissaire aux comptes ({len(changes)})",
                   "La désignation du commissaire aux comptes titulaire a changé à plusieurs reprises selon le BODACC.",
                   ent, [{"date": c[0], "cac": list(c[1]), "url": c[2]} for c in changes], ent.source_ids)

        # Transferts de siège
        transferts = [d for d in bod.get("transferts_siege") or [] if _d(d) and (today - _d(d)).days <= 3 * 365]
        if len(transferts) >= 2:
            fb.add("TRANSFERTS_SIEGE", "gouvernance", "medium", 0.8, f"Transferts de siège répétés ({len(transferts)} en 36 mois)",
                   "Des transferts de siège fréquents peuvent traduire une instabilité ou une recherche de juridiction.",
                   ent, [{"date": d} for d in transferts], ent.source_ids)

        # Absence de dépôt des comptes
        created = _d(ident.get("date_creation"))
        nature = normalize(ident.get("nature_juridique") or "")
        is_company_form = not (ident.get("nature_juridique") or "").startswith("1")  # hors entrepreneurs individuels
        if is_root and created and is_company_form and ident.get("etat_administratif") == "A" and (today - created).days > 2 * 365:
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

        # Anomalies chronologiques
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

    # ---------------------------------------------------------------- finances
    fins_by_entity = defaultdict(list)
    for f in fins:
        fins_by_entity[f.entity_id].append(f)
    for ent_id, rows in fins_by_entity.items():
        ent = by_id.get(ent_id)
        if not ent:
            continue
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

    # ---------------------------------------------------------------- personnes et réseau
    person_companies = defaultdict(list)
    for r in relations:
        if r.kind == "dirigeant" and by_id.get(r.source_id) and by_id[r.source_id].kind == "person":
            person_companies[r.source_id].append(r)
    failing_kinds = {"bodacc_collective"}
    failing = {e.entity_id for e in events if e.category in failing_kinds}
    for pid, rels in person_companies.items():
        person = by_id[pid]
        n = len({r.target_id for r in rels})
        # Racine « personne » sans date de naissance : mandats possiblement mélangés entre homonymes
        unsure = person.is_root and not (person.data or {}).get("date_de_naissance")
        k = 0.5 if unsure else 1.0
        note = " Date de naissance non précisée : des homonymes peuvent être comptés." if unsure else ""
        if n >= 8:
            fb.add("MULTI_MANDATS", "reseau", "medium" if n < 20 else "high", 0.7 * k, f"{person.label} : {n} mandats identifiés",
                   "Nombre élevé de mandats sociaux (identifiés par nom, prénom et mois de naissance)." + note, person,
                   [{"societe": by_id[r.target_id].label, "siren": by_id[r.target_id].siren, "role": r.role} for r in rels[:30]],
                   [s for r in rels for s in r.source_ids])
        bad = [by_id[r.target_id] for r in rels if r.target_id in failing or
               ((by_id[r.target_id].data or {}).get("identite") or {}).get("etat_administratif") == "C"]
        bad_proc = [b for b in bad if b.id in failing]
        if len(bad_proc) >= 2:
            fb.add("SOCIETES_DEFAILLANTES_DIRIGEANT", "reseau", "high", 0.8 * k,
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
            fb.add("SOCIETES_EPHEMERES_DIRIGEANT", "reseau", "high" if len(ephemeral) >= 4 else "medium", 0.7 * k,
                   f"{person.label} : {len(ephemeral)} sociétés de courte durée (moins de 3 ans)",
                   "Création puis fermeture rapide de plusieurs sociétés : schéma parfois associé aux sociétés éphémères "
                   "(dettes fiscales et sociales laissées impayées). Peut aussi s'expliquer par des projets abandonnés." + note,
                   person, [{k: v for k, v in x.items() if k != "_src"} for x in sorted(ephemeral, key=lambda x: x["creation"])],
                   [s for x in ephemeral for s in x["_src"]])

    if root:
        shared = (root.data or {}).get("adresse_partagee") or {}
        n = shared.get("nombre_societes") or 0
        if n >= 10:
            fb.add("ADRESSE_DOMICILIATION", "reseau", "medium" if n < 50 else "high", 0.7,
                   f"Siège partagé avec {n} autres sociétés",
                   f"Adresse : {shared.get('adresse')}. Indice d'une domiciliation collective ; légal en soi, mais à croiser avec l'activité réelle.",
                   root, [shared], [s for r in relations if r.kind == "adresse_partagee" for s in r.source_ids])

    # Structure complexe : chaînes de personnes morales dirigeantes
    pm_edges = defaultdict(list)
    for r in relations:
        if r.kind == "dirigeant_pm":
            pm_edges[r.target_id].append(r.source_id)  # société -> ses dirigeants PM

    def chain_depth(node, seen):
        best = 0
        for parent in pm_edges.get(node, []):
            if parent in seen:
                return 99  # cycle
            best = max(best, 1 + chain_depth(parent, seen | {parent}))
        return best

    if root:
        depth = chain_depth(root.id, {root.id})
        if depth >= 2:
            fb.add("STRUCTURE_COMPLEXE", "reseau", "high" if depth == 99 else "medium", 0.7,
                   "Détention circulaire détectée" if depth == 99 else f"Chaîne de {depth} niveaux de personnes morales dirigeantes",
                   "Les dirigeants de l'entreprise sont eux-mêmes des sociétés dirigées par d'autres sociétés.",
                   root, [{"niveaux": depth}], [s for r in relations if r.kind == "dirigeant_pm" for s in r.source_ids])

    # ---------------------------------------------------------------- presse et justice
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

    sanctions = [d for d in docs if d.kind == "sanction" and d.homonym_risk != "eleve"]
    for d in sanctions:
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
        elif (d.qualification or "").startswith(("sanction_h2a", "decision_h2a")):
            if d.qualification != "sanction_h2a":
                continue  # mise hors de cause, sursis à statuer : information, pas un signal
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
                                        " — La dénomination n'apparaît que dans un nom plus long (filiale ou homonyme) : à vérifier."),
                   ent, [{"titre": d.title, "url": d.url, "date": str(d.date), "decision_pdf": (d.data or {}).get("pdf")}],
                   [d.source_id])

    if root and root.kind == "company":
        audit_accounts(fb, root, relations, [f for f in fins if f.entity_id == root.id])
    if root:
        leads_flags(fb, db, inv, root)

    for f in fb.items:
        db.add(f)
    # Score de risque par entité (somme pondérée gravité x confiance, plafonnée à 100)
    scores = defaultdict(float)
    for f in fb.items:
        if f.entity_id:
            scores[f.entity_id] += SEVERITY_WEIGHT[f.severity] * f.confidence * 5
    for e in entities:
        e.risk_score = round(min(scores.get(e.id, 0), 100), 1)
    db.commit()
    return fb.items


# ---------------------------------------------------------------- audit des comptes déposés (INPI)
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
    over = cac_thresholds_exceeded(tb, ca, eff)
    cac_attendu = has_cac or len(over) >= 2
    if len(over) >= 2 and not has_cac:
        fb.add("CAC_ABSENT_SEUILS", "gouvernance", "medium", 0.55,
               "Aucun commissaire aux comptes identifié malgré le dépassement des seuils",
               "Seuils dépassés (2 sur 3 suffisent, art. L.823-2-2 et D.221-5 C. com.) : " + " ; ".join(over)
               + ". Aucun CAC n'apparaît dans l'Annuaire, le RNE ni les relations collectées. À vérifier : un CAC peut "
               "être nommé sans figurer dans ces sources, et les seuils s'apprécient sur deux exercices consécutifs.",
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


def leads_flags(fb: FlagBuilder, db: Session, inv: Investigation, root: Entity):
    """Signaux issus des pistes d'investigation automatisées (voir services/leads.py)."""
    from .leads import Context, directors_track_record, nominations_timeline, procedures_and_takeovers, working_capital

    c = Context(db, inv)
    p = procedures_and_takeovers(c)
    linked = [r for r in p.get("reprises", []) if r.get("societe_liee")]
    if linked:
        fb.add("REPRISE_ACTIFS_SOCIETE_LIEE", "juridique", "high", 0.7,
               f"Reprise d'actifs par une société du réseau ({len(linked)})",
               "Le BODACC mentionne une reprise (plan de cession ou vente de fonds) au profit d'une société présente "
               "dans le réseau de l'entreprise. Schéma à examiner : reprise des actifs sans les dettes par les mêmes intérêts.",
               root, linked[:10], root.source_ids)
    n = nominations_timeline(c)
    before = [x for x in n["constats"] if "précédant le jugement" in x["texte"]]
    if before:
        fb.add("NOMINATIONS_AVANT_PROCEDURE", "gouvernance", "medium", 0.6, "Changement de dirigeants peu avant une procédure collective",
               "Un changement de dirigeants intervenu dans les 6 mois précédant un jugement peut traduire une mise en place "
               "de dirigeant de paille ou un départ anticipé. À expliquer.", root, before, root.source_ids)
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
    if root.kind != "company":
        return
    w = working_capital(c)
    if any(x.get("alerte") and "fiscales" in x["texte"] for x in w["constats"]):
        fb.add("DETTES_FISCALES_SOCIALES", "financier", "medium", 0.6, "Dettes fiscales et sociales préoccupantes",
               " ; ".join(x["texte"] for x in w["constats"] if "fiscales" in x["texte"])
               + ". Des dettes fiscales et sociales qui s'accumulent peuvent donner lieu à des inscriptions de privilèges.",
               root, w["series"][-3:], [(root.data or {}).get("comptes_inpi", {}).get("source_id")])
