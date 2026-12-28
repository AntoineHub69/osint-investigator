"""Synthèse exécutive structurée : faits marquants, montages détectés, qualifications possibles, pistes à mener à la main.

Elle est construite par règles à partir des signaux, sans modèle d'IA : chaque ligne renvoie à un signal, et chaque article
de loi vient de la table vérifiée (legal.py). L'IA, si elle est configurée, rédige un récit à partir de ces mêmes éléments ;
un article qu'elle citerait hors de cette liste fait rejeter son texte."""
from __future__ import annotations

import re

from ..models import Entity, RedFlag
from . import legal

ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
MONTAGES = {
    "Réseau circulaire ou contrôle en cascade": ("PARTICIPATIONS_CIRCULAIRES", "STRUCTURE_COMPLEXE", "DETENTION_SOUS_SEUIL_RBE"),
    "Holding ou société immobilière liée": ("HOLDING_SANS_MOYENS", "SCI_LIEE_AUTRE_DOSSIER", "SCI_MEME_ADRESSE", "CONSEIL_UNIPERSONNEL"),
    "Sociétés successives ou éphémères": ("CARROUSEL_DIRIGEANT", "CARROUSEL_DOMICILIATION", "PROFIL_SOCIETE_EPHEMERE", "SOCIETES_EPHEMERES_DIRIGEANT",
                                          "SOCIETES_DEFAILLANTES_DIRIGEANT"),
    "Transfert d'activité autour d'une procédure": ("SOCIETE_CREEE_AUTOUR_PROCEDURE", "REPRISE_ACTIFS_SOCIETE_LIEE", "FONDS_CEDE_AVANT_PROCEDURE",
                                                    "SIEGE_ET_DIRIGEANT_MODIFIES", "NOMINATIONS_AVANT_PROCEDURE"),
    "Direction de fait ou prête-nom": ("ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT", "PERSONNE_ACTES_HORS_REGISTRE", "REMPLACEMENT_COMPLET_DIRECTION"),
    "Conflit d'intérêts public ou d'audit": ("ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS", "ELU_LIE_ATTRIBUTAIRE", "ELU_ET_LOBBYISTE_ASSOCIES",
                                             "CAC_LIEN_DIRIGEANT", "CAC_INTERETS_COMMUNS"),
    "Lien avec un autre dossier": ("PONT_ENTRE_DOSSIERS",),
}
# Infraction ou manquement que visent les textes de chaque règle. Absent : obligation formelle, sans qualification proposée.
QUALIFICATION = {
    "Abus de biens sociaux ou comptes infidèles": ("COMPTE_COURANT_DEBITEUR", "CAUTION_DONNEE", "CHARGES_EXTERNES_HAUSSE", "HOLDING_SANS_MOYENS",
                                                   "COMPTES_OUVERTURE_INCOHERENTS", "SCI_LIEE_AUTRE_DOSSIER", "CERTIFICATION_REFUSEE"),
    "Dividendes fictifs": ("DISTRIBUTION_CAPITAUX_INSUFFISANTS", "DISTRIBUTION_SUPERIEURE_RESULTAT"),
    "Banqueroute ou détournement d'actif": ("SOCIETE_CREEE_AUTOUR_PROCEDURE", "REPRISE_ACTIFS_SOCIETE_LIEE", "FONDS_CEDE_AVANT_PROCEDURE",
                                            "CARROUSEL_DIRIGEANT", "SOCIETES_EPHEMERES_DIRIGEANT", "SOCIETES_DEFAILLANTES_DIRIGEANT"),
    "Prise illégale d'intérêts": ("ELU_ACHETEUR_MARCHES", "ELU_MARCHES_PUBLICS", "ELU_LIE_ATTRIBUTAIRE"),
    "Travail dissimulé": ("CA_SANS_SALARIE_MAIN_OEUVRE",),
    "Exercice de fonctions malgré une interdiction": ("SANCTION_DIRIGEANT",),
    "Gestion de fait": ("ACTIONNAIRE_MAJORITAIRE_NON_DIRIGEANT", "PERSONNE_ACTES_HORS_REGISTRE"),
    "Participations réciproques irrégulières": ("PARTICIPATIONS_CIRCULAIRES",),
    "Manquement à l'indépendance du commissaire aux comptes": ("CAC_LIEN_DIRIGEANT", "CAC_INTERETS_COMMUNS"),
    "Apport en nature surévalué": ("APPORT_VALEUR_CONTESTEE",),
    "Défaut de dépôt ou d'approbation des comptes": ("COMPTES_NON_DEPOSES", "DEPOT_TARDIF"),
}
EMPTY = {"faits": [], "montages": [], "qualifications": [], "pistes": []}
AVERTISSEMENT = "Ces qualifications sont des hypothèses à vérifier. Seul un juge peut établir une infraction."


def build(flags: list[RedFlag], by_id: dict[str, Entity], detail: dict | None = None) -> dict:
    points = {s["flag_id"]: s["points"] for s in (detail or {}).get("signaux") or []}
    ranked = sorted((f for f in flags if f.severity != "info"), key=lambda f: (-points.get(f.id, 0), -ORDER[f.severity], f.title))

    def line(f: RedFlag) -> dict:
        return {"texte": f.title, "flag_id": f.id, "gravite": f.severity}

    def group(table: dict) -> list[tuple[str, list[RedFlag]]]:
        found = [(name, [f for f in ranked if f.code in codes]) for name, codes in table.items()]
        found = [(n, fs) for n, fs in found if fs]
        return sorted(found, key=lambda x: -max(ORDER[f.severity] for f in x[1]))

    quals = []
    for name, fs in group(QUALIFICATION):
        refs = {}
        for f in fs:
            for t in legal.flag_legal(f, by_id.get(f.entity_id))["textes"]:
                refs.setdefault(t["ref"] + t["texte"], t)
        if refs:  # aucun texte applicable à la forme de la société : pas de qualification proposée
            quals.append({"nom": name, "textes": list(refs.values())[:6], "indices": [line(f) for f in fs[:4]]})
    todo = {}
    for f in ranked:
        text = legal.RULE_LEGAL.get(f.code, ((), None))[1]
        if text and text not in todo:
            todo[text] = {"texte": text, "motif": f.title, "flag_id": f.id}
    clusters = [{"nom": "Indices concordants : " + c["nom"], "indices": [{"texte": t} for t in c["signaux"]]} for c in (detail or {}).get("faisceaux") or []]
    return {"faits": [line(f) for f in ranked[:6]],
            "montages": clusters + [{"nom": n, "indices": [line(f) for f in fs[:4]]} for n, fs in group(MONTAGES)],
            "qualifications": quals, "pistes": list(todo.values())[:8], "avertissement": AVERTISSEMENT}


def articles(text: str) -> set[str]:
    """Numéros d'articles cités, sans espaces ni points : « art. L. 241-3 » donne « L241-3 »."""
    out = {re.sub(r"[\s.]", "", m) for m in re.findall(r"\b[LRD]\.?\s?\d{3,4}(?:-\d+){0,3}", text)}
    return out | set(re.findall(r"\barticles?\s+(\d{3,4}-\d+(?:-\d+)?)", text)) | set(re.findall(r"\bart\.\s+(\d{3,4}-\d+(?:-\d+)?)", text))


def allowed(synthese: dict) -> set[str]:
    return {re.sub(r"[\s.]", "", t["ref"].removeprefix("art. ")) for q in synthese["qualifications"] for t in q["textes"]}


def plain(synthese: dict) -> str:
    """Version texte, ajoutée au récit par règles."""
    parts = []
    if synthese["montages"]:
        parts.append("Montages détectés : " + " ; ".join(f"{m['nom']} ({m['indices'][0]['texte']})" for m in synthese["montages"][:4]) + ".")
    if synthese["qualifications"]:
        parts.append("Qualifications possibles, à vérifier : " + " ; ".join(
            f"{q['nom']} ({', '.join(t['ref'] for t in q['textes'][:3])})" for q in synthese["qualifications"][:4]) + ".")
    return "\n\n".join(parts)
