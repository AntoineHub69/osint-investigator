"""Modèle de données. Chaque information produite est rattachée à une SourceRecord
(réponse brute d'un connecteur) afin de garantir la traçabilité jusqu'à la source."""
import datetime as dt
import uuid
from datetime import date, datetime, timezone

from sqlalchemy import JSON, Date, DateTime, Float, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Investigation(Base):
    __tablename__ = "investigations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    title: Mapped[str] = mapped_column(String(300))
    query: Mapped[str] = mapped_column(String(300))
    root_siren: Mapped[str | None] = mapped_column(String(9), index=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|running|done|error
    depth: Mapped[int] = mapped_column(Integer, default=2)
    options: Mapped[dict] = mapped_column(JSONType, default=dict)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    log: Mapped[list] = mapped_column(JSONType, default=list)
    summary: Mapped[str | None] = mapped_column(Text)
    summary_engine: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # File d'attente (services/jobs.py) : le bail désigne l'instance qui exécute l'investigation ; expiré, une autre la reprend
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    lease_owner: Mapped[str | None] = mapped_column(String(64))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # essais depuis la dernière avancée
    # Score global et son détail (services/scoring.py), état de chaque source pendant la collecte (services/sources.py)
    risk_score: Mapped[int | None] = mapped_column(Integer)
    risk_detail: Mapped[dict | None] = mapped_column(JSONType)
    sources_state: Mapped[dict | None] = mapped_column(JSONType)

    entities: Mapped[list["Entity"]] = relationship(back_populates="investigation", cascade="all, delete-orphan")


class InvestigationCheckpoint(Base):
    """Point de reprise d'une investigation : ce qui n'existe qu'en mémoire pendant l'exécution (étapes terminées, file de
    la cascade, annonces BODACC réduites). Effacé quand l'investigation se termine normalement."""

    __tablename__ = "investigation_checkpoints"

    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(80), primary_key=True)  # « etat », « lecture » ou « bodacc:SIREN »
    value: Mapped[dict] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class SourceRecord(Base):
    """Trace d'un appel à une source : URL, date, connecteur, empreinte et extrait de la réponse."""

    __tablename__ = "source_records"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    connector: Mapped[str] = mapped_column(String(50))
    source_name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str] = mapped_column(Text)
    public_url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    status_code: Mapped[int | None] = mapped_column(Integer)
    sha256: Mapped[str | None] = mapped_column(String(64))
    payload: Mapped[dict | list | None] = mapped_column(JSONType)


class Entity(Base):
    """Nœud du graphe : entreprise (siren) ou personne physique."""

    __tablename__ = "entities"
    __table_args__ = (UniqueConstraint("investigation_id", "key", name="uq_entity_key"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # company | person
    key: Mapped[str] = mapped_column(String(200))  # "company:SIREN" | "person:NOM|PRENOMS|AAAA-MM"
    label: Mapped[str] = mapped_column(String(300))
    siren: Mapped[str | None] = mapped_column(String(9), index=True)
    depth: Mapped[int] = mapped_column(Integer, default=0)
    is_root: Mapped[bool] = mapped_column(default=False)
    expanded: Mapped[bool] = mapped_column(default=False)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    source_ids: Mapped[list] = mapped_column(JSONType, default=list)
    risk_score: Mapped[float] = mapped_column(Float, default=0)

    investigation: Mapped[Investigation] = relationship(back_populates="entities")


class Relation(Base):
    __tablename__ = "relations"
    __table_args__ = (UniqueConstraint("investigation_id", "source_id", "target_id", "kind", "role", name="uq_rel"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    target_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    # dirigeant | dirigeant_pm | adresse_partagee | ancien_dirigeant | actionnaire | ancien_actionnaire | participation
    # mandat_declare | cite_acte | commissaire_aux_comptes | beneficiaire_effectif
    kind: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(200), default="")
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    source_ids: Mapped[list] = mapped_column(JSONType, default=list)


class Event(Base):
    """Événement daté pour la chronologie (BODACC, création, radiation, dépôts…)."""

    __tablename__ = "events"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str | None] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    category: Mapped[str] = mapped_column(String(50))
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    source_id: Mapped[str | None] = mapped_column(String(32))


class Financial(Base):
    __tablename__ = "financials"
    __table_args__ = (UniqueConstraint("entity_id", "fiscal_year_end", name="uq_fin"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    fiscal_year_end: Mapped[date] = mapped_column(Date)
    metrics: Mapped[dict] = mapped_column(JSONType, default=dict)
    source_id: Mapped[str | None] = mapped_column(String(32))


class RedFlag(Base):
    __tablename__ = "red_flags"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str | None] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))  # info | low | medium | high | critical
    confidence: Mapped[float] = mapped_column(Float)  # 0..1
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(JSONType, default=list)
    source_ids: Mapped[list] = mapped_column(JSONType, default=list)


class Document(Base):
    """Bibliothèque documentaire : annonces, décisions, articles, actes…"""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    entity_id: Mapped[str | None] = mapped_column(ForeignKey("entities.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(40))  # bodacc | presse | decision | sanction | acte | autre
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(Text)
    date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    publisher: Mapped[str | None] = mapped_column(String(200))
    excerpt: Mapped[str | None] = mapped_column(Text)
    # Qualification judiciaire/presse : condamnation_definitive | procedure_en_cours | mention_mediatique | information
    qualification: Mapped[str | None] = mapped_column(String(40))
    homonym_risk: Mapped[str | None] = mapped_column(String(20))  # faible | moyen | eleve
    data: Mapped[dict] = mapped_column(JSONType, default=dict)
    source_id: Mapped[str | None] = mapped_column(String(32))


class ActCitation(Base):
    """Société ou personne citée dans un acte déjà lu. Commun à toutes les investigations : sans clé étrangère,
    l'index survit à la relance ou à la suppression de celle qui a lu le document."""

    __tablename__ = "act_citations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    doc_url: Mapped[str] = mapped_column(String(500), index=True)
    doc_kind: Mapped[str] = mapped_column(String(40))
    doc_title: Mapped[str] = mapped_column(String(500))
    doc_date: Mapped[str | None] = mapped_column(String(10))
    owner_siren: Mapped[str | None] = mapped_column(String(9), index=True)  # société qui a déposé l'acte
    owner_label: Mapped[str] = mapped_column(String(300))
    type: Mapped[str] = mapped_column(String(10))  # societe | personne
    label: Mapped[str] = mapped_column(String(300))
    name_key: Mapped[str] = mapped_column(String(200), index=True)
    siren: Mapped[str | None] = mapped_column(String(9), index=True)
    naissance: Mapped[str | None] = mapped_column(String(7))  # AAAA-MM
    role: Mapped[str] = mapped_column(String(200))
    statut: Mapped[str] = mapped_column(String(12))  # lu | a_verifier
    page: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class IndexNode(Base):
    """Index global : société, personne ou adresse vue dans un dossier. La clé est la même d'un dossier à l'autre
    (SIREN, état civil avec mois de naissance, adresse normalisée). Réécrit à chaque calcul des signaux du dossier."""

    __tablename__ = "index_nodes"
    __table_args__ = (UniqueConstraint("investigation_id", "key", name="uq_index_node"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(300), index=True)
    kind: Mapped[str] = mapped_column(String(10))  # company | person | address
    label: Mapped[str] = mapped_column(String(300))
    siren: Mapped[str | None] = mapped_column(String(9))
    is_root: Mapped[bool] = mapped_column(default=False)
    data: Mapped[dict] = mapped_column(JSONType, default=dict)


class IndexLink(Base):
    """Index global : lien entre deux clés, avec le dossier et la source qui l'établissent."""

    __tablename__ = "index_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(String(32), index=True)
    source_key: Mapped[str] = mapped_column(String(300), index=True)
    target_key: Mapped[str] = mapped_column(String(300), index=True)
    kind: Mapped[str] = mapped_column(String(40))  # comme relations.kind, plus « siege » (société -> adresse)
    role: Mapped[str] = mapped_column(String(200), default="")
    pourcentage: Mapped[float | None] = mapped_column(Float)
    url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HttpCache(Base):
    __tablename__ = "http_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    status_code: Mapped[int] = mapped_column(Integer)
    body: Mapped[str] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    size: Mapped[int | None] = mapped_column(Integer)  # taille du corps, pour la purge


class DocumentFile(Base):
    """Adresse d'un acte ou de comptes déjà téléchargés, et empreinte de son contenu."""

    __tablename__ = "document_files"

    url: Mapped[str] = mapped_column(String(500), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    size: Mapped[int] = mapped_column(Integer)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class DocumentPages(Base):
    """Pages lues d'un document (texte et OCR, JSON compressé), communes à toutes les investigations."""

    __tablename__ = "document_pages"

    sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    engine: Mapped[str] = mapped_column(String(20), primary_key=True)  # version de la lecture (services/page_store.py)
    pages_total: Mapped[int] = mapped_column(Integer)
    complete: Mapped[bool] = mapped_column()           # le PDF n'est plus nécessaire pour l'analyse des actes
    complete_accounts: Mapped[bool] = mapped_column()  # ni pour celle des comptes
    body: Mapped[bytes] = mapped_column(LargeBinary)
    size: Mapped[int] = mapped_column(Integer)
    used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class User(Base):
    """Compte utilisateur (connexion par e-mail et mot de passe). L'accès est ouvert tant qu'aucun compte n'existe."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    password_hash: Mapped[str] = mapped_column(String(300))
    is_admin: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Watch(Base):
    """Entreprise placée sous surveillance : comparée chaque jour à son état de référence."""

    __tablename__ = "watches"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    siren: Mapped[str] = mapped_column(String(9), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(300))
    investigation_id: Mapped[str | None] = mapped_column(String(32))
    emails: Mapped[str] = mapped_column(String(500), default="")  # destinataires des alertes, séparés par des virgules
    baseline: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # réussie ou non : une panne ne bloque pas la suite
    last_error: Mapped[str | None] = mapped_column(Text)


class Alert(Base):
    __tablename__ = "alerts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    watch_id: Mapped[str] = mapped_column(ForeignKey("watches.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    kind: Mapped[str] = mapped_column(String(30))  # dirigeants | procedure | radiation | etat | bodacc | acte_inpi | comptes_inpi
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    title: Mapped[str] = mapped_column(String(500))
    detail: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    read: Mapped[bool] = mapped_column(default=False)
    emailed: Mapped[bool] = mapped_column(default=False)


class Referential(Base):
    """État de chargement d'un référentiel public chargé en base (élus, représentants d'intérêts)."""
    __tablename__ = "referentials"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    loaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    rows: Mapped[int] = mapped_column(Integer, default=0)
    source_url: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="vide")  # vide | chargement | ok | erreur
    error: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSONType, default=dict)


class Elected(Base):
    """Mandat électif en cours (Répertoire national des élus, ministère de l'Intérieur). La clé de rapprochement
    est nom + premier prénom + mois de naissance, comme pour les dirigeants du RNE."""
    __tablename__ = "elected_officials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_key: Mapped[str] = mapped_column(String(160), index=True)
    nom: Mapped[str] = mapped_column(String(120))
    prenom: Mapped[str] = mapped_column(String(120))
    date_naissance: Mapped[str | None] = mapped_column(String(10))
    mandat: Mapped[str] = mapped_column(String(80))
    fonction: Mapped[str | None] = mapped_column(String(200))
    territoire: Mapped[str | None] = mapped_column(String(200))
    code_territoire: Mapped[str | None] = mapped_column(String(20))
    debut_mandat: Mapped[str | None] = mapped_column(String(10))
    profession: Mapped[str | None] = mapped_column(String(120))


class Lobbyist(Base):
    """Organisation inscrite au répertoire des représentants d'intérêts (HATVP), ou société déclarée comme cliente
    par une organisation inscrite (client_de renseigné)."""
    __tablename__ = "lobbyists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    siren: Mapped[str | None] = mapped_column(String(9), index=True)
    name_key: Mapped[str] = mapped_column(String(200), index=True)
    denomination: Mapped[str] = mapped_column(String(300))
    categorie: Mapped[str | None] = mapped_column(String(200))
    hatvp_id: Mapped[str | None] = mapped_column(String(40))
    client_de: Mapped[str | None] = mapped_column(String(300))  # société cliente déclarée par ce représentant d'intérêts


class LobbyistPerson(Base):
    """Dirigeant ou collaborateur déclaré d'un représentant d'intérêts (HATVP). Sans date de naissance publiée :
    tout rapprochement avec une personne reste une piste (homonymie possible)."""
    __tablename__ = "lobbyist_people"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    match_key: Mapped[str] = mapped_column(String(160), index=True)
    nom: Mapped[str] = mapped_column(String(120))
    prenom: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(20))  # dirigeant | collaborateur
    fonction: Mapped[str | None] = mapped_column(String(200))
    organisation: Mapped[str] = mapped_column(String(300))
    siren: Mapped[str | None] = mapped_column(String(9))
    hatvp_id: Mapped[str | None] = mapped_column(String(40))


class CompanySnapshot(Base):
    """État d'une société relevé lors d'un passage (fin d'investigation ou vérification de surveillance).
    Indépendant des investigations : l'historique survit à leur suppression ou à leur relance."""
    __tablename__ = "company_snapshots"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    siren: Mapped[str] = mapped_column(String(9), index=True)
    label: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(20))  # enquete | surveillance
    investigation_id: Mapped[str | None] = mapped_column(String(32), index=True)
    taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    state: Mapped[dict] = mapped_column(JSONType, default=dict)


class CompanyChange(Base):
    """Ligne du journal des changements : différence entre deux passages sur une même société."""
    __tablename__ = "company_changes"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    siren: Mapped[str] = mapped_column(String(9), index=True)
    label: Mapped[str] = mapped_column(String(300))
    origin: Mapped[str] = mapped_column(String(20))
    investigation_id: Mapped[str | None] = mapped_column(String(32), index=True)
    snapshot_id: Mapped[str] = mapped_column(String(32))
    previous_snapshot_id: Mapped[str | None] = mapped_column(String(32))
    previous_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    detected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    # denomination | forme_juridique | activite | etat | siege | dirigeants | capital | procedure | radiation | depot_comptes
    kind: Mapped[str] = mapped_column(String(30))
    severity: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(500))
    detail: Mapped[str | None] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    before: Mapped[dict | list | str | float | None] = mapped_column(JSONType, nullable=True)
    after: Mapped[dict | list | str | float | None] = mapped_column(JSONType, nullable=True)
