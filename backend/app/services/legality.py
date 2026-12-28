"""Règles de la grille de légalité calculables avec les données déjà collectées (comptes, actes, BODACC, mandats).

Chaque signal décrit un constat ; les textes à vérifier et les vérifications restantes sont dans legal.py.
Les règles portent sur toutes les sociétés du réseau, pas seulement sur la cible."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta

from ..models import Entity, Event, Financial, Relation
from .act_facts import role_family
from .act_links import same_holder
from .financial import comparable_rows
from .legal import form_of
from .normalize import TRANCHES_EFFECTIFS, address_signature, split_prenoms
from .qualify import normalize

RULES_LEGALITY = {
    "CAPITAUX_PROPRES_MOITIE_CAPITAL": "SARL, SA ou SAS dont les capitaux propres sont inférieurs à la moitié du capital social (ou négatifs) aux derniers comptes connus.",
    "DISTRIBUTION_CAPITAUX_INSUFFISANTS": "Sortie de capitaux propres estimée alors que les capitaux propres de clôture sont inférieurs au capital social.",
    "COMPTES_OUVERTURE_INCOHERENTS": "Réserves et report à nouveau en hausse de plus que le résultat précédent, ou résultat différent entre bilan et compte de résultat.",
    "CHARGES_EXTERNES_HAUSSE": "Autres achats et charges externes en hausse d'au moins 40 % et 50 000 € alors que le chiffre d'affaires progresse de moins de 5 %.",
    "COMPTE_COURANT_DEBITEUR": "Mention, dans les comptes déposés, d'un compte courant d'associé débiteur ou d'avances consenties à un dirigeant.",
    "CAUTION_DONNEE": "Caution donnée par la société, relevée dans un acte ou des comptes lus.",
    "MANDAT_EXPIRE": "Mandat à durée limitée lu dans un acte, échu depuis plus de six mois, sans renouvellement trouvé, pour une personne toujours au registre.",
    "APPORT_SANS_COMMISSAIRE": "Apport en nature de plus de 30 000 € lu dans un acte, avec une dispense de commissaire aux apports ou sans rapport trouvé.",
    "APPORT_VALEUR_CONTESTEE": "Réserve d'un commissaire aux apports sur la valeur retenue, relevée dans un acte.",
    "APPORT_NATURE_IMPORTANT": "Information : apport en nature de plus de 30 000 €, avec la valeur retenue à comparer au rapport du commissaire aux apports.",
    "AUTRES_CREANCES_HAUSSE": "Autres créances en hausse d'au moins 50 % et 50 000 €, au-delà de 10 % du bilan, alors que le chiffre d'affaires progresse de moins de 10 %.",
    "DETTES_FISCALES_TRESORERIE": "Dettes fiscales et sociales en hausse sur deux exercices de suite pendant que la trésorerie baisse.",
    "SIEGE_ET_DIRIGEANT_MODIFIES": "Transfert de siège et changement de dirigeant publiés à moins de 45 jours d'écart, dans les 12 mois précédant une procédure collective.",
    "REMPLACEMENT_COMPLET_DIRECTION": "Société de plus de 5 ans dont toute la direction est remplacée en même temps que le siège est transféré, hors procédure collective.",
    "FONDS_CEDE_AVANT_PROCEDURE": "Annonce de vente de fonds réunissant deux sociétés d'un même dirigeant, dans les 18 mois précédant la procédure collective de l'une.",
    "PROFIL_SOCIETE_EPHEMERE": "Société fermée ou en procédure collective moins de 3 ans après sa création, cumulant au moins trois autres indices (capital, effectif, activité, dirigeant ou siège modifié).",
    "HOLDING_SANS_MOYENS": "Holding ou société de conseil sans salarié connu, au chiffre d'affaires d'au moins 100 000 €, ayant un dirigeant commun avec une société d'exploitation.",
    "SCI_MEME_ADRESSE": "Information : SCI ou société de location immobilière d'un dirigeant, à la même adresse que la société d'exploitation.",
    "CAC_ACTIVITE_COMMERCIALE": "Commissaire aux comptes dirigeant une société active dans un secteur étranger au chiffre et à la gestion de patrimoine.",
    "ASSOCIATION_DIRIGEANT_SOCIETE": "Association recherchée dont un dirigeant dirige aussi une société commerciale : conventions entre elles à contrôler.",
    "CUMUL_MANDATS_SA": "Personne exerçant plus de cinq mandats dans des sociétés anonymes, ou plus de deux directions générales.",
    "ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT": "Personne détenant plus de la moitié du capital selon un acte, sans mandat de direction connu dans la société.",
    "DETENTION_SOUS_SEUIL_RBE": "Plusieurs sociétés détenant chacune entre 20 et 25 % du capital, avec un dirigeant commun ou au nombre de trois.",
    "CAC_LIEN_DIRIGEANT": "Commissaire aux comptes portant le nom de famille d'un dirigeant, ou partageant un mandat avec lui dans une autre société.",
    "SOCIETE_CREEE_AUTOUR_PROCEDURE": "Société de même activité ou de même adresse créée par le même dirigeant dans les 12 mois précédant, ou les 3 mois suivant, une procédure collective.",
    "CA_SANS_SALARIE_MAIN_OEUVRE": "Chiffre d'affaires d'au moins 300 000 € sans salarié connu, dans un secteur à forte main-d'œuvre.",
    "ACTIVITE_REGLEMENTEE": "Activité soumise à autorisation ou à inscription à un registre professionnel (information).",
    "FERMETURE_CAPITAUX_NEGATIFS": "Société fermée sans procédure collective publiée, avec des capitaux propres négatifs aux derniers comptes.",
    "REDUCTION_PUIS_AUGMENTATION": "Réduction et augmentation de capital relevées dans le même acte.",
}

MAIN_OEUVRE = {"41": "construction", "42": "génie civil", "43": "travaux de construction", "56": "restauration",
               "80": "sécurité", "81": "nettoyage et services aux bâtiments"}
REGLEMENTEES = {"80.10Z": ("sécurité privée", "autorisation du CNAPS"), "80.20Z": ("systèmes de sécurité", "autorisation du CNAPS"),
                "49.41A": ("transport routier de fret", "registre des transporteurs"), "49.41B": ("transport routier de fret", "registre des transporteurs"),
                "49.41C": ("location de camions avec chauffeur", "registre des transporteurs"), "49.42Z": ("déménagement", "registre des transporteurs"),
                "66.22Z": ("courtage d'assurances", "registre de l'ORIAS"), "68.31Z": ("agence immobilière", "carte professionnelle délivrée par la CCI")}
HOLDING_CONSEIL = ("64.20Z", "70.10Z", "70.22Z")
IMMOBILIER = ("68.20A", "68.20B")
RESERVES = ("reserve_legale", "reserves_statutaires", "reserves_reglementees", "autres_reserves", "report_a_nouveau")


def _d(value) -> date | None:
    try:
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _eur(v) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def _ident(e: Entity) -> dict:
    d = e.data or {}
    return d.get("identite") or d.get("profil_mandat") or {}


SEUIL_APPORT = 30_000  # articles D. 223-6-1 et D. 227-3 du Code de commerce


def _is_cac(role: str | None) -> bool:
    return "commissaire aux comptes" in normalize(role)


def _streak(flags: list[tuple[int, bool]]) -> list[int]:
    """Années consécutives remplissant la condition, en remontant depuis la dernière connue."""
    out: list[int] = []
    for year, bad in reversed(flags):
        if not bad or (out and out[-1] - year != 1):
            break
        out.append(year)
    return out[::-1]


def legality_flags(fb, root: Entity | None, entities: list[Entity], relations: list[Relation], events: list[Event], fins: list[Financial],
                   today: date | None = None):
    rows_by_entity = defaultdict(list)
    for f in fins:
        rows_by_entity[f.entity_id].append(f)
    collective, events_by_entity = defaultdict(list), defaultdict(list)
    for ev in events:
        events_by_entity[ev.entity_id].append(ev)
        if ev.category == "bodacc_collective" and ev.date:
            collective[ev.entity_id].append(ev)
    companies = [e for e in entities if e.kind == "company"]
    by_id = {e.id: e for e in entities}
    managers = defaultdict(list)
    for r in relations:
        who = by_id.get(r.source_id)
        if r.kind == "dirigeant" and who is not None and who.kind == "person" and not _is_cac(r.role):
            managers[r.target_id].append(who)
    for e in companies:
        rows, perimeter = comparable_rows(rows_by_entity.get(e.id, []))
        if perimeter != "social":  # comptes consolidés : capitaux propres du groupe, pas de la société
            rows = []
        for label, rule, args in (
            ("capitaux propres", half_capital, (rows, bool(collective.get(e.id)))),
            ("cohérence des comptes", accounts_consistency, ()),
            ("activité sans salarié", no_staff, (rows,)),
            ("fermeture avec capitaux négatifs", closed_with_negative_equity, (rows, bool(collective.get(e.id)))),
            ("comptes courants débiteurs", debit_accounts, (managers.get(e.id, []),)),
            ("créances et dettes fiscales", receivables_and_tax_debts, ()),
            ("adresse et direction", address_and_management, (events_by_entity.get(e.id, []), collective.get(e.id, []))),
            ("société éphémère", short_lived_profile, (rows, events_by_entity.get(e.id, []), collective.get(e.id, []))),
        ):
            fb.guard(label, e, rule, e, *args)
    if root is not None and root.kind == "company":
        fb.guard("activité réglementée", root, regulated_activity, root)
    fb.guard("actes", root, acts_flags, root, by_id)
    fb.guard("mandats et apports", root, mandate_and_contribution_flags, root, entities, relations, today)
    fb.guard("réseau", root, network_flags, entities, relations, collective)
    fb.guard("intérêts communs", root, shared_interest_flags, root, entities, relations, events, rows_by_entity, collective)


# ------------------------------------------------------------------ comptes
def _saisis(e: Entity) -> tuple[list[dict], str | None]:
    from .accounts_audit import _by_year

    inpi = (e.data or {}).get("comptes_inpi") or {}
    return _by_year(inpi.get("bilans_saisis")), inpi.get("source_id")


def half_capital(fb, e: Entity, rows: list[Financial], in_procedure: bool):
    if form_of(e) not in ("SARL", "SA", "SAS") or _ident(e).get("etat_administratif") == "C" or in_procedure:
        return  # la règle ne s'applique pas pendant une sauvegarde ou un redressement
    saisis, sid = _saisis(e)
    known = [b for b in saisis if (b.get("postes") or {}).get("capitaux_propres") is not None and (b["postes"].get("capital_social") or 0) > 0]
    neg = [(r.fiscal_year_end.year, r.metrics["autonomie_financiere"] < 0) for r in rows if r.metrics.get("autonomie_financiere") is not None]
    # Les comptes détaillés l'emportent, sauf si les ratios publics sont plus récents
    if known and (not neg or int(known[-1]["date_cloture"][:4]) >= neg[-1][0]):
        years = _streak([(int(b["date_cloture"][:4]), b["postes"]["capitaux_propres"] < b["postes"]["capital_social"] / 2) for b in known])
        if not years:
            return
        kept = [b for b in known if int(b["date_cloture"][:4]) in years]
        last = kept[-1]["postes"]
        found = (f"Capitaux propres de {_eur(last['capitaux_propres'])} pour un capital de {_eur(last['capital_social'])} "
                 f"à la clôture du {kept[-1]['date_cloture']}")
        evidence = [{"exercice": b["date_cloture"], "capitaux_propres": b["postes"]["capitaux_propres"], "capital_social": b["postes"]["capital_social"]} for b in kept]
        sources, conf = [sid], 0.85
    else:
        years = _streak(neg)
        if not years:
            return
        kept = [r for r in rows if r.fiscal_year_end.year in years]
        found = f"Capitaux propres négatifs à la clôture du {kept[-1].fiscal_year_end} (autonomie financière de {kept[-1].metrics['autonomie_financiere']:.1f} %)"
        evidence = [{"exercice": str(r.fiscal_year_end), "autonomie_financiere": r.metrics["autonomie_financiere"]} for r in kept]
        sources, conf = [r.source_id for r in kept], 0.75
    # Perte de l'exercice N, constatée à l'approbation en N+1, à régulariser au plus tard à la clôture de N+3
    late = len(years) >= 4
    fb.add("CAPITAUX_PROPRES_MOITIE_CAPITAL", "legalite", "high" if late else "medium", conf,
           f"{e.label} : capitaux propres inférieurs à la moitié du capital ({len(years)} exercice(s) de suite)",
           found + f". Situation relevée depuis l'exercice {years[0]}. Les associés doivent se prononcer sur la dissolution dans les "
           "quatre mois de l'approbation des comptes. "
           + (f"Le délai de régularisation semble dépassé (clôture {years[0] + 3})." if late else
              f"La régularisation est due au plus tard à la clôture {years[0] + 3} si la perte est apparue en {years[0]}."),
           e, evidence, sources)


def accounts_consistency(fb, e: Entity):
    from .accounts_audit import _years_apart, flows_series

    saisis, sid = _saisis(e)
    flows = {r["exercice"]: r for r in flows_series(saisis)}
    for prev, cur in list(zip(saisis, saisis[1:]))[-4:]:
        a, b, when = prev.get("postes") or {}, cur.get("postes") or {}, cur.get("date_cloture")
        if _years_apart(prev.get("date_cloture"), when) != 1:
            continue
        flow, cap, cp = flows.get(when) or {}, b.get("capital_social"), b.get("capitaux_propres")
        dist = flow.get("distribution_estimee")
        if dist and dist >= 10_000 and not flow.get("distribution_indicative") and cap and cp is not None and cp < cap:
            fb.add("DISTRIBUTION_CAPITAUX_INSUFFISANTS", "legalite", "high", 0.5,
                   f"{e.label} : sortie de capitaux propres de {_eur(dist)} alors qu'ils sont inférieurs au capital ({when[:4]})",
                   f"À la clôture du {when}, les capitaux propres ({_eur(cp)}) sont inférieurs au capital social ({_eur(cap)}), et environ "
                   f"{_eur(dist)} en sont sortis pendant l'exercice sans passer par le résultat. Ce montant est une estimation.",
                   e, [{"exercice": when, "distribution_estimee": dist, "capitaux_propres": cp, "capital_social": cap, "resultat_net": b.get("resultat_net")}], [sid])
        normal = all(x.get("type_bilan") in ("C", None) for x in (prev, cur))
        if normal and any(k in b for k in RESERVES) and any(k in a for k in (*RESERVES, "capitaux_propres")) and a.get("resultat_net") is not None:
            before = sum(a.get(k) or 0 for k in RESERVES) + a["resultat_net"]
            # Une réduction de capital ou un prélèvement sur les primes peut alimenter les réserves
            freed = sum(max(0, (a.get(k) or 0) - (b.get(k) or 0)) for k in ("capital_social", "primes_emission"))
            after = sum(b.get(k) or 0 for k in RESERVES)
            gap = after - before - freed
            if gap > max(5_000, 0.02 * (b.get("total_bilan") or 0)):
                fb.add("COMPTES_OUVERTURE_INCOHERENTS", "legalite", "medium", 0.5,
                       f"{e.label} : réserves en hausse inexpliquée de {_eur(gap)} ({when[:4]})",
                       f"Réserves et report à nouveau atteignent {_eur(after)} à la clôture du {when}, alors que les réserves et le résultat de "
                       f"l'exercice précédent n'en expliquent que {_eur(before + freed)}.",
                       e, [{"exercice": when, "reserves_et_report": after, "attendu_au_plus": before + freed, "ecart": gap,
                            "resultat_precedent": a["resultat_net"]}], [sid])
        fw0, fw1, ca0, ca1 = a.get("charges_externes"), b.get("charges_externes"), a.get("chiffre_affaires"), b.get("chiffre_affaires")
        same_length = all(x.get("duree_mois") in (None, 12) for x in (prev, cur))
        if same_length and fw0 and fw1 and ca0 and ca1 is not None and fw1 >= 1.4 * fw0 and fw1 - fw0 >= 50_000 and ca1 <= 1.05 * ca0:
            fb.add("CHARGES_EXTERNES_HAUSSE", "legalite", "medium", 0.45,
                   f"{e.label} : charges externes en hausse de {(fw1 / fw0 - 1) * 100:.0f} % sans hausse d'activité ({when[:4]})",
                   f"Autres achats et charges externes : {_eur(fw0)} puis {_eur(fw1)}, pour un chiffre d'affaires passé de {_eur(ca0)} à {_eur(ca1)}. "
                   "Ce poste réunit notamment sous-traitance, loyers, honoraires, déplacements et prestations facturées par le groupe.",
                   e, [{"exercice": when, "charges_externes": fw1, "charges_externes_precedentes": fw0, "chiffre_affaires": ca1, "chiffre_affaires_precedent": ca0}], [sid])
    for b in saisis[-4:]:
        p = b.get("postes") or {}
        r0, r1 = p.get("resultat_bilan"), p.get("resultat_net")
        if r0 is not None and r1 is not None and abs(r0 - r1) > max(100, 0.001 * abs(r1)):
            fb.add("COMPTES_OUVERTURE_INCOHERENTS", "legalite", "medium", 0.6,
                   f"{e.label} : résultat différent entre bilan et compte de résultat ({b['date_cloture'][:4]})",
                   f"Exercice clos le {b['date_cloture']} : {_eur(r0)} au bilan contre {_eur(r1)} au compte de résultat. "
                   "Les deux montants devraient être identiques ; une erreur de saisie de la liasse est possible.",
                   e, [{"exercice": b["date_cloture"], "resultat_au_bilan": r0, "resultat_au_compte_de_resultat": r1}], [sid])


def receivables_and_tax_debts(fb, e: Entity):
    from .accounts_audit import _years_apart

    saisis, sid = _saisis(e)
    normal = [b for b in saisis if b.get("type_bilan") in ("C", None)][-3:]
    if len(normal) >= 2 and _years_apart(normal[-2].get("date_cloture"), normal[-1].get("date_cloture")) == 1:
        a, b, when = normal[-2].get("postes") or {}, normal[-1].get("postes") or {}, normal[-1]["date_cloture"]
        r0, r1, ca0, ca1, total = a.get("autres_creances"), b.get("autres_creances"), a.get("chiffre_affaires"), b.get("chiffre_affaires"), b.get("total_bilan")
        if (r0 is not None and r1 and r1 >= 1.5 * r0 and r1 - r0 >= 50_000 and total and r1 >= 0.1 * total
                and ca0 and ca1 is not None and ca1 <= 1.1 * ca0):
            fb.add("AUTRES_CREANCES_HAUSSE", "legalite", "low", 0.4, f"{e.label} : autres créances portées de {_eur(r0)} à {_eur(r1)} ({when[:4]})",
                   f"Ce poste représente {r1 / total * 100:.0f} % du bilan, alors que le chiffre d'affaires est passé de {_eur(ca0)} à {_eur(ca1)}. "
                   "Il réunit la TVA à récupérer, les avances au groupe et les éventuels comptes courants débiteurs : la liasse publiée ne les distingue pas.",
                   e, [{"exercice": when, "autres_creances": r1, "autres_creances_precedentes": r0, "total_bilan": total}], [sid])
    rows = [(b["date_cloture"], (b.get("postes") or {}).get("dettes_fiscales_sociales"), (b.get("postes") or {}).get("disponibilites")) for b in normal]
    if len(rows) == 3 and all(d is not None and c is not None for _, d, c in rows) and all(
            _years_apart(x[0], y[0]) == 1 for x, y in zip(rows, rows[1:])):
        (_, d0, c0), (_, d1, _), (when, d2, c2) = rows
        if d0 < d1 < d2 and d2 >= 1.4 * d0 and d2 - d0 >= 30_000 and c2 <= 0.7 * c0:
            fb.add("DETTES_FISCALES_TRESORERIE", "legalite", "medium", 0.55,
                   f"{e.label} : dettes fiscales et sociales en hausse continue pendant que la trésorerie baisse ({when[:4]})",
                   f"Dettes fiscales et sociales : {_eur(d0)}, {_eur(d1)}, puis {_eur(d2)}. Trésorerie : {_eur(c0)} au départ, {_eur(c2)} à la fin. "
                   "Un échéancier a pu être accordé.",
                   e, [{"exercice": w, "dettes_fiscales_sociales": d, "disponibilites": c} for w, d, c in rows], [sid])


# ------------------------------------------------------------------ annonces BODACC
def _admin_changes(events: list[Event]) -> list[Event]:
    return [ev for ev in events if ev.category == "bodacc_modification" and ev.date and "administration" in normalize(ev.description)]


def _seat_moves(e: Entity) -> list[date]:
    return [d for d in map(_d, ((e.data or {}).get("bodacc") or {}).get("transferts_siege") or []) if d]


def address_and_management(fb, e: Entity, events: list[Event], collective: list[Event]):
    pairs = [(ev, move) for ev in _admin_changes(events) for move in _seat_moves(e) if abs((ev.date - move).days) <= 45]
    if not pairs:
        return
    opened = min((ev.date for ev in collective), default=None)
    if opened:
        close = [(ev, m) for ev, m in pairs if 0 <= (opened - max(ev.date, m)).days <= 365]
        if close:
            ev, move = close[-1]
            fb.add("SIEGE_ET_DIRIGEANT_MODIFIES", "legalite", "high", 0.6,
                   f"{e.label} : siège et dirigeant modifiés peu avant la procédure collective",
                   f"Changement de dirigeant publié le {ev.date}, transfert de siège publié le {move}, première annonce de procédure collective le {opened}.",
                   e, [{"changement_dirigeant": str(ev.date), "transfert_siege": str(move), "procedure": str(opened), "url": ev.url}],
                   [ev.source_id, *(e.source_ids or [])])
        return
    created = _d(_ident(e).get("date_creation"))
    comps = [(_d(g.get("date")), {normalize(r.get("nom")) for r in g.get("roles") or [] if not _is_cac(r.get("role"))})
             for g in (e.data or {}).get("gouvernance") or []]
    comps = [(d, names - {""}) for d, names in comps if d and names - {""}]
    for ev, move in reversed(pairs):
        before = next((names for d, names in reversed(comps) if d < ev.date), None)
        after = next((names for d, names in comps if d == ev.date), None)
        if created and (ev.date - created).days >= 5 * 365 and before and after and not before & after:
            fb.add("REMPLACEMENT_COMPLET_DIRECTION", "legalite", "low", 0.35,
                   f"{e.label} : direction entièrement remplacée et siège transféré en même temps ({ev.date})",
                   "C'est le plus souvent une cession de la société. Le même enchaînement s'observe quand un tiers dépose un faux procès-verbal au greffe : "
                   "la société peut alors être victime.",
                   e, [{"date": str(ev.date), "transfert_siege": str(move), "avant": sorted(before), "apres": sorted(after), "url": ev.url}],
                   [ev.source_id, *(e.source_ids or [])])
            return


def short_lived_profile(fb, e: Entity, rows: list[Financial], events: list[Event], collective: list[Event]):
    ident = _ident(e)
    created = _d(ident.get("date_creation"))
    ends = [d for d in (min((ev.date for ev in collective), default=None), _d(ident.get("date_fermeture"))) if d]
    if not created or not ends or not 0 <= (min(ends) - created).days <= 3 * 365:
        return
    end = min(ends)
    saisis, sid = _saisis(e)
    try:
        capital = next((b["postes"]["capital_social"] for b in reversed(saisis) if (b.get("postes") or {}).get("capital_social")), None) \
            or float(((e.data or {}).get("bodacc") or {}).get("capital") or 0)
    except (TypeError, ValueError):
        capital = 0
    ca = max((r.metrics.get("chiffre_d_affaires") or 0 for r in rows), default=0)
    clues = []
    if 0 < capital <= 1_000:
        clues.append(f"capital de {_eur(capital)}")
    if ca >= 300_000:
        clues.append(f"chiffre d'affaires de {_eur(ca)}")
    if ident.get("tranche_effectif_salarie") in ("NN", "00"):
        clues.append("aucun salarié connu")
    if str(ident.get("activite_principale") or "")[:2] in MAIN_OEUVRE:
        clues.append(f"secteur à forte main-d'œuvre ({MAIN_OEUVRE[ident['activite_principale'][:2]]})")
    if any(0 <= (end - d).days <= 365 for d in [ev.date for ev in _admin_changes(events)]):
        clues.append("dirigeant changé dans l'année précédant la fin")
    if any(0 <= (end - d).days <= 365 for d in _seat_moves(e)):
        clues.append("siège transféré dans l'année précédant la fin")
    if len(clues) >= 3:
        fb.add("PROFIL_SOCIETE_EPHEMERE", "legalite", "high" if len(clues) >= 5 else "medium", 0.4 + 0.05 * len(clues),
               f"{e.label} : profil de société éphémère ({len(clues)} indices)",
               f"Créée le {created}, en procédure collective ou fermée le {end}. Indices réunis : {', '.join(clues)}. "
               "Une jeune entreprise peut échouer sans fraude : c'est le cumul qui justifie un contrôle.",
               e, [{"creation": str(created), "fin": str(end), "indices": clues}], [sid, *(r.source_id for r in rows[-1:]), *(e.source_ids or [])])


def no_staff(fb, e: Entity, rows: list[Financial]):
    ident = _ident(e)
    naf = str(ident.get("activite_principale") or "")
    tranche = ident.get("tranche_effectif_salarie")
    if naf[:2] not in MAIN_OEUVRE or tranche not in ("NN", "00") or ident.get("caractere_employeur") == "O" or not rows:
        return
    last = rows[-1]
    ca = last.metrics.get("chiffre_d_affaires")
    saisis, sid = _saisis(e)
    if not ca or ca < 300_000 or any(((b.get("postes") or {}).get("salaires") or 0) > 0 for b in saisis[-2:]):
        return
    fb.add("CA_SANS_SALARIE_MAIN_OEUVRE", "legalite", "medium", 0.45 if tranche == "00" else 0.35,
           f"{e.label} : {_eur(ca)} de chiffre d'affaires sans salarié connu ({MAIN_OEUVRE[naf[:2]]})",
           f"Exercice clos le {last.fiscal_year_end}. Sirene indique « {TRANCHES_EFFECTIFS[tranche][2]} »"
           + (f" ({ident['annee_tranche_effectif_salarie']})" if ident.get("annee_tranche_effectif_salarie") else "")
           + ". L'activité peut être sous-traitée ou confiée à des intérimaires.",
           e, [{"exercice": str(last.fiscal_year_end), "chiffre_affaires": ca, "effectif_sirene": tranche, "naf": naf}],
           [last.source_id, sid, *(e.source_ids or [])])


def closed_with_negative_equity(fb, e: Entity, rows: list[Financial], in_procedure: bool):
    ident, closed = _ident(e), _d(_ident(e).get("date_fermeture"))
    # Sans lecture du BODACC, l'absence de procédure collective ne peut pas être affirmée
    if ident.get("etat_administratif") != "C" or not closed or in_procedure or not (e.data or {}).get("bodacc") or not rows:
        return
    last = rows[-1]
    af = last.metrics.get("autonomie_financiere")
    if af is None or af >= 0 or not 0 <= (closed - last.fiscal_year_end).days <= 730:
        return
    fb.add("FERMETURE_CAPITAUX_NEGATIFS", "legalite", "medium", 0.5,
           f"{e.label} : fermée le {closed} avec des capitaux propres négatifs",
           f"Aucune procédure collective n'a été trouvée au BODACC, alors que les derniers comptes ({last.fiscal_year_end}) montrent plus de dettes "
           "que d'actifs. Les dettes ont pu être réglées ou abandonnées avant la fermeture.",
           e, [{"exercice": str(last.fiscal_year_end), "autonomie_financiere": af, "date_fermeture": str(closed)}],
           [last.source_id, *(e.source_ids or [])])


MONTANT = re.compile(r"\d[\d .]*(?:,\d{1,2})?\s*(?:€|k€|euros?\b|eur\b)")


def named_debtor(extract: str, managers: list[Entity]) -> str | None:
    """Dirigeant personne physique nommé dans un extrait qui donne aussi un montant : le compte débiteur est alors établi."""
    text = normalize(extract)
    if not MONTANT.search(text):
        return None
    for p in managers:
        nom = normalize((p.data or {}).get("nom"))
        prenom = (normalize((p.data or {}).get("prenoms")).split() or [""])[0]
        if len(nom) >= 3 and len(prenom) >= 2 and re.search(rf"\b{re.escape(nom)}\b", text) and re.search(rf"\b{re.escape(prenom)}\b", text):
            return p.label
    return None


def debit_accounts(fb, e: Entity, managers: list[Entity]):
    for a in (e.data or {}).get("audit_documents") or []:
        hits = (a.get("marqueurs") or {}).get("compte_courant_debiteur") or []
        if hits and a.get("texte_exploitable"):
            # Interdit aux personnes physiques qui dirigent une SARL, une SA ou une SAS. Critique seulement si la page donne le
            # montant et nomme un dirigeant ; une simple formule reste un indice.
            debtor = next((d for h in hits if (d := named_debtor(h["extrait"], managers))), None) if form_of(e) in ("SARL", "SA", "SAS") else None
            fb.add("COMPTE_COURANT_DEBITEUR", "legalite", "critical" if debtor else "high", 0.7 if debtor else 0.5,
                   f"{e.label} : compte courant débiteur ou avance à un dirigeant mentionné (comptes {a.get('date_cloture')})",
                   (f"L'extrait donne un montant et nomme {debtor}, dirigeant personne physique. " if debtor else "") +
                   "La formulation a été relevée dans le texte des comptes déposés. L'extrait peut citer une clause ou une situation déjà soldée : lire la page.",
                   e, [{"exercice": a.get("date_cloture"), "page": h["page"], "extrait": h["extrait"], "url": a.get("url")} for h in hits[:4]],
                   [a.get("source_id")])


def regulated_activity(fb, e: Entity):
    naf = str(_ident(e).get("activite_principale") or "")
    if naf in REGLEMENTEES:
        what, where = REGLEMENTEES[naf]
        fb.add("ACTIVITE_REGLEMENTEE", "legalite", "info", 0.9, f"{e.label} : activité réglementée ({what})",
               f"Code d'activité {naf}. L'exercice suppose une habilitation à contrôler : {where}. Aucune anomalie n'est constatée.",
               e, [{"naf": naf, "habilitation": where}], e.source_ids)


# ------------------------------------------------------------------ actes
def acts_flags(fb, root: Entity | None, by_id: dict[str, Entity]):
    lectures = ((root.data or {}).get("lecture_actes") or {}).get("societes") if root is not None else None
    for s in lectures or []:
        ent = by_id.get(s.get("entity_id"))
        if ent is None:
            continue
        cautions = [(d, m) for d in s.get("documents") or [] for m in (d.get("faits") or {}).get("mentions") or []
                    if m.get("code") == "caution" and m.get("statut") == "lu"
                    and not re.search(r"\b(neant|aucune?|sans objet)\b", normalize(m.get("extrait")))]
        if cautions:
            fb.add("CAUTION_DONNEE", "legalite", "low", 0.45, f"{ent.label} : caution ou garantie donnée",
                   "Mention relevée dans les documents déposés. Donner une caution est courant ; tout dépend de la dette garantie.",
                   ent, [{"document": d.get("document"), "page": m.get("page"), "extrait": m.get("extrait")} for d, m in cautions[:5]],
                   [d.get("source_id") for d, _ in cautions])
        ops = defaultdict(list)
        for o in s.get("operations") or []:
            if o.get("type") in ("reduction_capital", "augmentation_capital"):
                ops[o.get("document_id")].append(o)
        for group in ops.values():
            if {o["type"] for o in group} == {"reduction_capital", "augmentation_capital"}:
                fb.add("REDUCTION_PUIS_AUGMENTATION", "legalite", "low", 0.4,
                       f"{ent.label} : réduction puis augmentation de capital dans le même acte",
                       "Ce montage (« coup d'accordéon ») sert le plus souvent à apurer des pertes. Vérifier si tous les associés ont pu souscrire.",
                       ent, [{"document": o.get("document"), "page": o.get("page"), "operation": o.get("resume")} for o in group[:6]],
                       [o.get("source_id") for o in group])


def mandate_and_contribution_flags(fb, root: Entity | None, entities: list[Entity], relations: list[Relation], today: date | None):
    by_id = {e.id: e for e in entities}
    heads = defaultdict(list)
    for r in relations:
        if r.kind in ("dirigeant", "dirigeant_pm", "commissaire_aux_comptes") and r.source_id in by_id:
            heads[r.target_id].append(r)
    for s in ((root.data or {}).get("lecture_actes") or {}).get("societes") or [] if root is not None else []:
        ent = by_id.get(s.get("entity_id"))
        if ent is None or _ident(ent).get("etat_administratif") == "C":
            continue
        docs = sorted((d for d in s.get("documents") or [] if d.get("faits")), key=lambda d: d.get("date_document") or "")
        filed = s.get("depots_actes") or []
        fb.guard("mandats échus", ent, expired_mandates, ent, docs, filed, heads.get(ent.id, []), by_id, today or date.today())
        fb.guard("apports en nature", ent, contributions, ent, docs, filed)


def _expiry(decided: date, duree: dict) -> date | None:
    """Échéance la plus tardive compatible avec l'acte : une date de dépôt suit la décision, et un mandat compté en
    exercices prend fin à l'assemblée qui approuve les comptes, jusqu'à six mois après la clôture."""
    last = _d(duree.get("dernier_exercice"))
    if last:
        return last + timedelta(days=183)
    if not duree.get("nombre"):
        return None
    return decided + timedelta(days=round(365.25 * duree["nombre"]) + (183 if duree["unite"] == "exercices" else 0))


def expired_mandates(fb, ent: Entity, docs: list[dict], filed: list[dict], heads: list[Relation], by_id: dict[str, Entity], today: date):
    decisions = [(d, m) for d in docs if d.get("date_document") for m in d["faits"].get("mandats") or []
                 if m.get("action") in ("nomination", "renouvellement")]
    rules = [(d, r) for d in docs for r in d["faits"].get("durees_mandats") or [] if r.get("statut") == "lu"]
    for rel in heads:
        who = by_id[rel.source_id]
        data = who.data or {}
        ref = ({"type": "societe", "label": who.label, "siren": who.siren} if who.kind == "company" else
               {"type": "personne", "nom": data.get("nom") or who.label, "prenoms": data.get("prenoms"), "naissance": (data.get("date_de_naissance") or "")[:7]})
        family = role_family(rel.role) or ("commissaire aux comptes" if rel.kind == "commissaire_aux_comptes" else None)
        own = [(d, m) for d, m in decisions if same_holder(ref, m["qui"]) and role_family(m.get("fonction")) == family]
        if not family or not own:
            continue
        doc, m = own[-1]
        if m.get("statut") != "lu":
            continue  # la dernière décision est mal lue : rien ne peut être affirmé
        duree, origin = m.get("duree"), "l'acte"
        if not duree:
            rule = next(((d, r) for d, r in reversed(rules) if r["fonction"] == family), None)
            if rule:
                duree, origin = rule[1]["duree"], "les statuts"
            elif family == "commissaire aux comptes":
                duree, origin = {"nombre": 6, "unite": "exercices"}, "la loi"
        decided = _d(doc["date_document"])
        end = _expiry(decided, duree) if duree and decided else None
        if not end or (today - end).days <= 183:
            continue
        # Un acte déposé depuis, dont le titre touche aux mandats, peut contenir le renouvellement même s'il n'a pas été compris
        if any(str(x.get("date") or "")[:10] > str(decided) and re.search(r"renouvel|nomination|mandat|changement", normalize(x.get("titre"))) for x in filed):
            continue
        length = (f"jusqu'à l'approbation des comptes clos le {duree['dernier_exercice']}" if duree.get("dernier_exercice")
                  else f"{duree['nombre']} {duree['unite']}")
        unread = max(0, len(filed) - sum(1 for d in docs if d.get("kind") == "acte"))
        fb.add("MANDAT_EXPIRE", "legalite", "low", 0.45 if origin == "l'acte" else 0.35,
               f"{ent.label} : mandat de {who.label} ({m['fonction']}) apparemment échu, sans renouvellement trouvé",
               f"{'Renouvellement' if m['action'] == 'renouvellement' else 'Nomination'} dans un acte déposé le {decided}. Durée selon {origin} : {length}, "
               f"soit une échéance estimée au plus tard au {end}. Cette personne figure toujours au registre. Un renouvellement à l'identique "
               "n'est pas toujours déposé au greffe : son absence ne prouve pas qu'il n'a pas eu lieu."
               + (f" {unread} acte(s) déposé(s) n'ont pas été lus." if unread else ""),
               ent, [{"document": doc.get("document"), "page": m.get("page"), "extrait": m.get("extrait"), "echeance_estimee": str(end)}],
               [doc.get("source_id"), *(rel.source_ids or [])])


def contributions(fb, ent: Entity, docs: list[dict], filed: list[dict]):
    form = form_of(ent)
    if form not in ("SARL", "SA", "SAS"):
        return  # les autres formes ne sont pas soumises à ce contrôle
    found = {}
    for d in docs:
        for a in d["faits"].get("apports_nature") or []:
            if a.get("statut") == "lu" and a["valeur"] > SEUIL_APPORT:
                found.setdefault(a["valeur"], (d, a))  # les statuts mis à jour répètent les apports d'origine
    audit = [(d, c) for d in docs for c in d["faits"].get("commissaire_apports") or [] if c.get("statut") == "lu"]
    for d, c in audit:
        if c["constat"] == "reserve":
            fb.add("APPORT_VALEUR_CONTESTEE", "legalite", "high", 0.5, f"{ent.label} : réserve sur la valeur d'un apport",
                   "Formulation relevée dans un acte qui cite un commissaire aux apports. Lire la conclusion complète du rapport avant toute interprétation.",
                   ent, [{"document": d.get("document"), "page": c.get("page"), "extrait": c.get("extrait")}], [d.get("source_id")])
    if not found:
        return
    items = [{"document": d.get("document"), "page": a.get("page"), "valeur": a["valeur"], "biens": ", ".join(a.get("biens") or []) or None,
              "extrait": a.get("extrait")} for d, a in found.values()]
    sources = [d.get("source_id") for d, _ in found.values()]
    amounts = ", ".join(_eur(v) for v in sorted(found, reverse=True)[:4])
    fb.add("APPORT_NATURE_IMPORTANT", "legalite", "info", 0.6, f"{ent.label} : apport en nature de {amounts}",
           "Valeur retenue dans l'acte. Elle se compare au rapport du commissaire aux apports et aux comptes de la société ou de l'activité apportée. "
           "Aucune anomalie n'est constatée.", ent, items[:6], sources)
    if any(c["constat"] == "intervention" for _, c in audit) or any(
            re.search(r"commissaires? (?:aux apports|a la fusion|a la scission)", normalize(x.get("titre"))) for x in filed):
        return
    waived = next(((d, c) for d, c in audit if c["constat"] == "dispense"), None)
    if waived and form != "SA":
        fb.add("APPORT_SANS_COMMISSAIRE", "legalite", "medium", 0.5, f"{ent.label} : apport en nature de {amounts} avec dispense de commissaire aux apports",
               f"Les associés peuvent se dispenser d'un commissaire aux apports si aucun apport ne dépasse {_eur(SEUIL_APPORT)} et si l'ensemble ne dépasse pas "
               "la moitié du capital. La valeur lue peut réunir plusieurs apports plus petits.",
               ent, items[:6] + [{"document": waived[0].get("document"), "page": waived[1].get("page"), "extrait": waived[1].get("extrait")}],
               [*sources, waived[0].get("source_id")])
    else:
        fb.add("APPORT_SANS_COMMISSAIRE", "legalite", "low", 0.35, f"{ent.label} : aucun commissaire aux apports trouvé pour un apport en nature de {amounts}",
               "Ni les actes lus ni les intitulés des dépôts ne citent son rapport. Il peut se trouver dans un acte non lu ou annexé sous un autre titre.",
               ent, items[:6], sources)


# ------------------------------------------------------------------ intérêts communs
def shared_interest_flags(fb, root: Entity | None, entities: list[Entity], relations: list[Relation], events: list[Event],
                          rows_by_entity: dict, collective: dict[str, list[Event]]):
    by_id = {e.id: e for e in entities}
    heads, past, auditors = defaultdict(set), defaultdict(set), defaultdict(set)
    for r in relations:
        if r.source_id not in by_id or r.target_id not in by_id:
            continue
        if r.kind == "commissaire_aux_comptes" or _is_cac(r.role):
            auditors[r.source_id].add(r.target_id)
        elif r.kind in ("dirigeant", "dirigeant_pm"):
            heads[r.target_id].add(r.source_id)
            past[r.target_id].add(r.source_id)
        elif r.kind == "ancien_dirigeant":
            past[r.target_id].add(r.source_id)
    active = [e for e in entities if e.kind == "company" and _ident(e).get("etat_administratif") != "C"]
    naf = {e.id: str(_ident(e).get("activite_principale") or "") for e in active}
    trading = [e for e in active if naf[e.id] and naf[e.id][:2] not in ("64", "68", "70", "69", "94")]
    raised = {f.entity_id for f in fb.items if f.code == "CHARGES_EXTERNES_HAUSSE"}
    for h in active:
        if naf[h.id] in HOLDING_CONSEIL:
            holding_without_means(fb, h, [t for t in trading if t.id != h.id and (h.id in heads[t.id] or heads[h.id] & heads[t.id])],
                                  rows_by_entity.get(h.id, []), raised)
        elif naf[h.id] in IMMOBILIER:
            where = address_signature(((h.data or {}).get("siege") or {}).get("adresse") or _ident(h).get("siege_adresse"))
            for t in trading:
                common = heads[h.id] & heads[t.id]
                if where and common and where == address_signature(((t.data or {}).get("siege") or {}).get("adresse") or _ident(t).get("siege_adresse")):
                    fb.add("SCI_MEME_ADRESSE", "legalite", "info", 0.7, f"{h.label} et {t.label} : même adresse et même dirigeant",
                           "La société immobilière est peut-être le bailleur de la société d'exploitation. Le loyer n'est pas publié ; aucune anomalie n'est constatée.",
                           t, [{"societe_immobiliere": h.label, "siren": h.siren, "dirigeants_communs": sorted(by_id[i].label for i in common)}],
                           [*(h.source_ids or []), *(t.source_ids or [])])
    funds_sold(fb, by_id, past, events, collective)
    for aid, clients in auditors.items():
        # Mandat propre du commissaire personne physique, ou des dirigeants du cabinet
        people = [by_id[aid]] if by_id[aid].kind == "person" else [by_id[i] for i in heads[aid] if by_id[i].kind == "person"]
        for p in people:
            others = [t for t in trading if p.id in heads[t.id] and t.id not in clients and t.id != aid]
            if others:
                fb.add("CAC_ACTIVITE_COMMERCIALE", "legalite", "low", 0.35,
                       f"{p.label} : activité commerciale à vérifier pour un {'commissaire aux comptes' if p.id == aid else 'dirigeant de cabinet de commissariat aux comptes'}",
                       f"Dirige aussi {', '.join(t.label for t in others[:4])}. Un dirigeant de cabinet n'est pas toujours commissaire aux comptes lui-même. "
                       "La conformité de cette incompatibilité au droit européen est discutée devant la Cour de justice (renvoi du Conseil d'État du 2 octobre 2026).",
                       p, [{"societe": t.label, "siren": t.siren, "naf": naf[t.id]} for t in others[:8]], [*(p.source_ids or []), *(s for t in others for s in t.source_ids or [])])
    if root is not None and root.kind == "company" and str(_ident(root).get("nature_juridique") or "").startswith("92"):
        linked = [(t, heads[root.id] & heads[t.id]) for t in trading if t.id != root.id and heads[root.id] & heads[t.id]]
        if linked:
            fb.add("ASSOCIATION_DIRIGEANT_SOCIETE", "legalite", "low", 0.35, f"{root.label} : dirigeant(s) également à la tête de {len(linked)} société(s) commerciale(s)",
                   "Situation légale en elle-même. Si l'association paie l'une de ces sociétés, la convention doit figurer dans un rapport soumis aux adhérents. "
                   "Aucun paiement n'est constaté ici.",
                   root, [{"societe": t.label, "siren": t.siren, "dirigeants_communs": sorted(by_id[i].label for i in c)} for t, c in linked[:8]],
                   [*(root.source_ids or []), *(s for t, _ in linked for s in t.source_ids or [])])


def holding_without_means(fb, h: Entity, clients: list[Entity], rows: list[Financial], raised: set[str]):
    ident = _ident(h)
    saisis, sid = _saisis(h)
    ca = next((r.metrics["chiffre_d_affaires"] for r in sorted(rows, key=lambda r: r.fiscal_year_end, reverse=True) if r.metrics.get("chiffre_d_affaires")), None)
    if not clients or not ca or ca < 100_000 or ident.get("tranche_effectif_salarie") not in ("NN", "00") or ident.get("caractere_employeur") == "O" \
            or any(((b.get("postes") or {}).get("salaires") or 0) > 0 for b in saisis[-2:]):
        return
    both = [t for t in clients if t.id in raised]
    fb.add("HOLDING_SANS_MOYENS", "legalite", "medium" if both else "low", 0.5 if both else 0.35,
           f"{h.label} : {_eur(ca)} de chiffre d'affaires sans salarié connu, dirigeant commun avec {len(clients)} société(s) d'exploitation",
           "Ce chiffre d'affaires peut venir de prestations facturées à ces sociétés ; les comptes publiés ne nomment pas les clients. "
           + (f"Les charges externes de {', '.join(t.label for t in both[:3])} ont fortement augmenté. " if both else "")
           + "Un dirigeant non salarié peut assurer lui-même de vraies prestations.",
           h, [{"societe_exploitation": t.label, "siren": t.siren, "charges_externes_en_hausse": t.id in raised} for t in clients[:8]],
           [*(r.source_id for r in rows[-1:]), sid, *(h.source_ids or [])])


def funds_sold(fb, by_id: dict[str, Entity], past: dict[str, set], events: list[Event], collective: dict[str, list[Event]]):
    by_siren = {e.siren: e for e in by_id.values() if e.kind == "company" and e.siren}
    seen = set()
    for ev in events:
        if ev.category not in ("bodacc_vente", "bodacc_creation") or not ev.date:
            continue
        parties = [by_siren[s] for s in (ev.data or {}).get("registre") or [] if s in by_siren]
        previous = re.sub(r"\D", "", str((ev.data or {}).get("precedent_exploitant") or ""))
        parties += [e for s, e in by_siren.items() if s in previous and e not in parties]
        for seller in parties:
            opened = min((c.date for c in collective.get(seller.id, [])), default=None)
            if not opened or not 0 <= (opened - ev.date).days <= 548:
                continue
            for buyer in parties:
                common = past[seller.id] & past[buyer.id]
                if buyer.id == seller.id or not common or (seller.id, buyer.id) in seen:
                    continue
                seen.add((seller.id, buyer.id))
                sure = seller.siren in previous
                fb.add("FONDS_CEDE_AVANT_PROCEDURE", "legalite", "high" if sure else "medium", 0.65 if sure else 0.45,
                       f"{seller.label} et {buyer.label} : vente de fonds publiée {(opened - ev.date).days} jours avant la procédure collective",
                       f"L'annonce du {ev.date} réunit deux sociétés qui ont eu un dirigeant commun. Première annonce de procédure collective de {seller.label} : {opened}. "
                       + ("" if sure else "Le sens de la vente n'est pas établi par l'annonce. ") + "Le prix et son paiement sont à vérifier.",
                       seller, [{"annonce": str(ev.date), "procedure": str(opened), "autre_societe": buyer.label, "siren": buyer.siren,
                                 "dirigeants_communs": sorted(by_id[i].label for i in common), "url": ev.url}], [ev.source_id, *(seller.source_ids or [])])


# ------------------------------------------------------------------ réseau
def network_flags(fb, entities: list[Entity], relations: list[Relation], collective: dict[str, list[Event]]):
    by_id = {e.id: e for e in entities}
    links = [r for r in relations if r.source_id in by_id and r.target_id in by_id]
    mandates = defaultdict(list)   # personne ou société -> mandats de direction en cours
    all_time = defaultdict(set)    # personne -> sociétés dirigées, présentes et passées
    directors = defaultdict(set)   # société -> dirigeants en cours (hors commissaires aux comptes)
    auditors = defaultdict(set)    # société -> commissaires aux comptes
    holders = defaultdict(list)
    for r in links:
        if r.kind == "commissaire_aux_comptes" or r.kind in ("dirigeant", "ancien_dirigeant") and _is_cac(r.role):
            auditors[r.target_id].add(r.source_id)
        elif r.kind in ("dirigeant", "dirigeant_pm"):
            mandates[r.source_id].append(r)
            directors[r.target_id].add(r.source_id)
            all_time[r.source_id].add(r.target_id)
        elif r.kind == "ancien_dirigeant":
            all_time[r.source_id].add(r.target_id)
        elif r.kind == "actionnaire":
            holders[r.target_id].append(r)

    persons = [e for e in entities if e.kind == "person"]
    for p in persons:
        sure = bool((p.data or {}).get("date_de_naissance"))
        sa_mandates(fb, p, mandates.get(p.id, []), by_id, sure)
        companies_around_procedures(fb, p, [by_id[i] for i in all_time.get(p.id, ())], collective, sure)

    for cid, rels in holders.items():
        ownership(fb, by_id[cid], rels, by_id, directors)
    for cid, ids in auditors.items():
        auditor_links(fb, by_id[cid], ids, by_id, directors)


def sa_mandates(fb, p: Entity, rels: list[Relation], by_id: dict[str, Entity], sure: bool):
    held, chief = {}, {}
    for r in rels:
        c = by_id[r.target_id]
        role = normalize(r.role)
        if form_of(c) != "SA" or _ident(c).get("etat_administratif") == "C":
            continue
        general = "directeur general" in role and "delegue" not in role or "directoire" in role
        if general or any(k in role for k in ("administrat", "conseil de surveillance")):
            held[c.id] = r
            if general:
                chief[c.id] = r
    if len(held) <= 5 and len(chief) <= 2:
        return
    what = [f"{len(held)} mandats dans des sociétés anonymes (plafond général : 5)"] if len(held) > 5 else []
    what += [f"{len(chief)} mandats de direction générale ou de directoire (1 en principe, 2 par exception)"] if len(chief) > 2 else []
    fb.add("CUMUL_MANDATS_SA", "legalite", "medium", 0.5 if sure else 0.25, f"{p.label} : cumul de mandats de SA à vérifier",
           "Relevé au registre : " + " ; ".join(what) + ". Les mandats exercés dans des filiales contrôlées peuvent ne pas compter."
           + ("" if sure else " Date de naissance inconnue : des homonymes peuvent être mélangés."),
           p, [{"societe": by_id[i].label, "siren": by_id[i].siren, "role": r.role} for i, r in held.items()],
           [s for r in held.values() for s in r.source_ids or []])


def companies_around_procedures(fb, p: Entity, companies: list[Entity], collective: dict, sure: bool):
    for failed in companies:
        opened = min((ev.date for ev in collective.get(failed.id, [])), default=None)
        if not opened:
            continue
        for new in companies:
            created = _d(_ident(new).get("date_creation"))
            if new.id == failed.id or not created or not -365 <= (created - opened).days <= 92:
                continue
            naf_a, naf_b = (str(_ident(x).get("activite_principale") or "")[:2] for x in (failed, new))
            same_naf = bool(naf_a) and naf_a == naf_b and naf_a not in ("64", "68", "70")  # holdings, immobilier, conseil : trop courant
            addr_a, addr_b = (address_signature(((x.data or {}).get("siege") or {}).get("adresse") or _ident(x).get("siege_adresse")) for x in (failed, new))
            same_addr = bool(addr_a) and addr_a == addr_b
            if not (same_naf or same_addr):
                continue
            common = " et ".join(t for t, ok in (("la même activité", same_naf), ("la même adresse de siège", same_addr)) if ok)
            fb.add("SOCIETE_CREEE_AUTOUR_PROCEDURE", "legalite", "high" if same_naf and same_addr else "medium", (0.6 if same_naf and same_addr else 0.45) * (1 if sure else 0.5),
                   f"{new.label} créée {'avant' if created <= opened else 'après'} la procédure collective de {failed.label}",
                   f"{p.label} a dirigé les deux sociétés. {new.label} a été créée le {created}, et la première annonce de procédure collective de "
                   f"{failed.label} date du {opened}. Elles ont {common}. Aucun transfert d'actif n'est constaté à ce stade."
                   + ("" if sure else " Date de naissance du dirigeant inconnue : homonymie possible."),
                   new, [{"dirigeant": p.label, "societe_en_procedure": failed.label, "siren": failed.siren, "premiere_annonce": str(opened),
                          "nouvelle_societe": new.label, "siren_nouvelle": new.siren, "creation": str(created)}],
                   [*(ev.source_id for ev in collective[failed.id][:3]), *(new.source_ids or [])])


def ownership(fb, c: Entity, rels: list[Relation], by_id: dict[str, Entity], directors: dict[str, set]):
    shares = [(by_id[r.source_id], r, (r.data or {}).get("pourcentage")) for r in rels]
    current = directors.get(c.id, set())
    for who, r, pct in shares:
        if who.kind != "person" or not pct or pct <= 50 or who.id in current or not current:
            continue
        key = (normalize((who.data or {}).get("nom")), normalize(split_prenoms((who.data or {}).get("prenoms"))))
        same = any(by_id[i].kind == "person" and key == (normalize((by_id[i].data or {}).get("nom")), normalize(split_prenoms((by_id[i].data or {}).get("prenoms"))))
                   for i in current)
        through = any(by_id[i].kind == "company" and who.id in directors.get(i, set()) for i in current)
        if same or through:
            continue  # il dirige déjà, en personne ou par sa holding
        banned = bool(((who.data or {}).get("sanctions_bodacc") or {}).get("resultats"))
        fb.add("ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT", "legalite", "medium" if banned else "low", 0.5,
               f"{c.label} : {who.label} détient {pct:g} % sans mandat de direction connu",
               "Situation légale en elle-même : un associé majoritaire peut confier la direction à un tiers. Elle mérite un contrôle si cette "
               "personne prend en fait les décisions."
               + (" Un jugement d'interdiction de gérer ou de faillite personnelle est publié à ce nom : identité et dates à vérifier." if banned else ""),
               c, [{"associe": who.label, "pourcentage": pct, "source": r.role, "dirigeants_au_registre": sorted(by_id[i].label for i in current)}], r.source_ids)
    under = [(who, r, pct) for who, r, pct in shares if who.kind == "company" and pct and 20 <= pct <= 25]
    if len(under) >= 2:
        count = defaultdict(set)
        for who, _, _ in under:
            for d in directors.get(who.id, set()):
                count[d].add(who.id)
        common = [by_id[d].label for d, ids in count.items() if len(ids) >= 2]
        if common or len(under) >= 3:
            fb.add("DETENTION_SOUS_SEUIL_RBE", "legalite", "medium" if common else "low", 0.55 if common else 0.35,
                   f"{c.label} : {len(under)} sociétés détiennent chacune entre 20 et 25 % du capital",
                   ("Elles ont un dirigeant commun : " + ", ".join(common[:4]) + ". " if common else "Aucun dirigeant commun n'est connu. ")
                   + "Prise séparément, chacune reste au plus au seuil de 25 % ; leurs détentions s'additionnent si une même personne les contrôle.",
                   c, [{"associe": who.label, "siren": who.siren, "pourcentage": pct} for who, _, pct in under], [s for _, r, _ in under for s in r.source_ids or []])


def auditor_links(fb, c: Entity, auditor_ids: set[str], by_id: dict[str, Entity], directors: dict[str, set]):
    managers = [by_id[i] for i in directors.get(c.id, set()) if i not in auditor_ids]
    for aid in auditor_ids:
        aud = by_id[aid]
        # Sociétés où le commissaire aux comptes (ou un dirigeant de son cabinet) siège avec un dirigeant de la société contrôlée
        side = {aid} | (directors.get(aid, set()) if aud.kind == "company" else set())
        shared = [(m, by_id[cid]) for cid, ds in directors.items() if cid not in (c.id, aid) for m in managers if m.id in ds and side & (ds - {m.id})]
        inside = [m for m in managers if m.id in side]
        family = [m for m in managers for x in side if m.id not in side and by_id[x].kind == m.kind == "person"
                  and normalize((m.data or {}).get("nom")) and normalize((m.data or {}).get("nom")) == normalize((by_id[x].data or {}).get("nom"))]
        if not (shared or inside or family):
            continue
        facts = [f"{m.label} dirige aussi le cabinet {aud.label}" for m in inside]
        facts += [f"{m.label} siège avec {aud.label} (ou un dirigeant du cabinet) chez {o.label}" for m, o in shared[:4]]
        facts += [f"{m.label} porte le même nom de famille que le commissaire aux comptes {aud.label} ou un dirigeant du cabinet" for m in family[:4]]
        strong = bool(shared or inside)
        fb.add("CAC_LIEN_DIRIGEANT", "legalite", "high" if strong else "low", 0.6 if strong else 0.3,
               f"{c.label} : lien possible entre un dirigeant et le commissaire aux comptes {aud.label}",
               " ; ".join(facts) + ".", c, [{"constat": f} for f in facts], [*(aud.source_ids or []), *(c.source_ids or [])])
