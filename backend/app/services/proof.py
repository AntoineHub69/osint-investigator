"""Preuves d'un signal : l'extrait exact qui a déclenché la règle, l'adresse de la source et la date de consultation.

Rien n'est reformulé : chaque ligne vient des justificatifs enregistrés avec le signal, et chaque source de la trace des
appels (SourceRecord), avec l'empreinte SHA-256 de la réponse reçue."""
from __future__ import annotations

import re
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Document, RedFlag, SourceRecord

LABEL = {
    "siren": "SIREN", "societe": "Société", "exercice": "Exercice clos le", "ca": "Chiffre d'affaires", "chiffre_affaires": "Chiffre d'affaires",
    "chiffre_affaires_precedent": "Chiffre d'affaires précédent", "resultat_net": "Résultat net", "resultat_precedent": "Résultat précédent",
    "capitaux_propres": "Capitaux propres", "autonomie_financiere": "Autonomie financière (%)", "taux_d_endettement": "Taux d'endettement (%)",
    "etat_administratif": "État administratif", "date": "Date", "texte": "Annonce", "creation": "Création", "fermeture": "Fermeture",
    "procedure": "Procédure collective", "consulte_le": "Consulté le", "de": "De", "vers": "Vers", "lien": "Lien", "pourcentage": "Part (%)",
    "dirigeants": "Dirigeants", "numero": "Numéro", "naf": "Activité (NAF)", "duree_mois": "Durée (mois)", "role": "Rôle", "cac": "Commissaire aux comptes",
    "acheteur": "Acheteur", "montant": "Montant", "montant_total": "Montant total", "nombre_marches": "Marchés", "dossier_lie": "Autre dossier",
    "dossier": "Autre dossier", "seuils_depasses": "Seuils dépassés", "effectif_sirene": "Effectif Sirene", "offres_recues": "Offres reçues",
}
MONEY = re.compile(r"^(ca|montant|chiffre_affaires|resultat|capital|dettes|charges|creances|autres_creances|disponibilites|subventions_exploitation|"
                   r"distribution|dons|total_bilan|reserves|attendu|ecart|valeur$)")
NOT_MONEY = re.compile(r"pct|taux")
OWN = {"url", "source", "extrait", "page", "document"}  # portés à part


def show(key: str, value) -> str:
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, (int, float)):
        if MONEY.match(key) and not NOT_MONEY.search(key):
            return f"{value:,.0f} €".replace(",", " ")
        return f"{value:g}".replace(".", ",") if abs(value) < 1e6 else f"{value:,.0f}".replace(",", " ")
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return f"{value[8:]}/{value[5:7]}/{value[:4]}"
    if isinstance(value, dict):
        return ", ".join(f"{label(k)} : {show(k, v)}" for k, v in value.items() if v not in (None, "", []))
    if isinstance(value, list):
        return " ; ".join(show(key, v) for v in value[:12]) + (f" ; et {len(value) - 12} autres" if len(value) > 12 else "")
    return str(value)


def label(key: str) -> str:
    text = LABEL.get(key) or key.replace("_", " ")
    return text[:1].upper() + text[1:]


def _stamp(at: datetime | date | None) -> str | None:
    return at.isoformat() if at else None


class Proofs:
    """Preuves des signaux d'une investigation. Les documents et sources ne sont lus qu'une fois."""

    def __init__(self, db: Session, inv_id: str):
        self.inv_id = inv_id
        self.sources = {s.id: s for s in db.execute(select(
            SourceRecord.id, SourceRecord.source_name, SourceRecord.url, SourceRecord.public_url, SourceRecord.fetched_at, SourceRecord.sha256)
            .where(SourceRecord.investigation_id == inv_id))}
        self.by_url = {u: s for s in self.sources.values() for u in (s.url, s.public_url) if u}
        docs = db.execute(select(Document.id, Document.url, Document.title, Document.entity_id, Document.source_id, Document.kind)
                          .where(Document.investigation_id == inv_id)).all()
        self.doc_url = {d.url: d for d in docs if d.url}
        self.doc_title = {(d.entity_id, d.title): d for d in docs}

    def of(self, flag: RedFlag, limit: int = 12) -> dict:
        items = [self._item(flag, ev) for ev in (flag.evidence or [])[:limit] if isinstance(ev, dict)]
        used = [self.sources[i] for i in flag.source_ids or [] if i in self.sources]
        return {"flag_id": flag.id, "titre": flag.title, "elements": items, "total": len(flag.evidence or []),
                "sources": [{"id": s.id, "nom": s.source_name, "url": s.public_url or s.url, "consulte_le": _stamp(s.fetched_at), "sha256": s.sha256}
                            for s in used[:12]]}

    def _item(self, flag: RedFlag, ev: dict) -> dict:
        page = ev.get("page")
        name = ev.get("document")
        url = next((v for v in (ev.get("url"), ev.get("source")) if isinstance(v, str) and v.startswith("http")), None)
        doc = self.doc_url.get(url) if url else self.doc_title.get((flag.entity_id, name)) if isinstance(name, str) else None
        src = self.by_url.get(url) if url else None
        if src is None and doc is not None:
            src = self.sources.get(doc.source_id)
        if src is None and len(flag.source_ids or []) == 1:
            src = self.sources.get(flag.source_ids[0])  # une seule source : c'est elle qui porte la ligne
        url = url or (doc.url if doc is not None else None) or ((src.public_url or src.url) if src is not None else None)
        pdf = None
        if doc is not None and doc.kind in ("acte", "comptes"):  # document INPI : servi par l'application, à la bonne page
            pdf = f"/api/investigations/{self.inv_id}/documents/{doc.id}/pdf" + (f"#page={page}" if page else "")
        rows = [[label(k), show(k, v)] for k, v in ev.items() if k not in OWN and k not in ("dossier", "dossier_lie", "consulte_le") and v not in (None, "", [], {})]
        return {"document": name or (doc.title if doc is not None else None), "extrait": ev.get("extrait") or ev.get("texte"), "page": page,
                "lignes": [r for r in rows if r[0] != "Annonce"], "url": url, "pdf": pdf, "dossier": ev.get("dossier_lie") or ev.get("dossier"),
                "consulte_le": ev.get("consulte_le") or (_stamp(src.fetched_at) if src is not None else None),
                "source": src.source_name if src is not None else None}
