"""Moteur d'investigation en cascade.

Parcours en largeur à partir d'une entreprise racine :
  entreprise -> dirigeants (personnes physiques et morales)
  personne   -> autres mandats (recherche par nom + prénom + mois de naissance)
  dirigeant personne morale -> société liée (holding / associée)
  siège      -> sociétés domiciliées à la même adresse
avec profondeur configurable, plafond d'entités, déduplication par clé et
traçabilité de chaque fait vers la SourceRecord qui l'a produit."""
import asyncio
import copy
import re
import gc
import logging
import time
import traceback
from collections import Counter, deque
from datetime import date, datetime, timezone

from sqlalchemy import delete, inspect, select
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError, PendingRollbackError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..config import get_settings
from ..connectors import registry
from ..connectors.base import ConnectorNotConfigured, ConnectorResult
from ..connectors.bodacc import to_date
from ..db import SessionLocal
from ..models import Document, Entity, Event, Financial, Investigation, RedFlag, Relation, SourceRecord
from .http import HttpError
from .normalize import (
    TRANCHES_EFFECTIFS, address_signature, clean, is_masked, to_float, company_key, parse_bodacc_person, person_key, person_label, split_prenoms,
    latest_finances, mandate_profile,
)
from . import press_search
from .press_search import PressTarget
from .qualify import homonym_risk, normalize

log = logging.getLogger(__name__)

LINKED_BODACC_FAMILIES = ("collective", "radiation", "conciliation", "retablissement_professionnel")
STEP_TIMEOUT = 90          # délai maximal d'un appel de connecteur (nouvelles tentatives comprises)
MEMORY_SOFT_LIMIT_MB = int(__import__("os").environ.get("MEMORY_SOFT_LIMIT_MB", "380"))  # instance de 512 Mo
LINKED_STEP_TIMEOUT = 30   # délai par source pour les sociétés et personnes liées
# La concurrence est réglée par CONCURRENCY (2 par défaut, adapté à 512 Mo de RAM).

DEFAULT_OPTIONS = {
    "expand_persons": True,
    "expand_pm": True,
    "shared_address": True,
    "press": True,
    "judicial": True,
    "bodacc_linked": True,  # BODACC aussi pour les sociétés liées (procédures collectives)
}


def connection_lost(exc: Exception) -> bool:
    """Connexion coupée par le serveur (délai d'inactivité, redémarrage de la base) : l'écriture peut être rejouée."""
    return (isinstance(exc, (PendingRollbackError, OperationalError, InterfaceError))
            or (isinstance(exc, DBAPIError) and exc.connection_invalidated))


class Investigator:
    def __init__(self, db: Session, inv: Investigation):
        self.db = db
        self.inv = inv
        self.settings = get_settings()
        self.options = {**DEFAULT_OPTIONS, **(inv.options or {})}
        self.max_depth = min(inv.depth, self.settings.max_depth)
        self.entities: dict[str, Entity] = {}
        self.queue: deque[tuple[str, int]] = deque()
        self.seen_persons: set[str] = set()
        self.failed: set[str] = set()  # libellés des étapes en échec (source indisponible, délai dépassé)
        self.batch = max(2, self.settings.concurrency * 2)
        self.cascade_budget = max(1, self.settings.cascade_budget_min) * 60  # au-delà : conclusion avec les données collectées
        # Statistiques par source et disjoncteur : une source qui échoue 3 fois de suite est
        # écartée pour le reste de la cascade au lieu de consommer le budget de temps en délais.
        self.source_stats: dict[str, dict] = {}
        self.source_failures: dict[str, int] = {}
        self.source_disabled: set[str] = set()
        # Lecture des actes (OCR) : résultats par société et budget de temps commun
        self.lectures: dict[str, dict] = {}
        self.ocr_deadline: float | None = None
        self.ocr_budget_hit = False
        # Historique : annonces BODACC réduites aux champs comparés, par SIREN, avec l'étendue de la lecture
        self.history_bodacc: dict[str, tuple[list[dict], str]] = {}

    # ------------------------------------------------------------------ transactions
    # Règle : aucune transaction ne reste ouverte pendant une attente longue (réseau, OCR, IA). L'hébergeur de la base
    # coupe les connexions inactives en cours de transaction (5 min chez Neon), et la session devient alors inutilisable.
    def rollback(self):
        """Annule la transaction et oublie les entités qui n'ont jamais été enregistrées."""
        self.db.rollback()
        self.entities = {k: e for k, e in self.entities.items() if inspect(e).persistent}

    def checkpoint(self):
        """Valide les écritures en cours et rend la connexion : à appeler avant toute attente longue.
        Si la session est déjà invalidée, elle est remise en état et la perte éventuelle est inscrite au journal."""
        if not self.db.is_active:  # échec précédent, déjà signalé par l'étape concernée
            self.rollback()
            return
        try:
            self.db.commit()
        except SQLAlchemyError as exc:
            self.rollback()
            if not connection_lost(exc):
                raise
            log.warning("Connexion à la base perdue : %s", exc)
            self._commit_retry(lambda: self._append_log({
                "t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": "warning",
                "msg": "Connexion à la base interrompue puis rétablie : les dernières écritures de l'étape en cours ont pu être perdues"}))

    def write(self, fn):
        """Écriture courte et rejouable : fn modifie la base, le commit suit aussitôt. Si la connexion a été coupée,
        fn est rejouée une fois sur une connexion neuve ; elle ne doit donc modifier que des objets de la base."""
        self.checkpoint()  # les changements antérieurs ne doivent pas être emportés par une annulation
        return self._commit_retry(fn)

    def _commit_retry(self, fn):
        for attempt in (1, 2):
            try:
                out = fn()
                self.db.commit()
                return out
            except SQLAlchemyError as exc:
                self.rollback()
                if attempt == 2 or not connection_lost(exc):
                    raise
                log.warning("Écriture rejouée après une coupure de la base : %s", exc)

    def _append_log(self, entry: dict):
        self.inv.log = [*(self.inv.log or []), entry]

    # ------------------------------------------------------------------ utilitaires
    def logline(self, message: str, level: str = "info"):
        entry = {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": level, "msg": message}
        mem = rss_mb()
        if mem:
            entry["mem"] = mem
        self.write(lambda: self._append_log(entry))
        log.info("[%s] %s", self.inv.id[:8], message)

    async def complementary_checks(self, root: Entity):
        """Vérifications ciblées : sanctions personnelles des dirigeants (BODACC). Les marchés publics sont lus plus tard
        (public_contracts), une fois les élus identifiés."""
        # Dirigeants personnes physiques de la racine en priorité, puis des sociétés liées (12 au plus)
        rels = list(self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id,
                                                           Relation.kind.in_(("dirigeant", "ancien_dirigeant")))))
        by_id = {e.id: e for e in self.entities.values()}
        persons = sorted({r.source_id for r in rels if by_id.get(r.source_id) and by_id[r.source_id].kind == "person"} |
                         ({root.id} if root.kind == "person" else set()),
                         key=lambda pid: (pid != root.id, not any(r.source_id == pid and r.target_id == root.id for r in rels),
                                          by_id[pid].label))[:12]
        found = []
        for pid in persons:
            p = by_id[pid]
            d = p.data or {}
            if not d.get("nom"):
                continue
            is_root = pid == root.id
            res = await self.safe(f"Sanctions BODACC {p.label}", registry.bodacc.personal_sanctions(d.get("nom"), d.get("prenoms")),
                                  timeout=STEP_TIMEOUT if is_root else LINKED_STEP_TIMEOUT, breaker=not is_root)
            if res and res.data:
                sid = self.record(res)
                companies = [by_id[r.target_id].label for r in rels if r.source_id == pid and r.target_id in by_id]
                hits = []
                for h in res.data:
                    txt = normalize(h.get("complement"))
                    match = [c for c in companies if normalize(c) and normalize(c) in txt]
                    hits.append({**h, "societe_citee_liee": match})
                p.data = {**d, "sanctions_bodacc": {"resultats": hits, "source_id": sid}}
                found.append(p.label)
        if found:
            self.logline(f"Sanctions personnelles publiées au BODACC à vérifier (homonymie possible) : {', '.join(found)}", "warning")
        self.db.flush()

    async def h2a_check(self, root: Entity):
        """Décisions de sanction de la H2A (ex-H3C) : personne enquêtée, dirigeants et commissaires aux comptes."""
        try:
            from .h2a import screen as h2a_screen
            res = await h2a_screen(self, root)
            n = len(res["correspondances"])
            if res["statut"] != "ok":
                self.logline("H2A : site inaccessible, liens de recherche préremplis fournis dans l'onglet Auditeurs (H2A)", "warning")
            else:
                self.logline(f"H2A : {len(res['cibles'])} nom(s) recherché(s) dont {res['cac_identifies']} commissaire(s) aux comptes, "
                             f"{n} décision(s) citant un de ces noms (la H2A ne sanctionne que les commissaires aux comptes)",
                             "warning" if n else "info")
        except Exception as exc:  # ne doit jamais faire échouer l'investigation
            self.rollback()
            self.logline(f"Recherche H2A impossible ({type(exc).__name__}: {exc})", "error")

    def log_source_stats(self, started: float):
        parts = [f"{src} {v['n']} appel(s), {v['s'] / max(v['n'], 1):.1f} s en moyenne"
                 + (f", {v['err']} échec(s)" if v["err"] else "")
                 for src, v in sorted(self.source_stats.items(), key=lambda kv: -kv[1]["s"])[:5]]
        if parts:
            self.logline(f"Cascade : {int(time.monotonic() - started)} s. Sources : " + " · ".join(parts))

    def memory_tight(self) -> bool:
        mem = rss_mb()
        if mem and mem > MEMORY_SOFT_LIMIT_MB:
            gc.collect()
            mem = rss_mb()
        return bool(mem and mem > MEMORY_SOFT_LIMIT_MB)

    def set_progress(self, value: int):
        gc.collect()

        def save():
            self.inv.progress = max(self.inv.progress or 0, min(value, 100))
            self.inv.updated_at = datetime.now(timezone.utc)

        self.write(save)

    def record(self, result: ConnectorResult) -> str:
        sr = SourceRecord(
            investigation_id=self.inv.id,
            connector=result.connector,
            source_name=result.source_name,
            url=result.url,
            public_url=result.public_url,
            fetched_at=result.fetched_at,
            status_code=result.status_code,
            sha256=result.sha256,
            payload=result.payload,
        )
        self.db.add(sr)
        self.db.flush()
        self.db.expunge(sr)  # la trace est en base : inutile de la garder en mémoire
        return sr.id

    def upsert_entity(self, kind: str, key: str, label: str, depth: int, source_id: str | None, **fields) -> tuple[Entity, bool]:
        ent = self.entities.get(key)
        created = False
        if ent is None:
            if len(self.entities) >= self.settings.max_entities:
                return None, False
            ent = Entity(investigation_id=self.inv.id, kind=kind, key=key, label=label, depth=depth, data={}, source_ids=[])
            self.db.add(ent)
            self.entities[key] = ent
            created = True
        else:
            ent.depth = min(ent.depth, depth)
        if source_id and source_id not in (ent.source_ids or []):
            ent.source_ids = [*(ent.source_ids or []), source_id]
        for k, v in fields.items():
            setattr(ent, k, v)
        self.db.flush()
        return ent, created

    def add_relation(self, source: Entity, target: Entity, kind: str, role: str = "", source_id: str | None = None, **data):
        if source is None or target is None or source.id == target.id:
            return None
        existing = self.db.scalar(
            select(Relation).where(
                Relation.investigation_id == self.inv.id, Relation.source_id == source.id,
                Relation.target_id == target.id, Relation.kind == kind, Relation.role == (role or ""),
            )
        )
        if existing:
            if source_id and source_id not in existing.source_ids:
                existing.source_ids = [*existing.source_ids, source_id]
            return existing
        rel = Relation(
            investigation_id=self.inv.id, source_id=source.id, target_id=target.id, kind=kind,
            role=role or "", data=data, source_ids=[source_id] if source_id else [],
        )
        self.db.add(rel)
        self.db.flush()
        return rel

    @staticmethod
    def source_of(label: str) -> str:
        if label.startswith("Mandats de "):
            return "Mandats (Annuaire)"
        head, _, last = label.rpartition(" ")
        return head if head and last.isdigit() else label

    async def safe(self, label: str, coro, timeout: float = STEP_TIMEOUT, breaker: bool = False):
        src = self.source_of(label)
        if breaker and src in self.source_disabled:
            coro.close()
            return None
        st = self.source_stats.setdefault(src, {"n": 0, "err": 0, "s": 0.0})
        t0 = time.monotonic()
        ok = False
        try:
            self.checkpoint()  # aucune transaction ouverte pendant l'appel
            res = await asyncio.wait_for(coro, timeout)
            ok = True
            return res
        except asyncio.TimeoutError:
            self.failed.add(label)
            self.logline(f"{label} : délai de {int(timeout)} s dépassé, étape ignorée", "warning")
        except ConnectorNotConfigured as exc:
            self.logline(f"{label} : connecteur non configuré ({exc})", "warning")
        except HttpError as exc:
            self.failed.add(label)
            self.logline(f"{label} : erreur source ({exc})", "error")
        except Exception as exc:  # une source défaillante ne doit pas interrompre l'enquête
            coro.close()  # sans effet si elle a été exécutée
            if isinstance(exc, SQLAlchemyError):
                self.rollback()  # remet la session en état de poursuivre
            self.failed.add(label)
            log.exception(label)
            self.logline(f"{label} : erreur inattendue ({type(exc).__name__}: {exc})", "error")
        finally:
            st["n"] += 1
            st["s"] += time.monotonic() - t0
            if ok:
                self.source_failures[src] = 0
            else:
                st["err"] += 1
                self.source_failures[src] = self.source_failures.get(src, 0) + 1
                if breaker and self.source_failures[src] >= 3 and src not in self.source_disabled:
                    self.source_disabled.add(src)
                    self.logline(f"Source « {src} » indisponible (3 échecs consécutifs) : ignorée pour la suite de la "
                                 "cascade afin de ne pas épuiser le budget de temps", "warning")
        return None

    # ------------------------------------------------------------------ résolution
    async def resolve_root(self) -> str | None:
        q = self.inv.query.strip().replace(" ", "")
        if q.isdigit() and len(q) in (9, 14):
            return q[:9]
        res = await self.safe("Recherche par dénomination", registry.annuaire.search(self.inv.query, per_page=5))
        if not res or not res.data:
            return None
        self.record(res)
        top = res.data[0]
        self.logline(f"Dénomination « {self.inv.query} » résolue vers {top.get('nom_complet')} (SIREN {top.get('siren')})")
        return top.get("siren")

    # ------------------------------------------------------------------ étapes
    async def fetch_company(self, siren: str, depth: int) -> dict:
        """Collecte concurrente (Annuaire, ratios, BODACC) ; l'écriture en base reste séquentielle."""
        full = depth == 0
        # Sociétés liées : délai court et disjoncteur ; la racine (et, pour une personne, ses propres sociétés) garde le délai long
        primary = full or (self.options.get("mode") == "person" and depth == 1)
        kw = {} if primary else {"timeout": LINKED_STEP_TIMEOUT, "breaker": True}
        tasks = {
            "annuaire": self.safe(f"Annuaire {siren}", registry.annuaire.get_company(siren), **kw),
            "ratios": self.safe(f"Ratios financiers {siren}", registry.ratios.financials(siren), **kw),
        }
        if full or self.options["bodacc_linked"]:
            tasks["bodacc"] = self.safe(
                f"BODACC {siren}",
                registry.bodacc.announcements(siren, max_records=500) if full
                else registry.bodacc.announcements(siren, max_records=100, familles=LINKED_BODACC_FAMILIES), **kw,
            )
        results = await asyncio.gather(*tasks.values())
        return dict(zip(tasks.keys(), results))

    async def process_company(self, siren: str, depth: int, prefetched: dict | None = None):
        pre = prefetched if prefetched is not None else await self.fetch_company(siren, depth)
        res = pre.get("annuaire")
        if not res:
            failed = f"Annuaire {siren}" in self.failed
            ent, _ = self.upsert_entity("company", company_key(siren), f"SIREN {siren}", depth, None, siren=siren)
            if ent:
                ent.data = {**(ent.data or {}), ("collecte_incomplete" if failed else "introuvable"): True}
                ent.expanded = True
            return
        sid = self.record(res)
        d = res.data
        ent, _ = self.upsert_entity(
            "company", company_key(siren), d.get("nom_complet") or siren, depth, sid, siren=siren,
            is_root=(depth == 0 and siren == self.inv.root_siren),
        )
        if ent is None:
            return
        siege = d.get("siege") or {}
        non_diffusible = d.get("statut_diffusion") == "P" or any(
            is_masked(v) for v in (d.get("nom_complet"), siege.get("adresse"), siege.get("latitude"))
        )
        ent.data = {
            **(ent.data or {}),
            "identite": {
                "siren": siren,
                "nom_complet": d.get("nom_complet"),
                "nom_raison_sociale": d.get("nom_raison_sociale"),
                "sigle": d.get("sigle"),
                "nature_juridique": d.get("nature_juridique"),
                "activite_principale": d.get("activite_principale"),
                "section_activite_principale": d.get("section_activite_principale"),
                "categorie_entreprise": d.get("categorie_entreprise"),
                "date_creation": d.get("date_creation"),
                "date_fermeture": d.get("date_fermeture"),
                "etat_administratif": d.get("etat_administratif"),
                "tranche_effectif_salarie": d.get("tranche_effectif_salarie"),
                "tranche_effectif_libelle": (TRANCHES_EFFECTIFS.get(d.get("tranche_effectif_salarie") or "") or (None, None, None))[2],
                "annee_tranche_effectif_salarie": d.get("annee_tranche_effectif_salarie"),
                "caractere_employeur": d.get("caractere_employeur"),
                "nombre_etablissements": d.get("nombre_etablissements"),
                "nombre_etablissements_ouverts": d.get("nombre_etablissements_ouverts"),
                "date_mise_a_jour_rne": d.get("date_mise_a_jour_rne"),
                "tva": d.get("tva"),
                "statut_diffusion": d.get("statut_diffusion"),
                "non_diffusible": non_diffusible,
            },
            "siege": {
                "siret": siege.get("siret"),
                "adresse": clean(siege.get("adresse")),
                "code_postal": clean(siege.get("code_postal")),
                "commune": clean(siege.get("libelle_commune")),
                "latitude": clean(siege.get("latitude")),
                "longitude": clean(siege.get("longitude")),
                "date_creation": siege.get("date_creation"),
                "activite_principale": siege.get("activite_principale"),
                "liste_enseignes": siege.get("liste_enseignes"),
            },
            "finances_resume": d.get("finances"),
            "complements": d.get("complements"),
            "dirigeants_source": d.get("dirigeants") or [],
        }
        ent.label = (d.get("nom_complet") if not is_masked(d.get("nom_complet")) else f"Entreprise non diffusible ({siren})") or ent.label
        if non_diffusible and depth == 0:
            self.logline("Entreprise à diffusion partielle (non diffusible) : adresse et identité des personnes physiques "
                         "masquées par l'INSEE/RNE ; recherches d'adresse et de presse sur les personnes désactivées", "warning")

        if d.get("date_creation"):
            self.add_event(ent, to_date(d["date_creation"]), "creation", f"Création de {ent.label}", sid=sid)
        if d.get("date_fermeture"):
            self.add_event(ent, to_date(d["date_fermeture"]), "fermeture", f"Fermeture de {ent.label}", sid=sid)

        # Dirigeants
        for dg in d.get("dirigeants") or []:
            if dg.get("type_dirigeant") == "personne morale" and dg.get("siren"):
                other, created = self.upsert_entity(
                    "company", company_key(dg["siren"]), dg.get("denomination") or dg["siren"], depth + 1, sid, siren=dg["siren"],
                )
                is_auditor = "commissaire" in normalize(dg.get("qualite"))
                if other:
                    self.add_relation(other, ent, "commissaire_aux_comptes" if is_auditor else "dirigeant_pm",
                                      dg.get("qualite") or "", sid)
                    if created and not is_auditor and self.options["expand_pm"] and depth + 1 <= self.max_depth:
                        self.queue.append((dg["siren"], depth + 1))
            elif dg.get("type_dirigeant") == "personne physique" and dg.get("nom") and not is_masked(dg.get("nom")):
                birth = dg.get("date_de_naissance") or dg.get("annee_de_naissance")
                pkey = person_key(dg.get("nom"), dg.get("prenoms"), birth)
                person, _ = self.upsert_entity("person", pkey, person_label(dg.get("nom"), dg.get("prenoms")), depth, sid)
                if person:
                    person.data = {
                        **(person.data or {}),
                        "nom": dg.get("nom"), "prenoms": dg.get("prenoms"),
                        "date_de_naissance": dg.get("date_de_naissance"),
                        "annee_de_naissance": dg.get("annee_de_naissance"),
                        "nationalite": dg.get("nationalite"),
                    }
                    self.add_relation(person, ent, "dirigeant", dg.get("qualite") or "", sid)

        # Données financières publiques et annonces BODACC
        self.apply_financials(ent, pre.get("ratios"))
        if pre.get("bodacc"):
            self.apply_bodacc(ent, pre["bodacc"], full=(depth == 0))

        ent.expanded = True
        self.inv.updated_at = datetime.now(timezone.utc)  # battement de cœur
        self.db.commit()

    def add_event(self, ent: Entity | None, when: date | None, category: str, title: str, description: str | None = None,
                  url: str | None = None, sid: str | None = None, **data):
        self.db.add(Event(
            investigation_id=self.inv.id, entity_id=ent.id if ent else None, date=when, category=category,
            title=title[:500], description=description, url=url, data=data, source_id=sid,
        ))

    def apply_financials(self, ent: Entity, res: ConnectorResult | None):
        if not res:
            return
        sid = self.record(res)
        for row in res.data:
            fy = to_date(row["date_cloture_exercice"])
            if not fy:
                continue
            existing = self.db.scalar(select(Financial).where(Financial.entity_id == ent.id, Financial.fiscal_year_end == fy))
            metrics = {**(row["metrics"] or {}), "_type_bilan": row.get("type_bilan")}
            if row.get("consolidated"):
                metrics["_consolide"] = row["consolidated"]
            if existing:
                existing.metrics, existing.source_id = metrics, sid
            else:
                self.db.add(Financial(investigation_id=self.inv.id, entity_id=ent.id, fiscal_year_end=fy, metrics=metrics, source_id=sid))
        self.db.flush()

    def apply_bodacc(self, ent: Entity, res: ConnectorResult, full: bool):
        if not res:
            return
        sid = self.record(res)
        if ent.siren:
            self.history_bodacc[ent.siren] = ([
                {"id": a.get("id"), "date": a.get("date"), "famille": a.get("famille"), "famille_lib": a.get("famille_lib"),
                 "jugement": {"nature": (a.get("jugement") or {}).get("nature")}, "url": a.get("url"), "capital": a.get("capital"),
                 "date_cloture_comptes": a.get("date_cloture_comptes")} for a in res.data], "complet" if full else "procedures")
        gouvernance = []
        for a in res.data:
            when = to_date(a.get("date"))
            if full or a["famille"] in ("collective", "radiation", "conciliation", "retablissement_professionnel"):
                self.add_event(
                    ent, when, f"bodacc_{a['famille']}", f"{a['famille_lib']} – {ent.label}", a.get("descriptif"),
                    a.get("url"), sid, bodacc_id=a.get("id"), tribunal=a.get("tribunal"),
                    administration=a.get("administration"), date_cloture=a.get("date_cloture_comptes"),
                    jugement=a.get("jugement"), registre=a.get("registre"), precedent_exploitant=a.get("precedent_exploitant"),
                )
                self.db.add(Document(
                    investigation_id=self.inv.id, entity_id=ent.id, kind="bodacc",
                    title=f"BODACC – {a['famille_lib']} – {a.get('denomination') or ent.label}"[:500],
                    url=a.get("url"), date=when, publisher="DILA – BODACC", excerpt=a.get("descriptif"),
                    qualification="procedure_collective" if a["famille"] == "collective" else "information",
                    homonym_risk="faible", data={"famille": a["famille"], "id": a.get("id")}, source_id=sid,
                ))
            if a.get("roles"):
                gouvernance.append({"date": a.get("date"), "roles": a["roles"], "annonce": a.get("id"), "url": a.get("url")})
        ent.data = {
            **(ent.data or {}),
            "bodacc": {
                "count": len(res.data),
                "familles": _count(a["famille"] for a in res.data),
                "depots_comptes": sorted({a["date_cloture_comptes"] for a in res.data if a.get("date_cloture_comptes")}),
                "procedures": [
                    {"date": a.get("date"), "nature": (a.get("jugement") or {}).get("nature"), "url": a.get("url")}
                    for a in res.data if a["famille"] == "collective"
                ],
                "capital": next((a["capital"] for a in sorted(res.data, key=lambda a: a.get("date") or "", reverse=True) if a.get("capital")), None),
                "radiations": [a.get("date") for a in res.data if a["famille"] == "radiation"],
                "transferts_siege": [
                    a.get("date") for a in res.data if "transfert" in normalize(a.get("descriptif")) and "siege" in normalize(a.get("descriptif"))
                ],
            },
            "gouvernance": sorted(gouvernance, key=lambda g: g["date"] or ""),
        }
        if full and ((ent.data or {}).get("identite") or {}).get("non_diffusible"):
            self.bodacc_identity_fallback(ent, res.data, sid)
        if full:
            self.process_former_officers(ent, gouvernance, sid)

    def bodacc_identity_fallback(self, ent: Entity, annonces: list[dict], sid: str):
        """Complète une fiche masquée au répertoire Sirene avec les mentions légales publiées au BODACC."""
        latest = next((a for a in annonces if a.get("denomination") and not is_masked(a.get("denomination"))), None)
        if not latest:
            self.logline("Aucune annonce BODACC exploitable pour compléter l'identité non diffusible", "warning")
            return
        legal = {
            "denomination": latest.get("denomination"),
            "forme_juridique": latest.get("forme_juridique"),
            "adresse": latest.get("adresse"),
            "activite": latest.get("activite"),
            "date_annonce": latest.get("date"),
            "url": latest.get("url"),
            "source": "BODACC",
        }
        ent.data = {**ent.data, "identite_legale": legal}
        if ent.label.startswith("Entreprise non diffusible"):
            ent.label = latest["denomination"]
            if ent.is_root or ent.siren == self.inv.root_siren:
                self.inv.title = f"{ent.label} ({ent.siren})"
        self.logline(f"Identité légale reconstituée depuis le BODACC (annonce du {latest.get('date')}) : {latest['denomination']}")

    def process_former_officers(self, ent: Entity, gouvernance: list[dict], sid: str):
        """Dirigeants cités dans les annonces BODACC mais absents de la composition actuelle."""
        current = {
            (normalize(dg.get("nom")), normalize(split_prenoms(dg.get("prenoms"))))
            for dg in (ent.data or {}).get("dirigeants_source", []) if dg.get("nom")
        }
        seen: dict[tuple, dict] = {}
        for g in gouvernance:
            for r in g["roles"]:
                role_n = normalize(r["role"])
                if any(w in role_n for w in ("commissaire", "judiciaire", "mandataire", "liquidateur", "representant", "greffe")):
                    continue
                parsed = parse_bodacc_person(r["nom"])
                if not parsed:
                    continue
                nom, prenoms = parsed
                k = (normalize(nom), normalize(split_prenoms(prenoms)))
                info = seen.setdefault(k, {"nom": nom, "prenoms": prenoms, "roles": set(), "first": g["date"], "last": g["date"]})
                info["roles"].add(r["role"])
                info["last"] = max(info["last"] or "", g["date"] or "")
                info["first"] = min(info["first"] or "9999", g["date"] or "9999")
        # Entreprise non diffusible au répertoire Sirene : la composition la plus récente publiée au
        # BODACC (publication légale) tient lieu de composition actuelle, en l'indiquant clairement.
        nd = ((ent.data or {}).get("identite") or {}).get("non_diffusible") and not current
        last_date = max((g["date"] or "" for g in gouvernance if g["roles"]), default=None)
        for k, info in seen.items():
            if k in current:
                continue
            pkey = person_key(info["nom"], info["prenoms"], None)
            person, _ = self.upsert_entity("person", pkey, person_label(info["nom"], info["prenoms"]), ent.depth, sid)
            if not person:
                continue
            latest = nd and info["last"] == last_date
            person.data = {**(person.data or {}), "nom": info["nom"], "prenoms": info["prenoms"], "date_de_naissance": None,
                           "origine": f"BODACC (composition publiée le {last_date})" if latest else "BODACC (ancien dirigeant)"}
            self.add_relation(person, ent, "dirigeant" if latest else "ancien_dirigeant",
                              ", ".join(sorted(info["roles"])) + (" – selon BODACC" if latest else ""), sid,
                              premiere_mention=info["first"], derniere_mention=info["last"])

    async def fetch_person(self, person: Entity):
        data = person.data or {}
        birth = data.get("date_de_naissance")
        if not birth or len(birth) < 7:
            return None
        return await self.safe(
            f"Mandats de {person.label}", registry.annuaire.search_person(data.get("nom"), data.get("prenoms"), birth),
            timeout=LINKED_STEP_TIMEOUT, breaker=True,
        )

    def apply_person(self, person: Entity, depth: int, res: ConnectorResult | None):
        data = person.data or {}
        birth = data.get("date_de_naissance")
        if not birth or len(birth) < 7:
            person.expanded = True
            self.logline(f"{person.label} : mois de naissance inconnu, recherche des autres mandats non réalisée (risque d'homonymie)", "warning")
            return
        if not res:
            return
        sid = self.record(res)
        found = 0
        for company in res.data:
            siren = company.get("siren")
            role = None
            for dg in company.get("dirigeants") or []:
                if dg.get("type_dirigeant") != "personne physique":
                    continue
                if person_key(dg.get("nom"), dg.get("prenoms"), dg.get("date_de_naissance")) == person.key:
                    role = dg.get("qualite") or "Dirigeant"
                    break
            if not role or not siren:
                continue  # homonyme probable : mêmes nom/prénom mais naissance ou prénom différents
            other, created = self.upsert_entity("company", company_key(siren), company.get("nom_complet") or siren, depth + 1, sid, siren=siren)
            if not other:
                break
            if not (other.data or {}).get("identite"):  # profil minimal, même si la société n'est pas développée
                other.data = {**(other.data or {}), "profil_mandat": mandate_profile(company)}
            self.add_relation(person, other, "dirigeant", role, sid)
            found += 1
            if created and depth + 1 <= self.max_depth:
                self.queue.append((siren, depth + 1))
        person.expanded = True
        person.data = {**data, "nb_mandats_trouves": found}
        self.logline(f"{person.label} : {found} mandat(s) identifié(s)")

    async def shared_address(self, root: Entity, max_pages: int = 4):
        """Sociétés dont le siège est à la même adresse que la cible.

        Les sociétés d'une même adresse sont géocodées au même point : la recherche se fait dans un rayon de 10 m,
        puis l'adresse normalisée doit être identique. Deux lectures de l'adresse :
        - domiciliataire présent (NAF 82.11Z) ou plusieurs centaines de sociétés au même point : domiciliation
          commerciale, banale en soi ;
        - sinon, ou en plus : sociétés voisines qui partagent un dirigeant avec la cible, ou un dirigeant du même nom
          de famille (montage familial ou groupe d'intérêts communs possible)."""
        siege = (root.data or {}).get("siege") or {}
        lat, lon, adresse = to_float(siege.get("latitude")), to_float(siege.get("longitude")), clean(siege.get("adresse"))
        if lat is None or lon is None or not adresse:
            self.logline("Adresses partagées : coordonnées du siège indisponibles ou non diffusibles, recherche ignorée")
            return
        res = await self.safe("Adresses partagées", registry.annuaire.near_point(lat, lon, 0.01))
        if not res:
            return
        sid = self.record(res)
        companies = list(res.data)
        n_point = (res.payload or {}).get("total_results") or len(companies)
        pages = min((res.payload or {}).get("total_pages") or 1, max_pages)
        for page in range(2, pages + 1):
            more = await self.safe(f"Adresses partagées (page {page})", registry.annuaire.near_point(lat, lon, 0.01, page=page),
                                   timeout=LINKED_STEP_TIMEOUT)
            if not more:
                break
            companies.extend(more.data)
        sig = address_signature(adresse)
        matches = []
        for company in companies:
            s_ = company.get("siege") or {}
            if company.get("siren") == root.siren or is_masked(s_.get("adresse")) or address_signature(s_.get("adresse")) != sig:
                continue
            matches.append(company)
        domiciliataires = [c for c in companies if (c.get("activite_principale") or "").startswith("82.11")
                           and address_signature((c.get("siege") or {}).get("adresse")) == sig]
        links = address_director_links((root.data or {}).get("dirigeants_source") or [], matches)
        complete = len(companies) >= n_point
        total = len(matches) if complete else max(len(matches), round(n_point * len(matches) / max(len(companies), 1)))
        by_siren = {l["siren"]: l for l in links}
        ordered = sorted(matches, key=lambda c: c.get("siren") not in by_siren)
        for company in ordered[:40]:
            other, _ = self.upsert_entity("company", company_key(company["siren"]), company.get("nom_complet") or company["siren"],
                                          root.depth + 1, sid, siren=company["siren"])
            if other:
                if not (other.data or {}).get("identite"):
                    other.data = {**(other.data or {}), "profil_mandat": mandate_profile(company)}
                link = by_siren.get(company["siren"])
                self.add_relation(root, other, "adresse_partagee", adresse, sid,
                                  **({"motif": link["motif"], "personnes": link["personnes"]} if link else {}))
        root.data = {**root.data, "adresse_partagee": {
            "adresse": adresse, "nombre_societes": total, "estimation": not complete, "lues": len(companies),
            "societes_au_point": n_point,
            "domiciliataire": [{"siren": c["siren"], "nom": c.get("nom_complet")} for c in domiciliataires[:3]],
            "centre_de_domiciliation": bool(domiciliataires) or n_point >= 300,
            "liens_dirigeants": links[:30],
        }}
        self.logline(f"Adresse du siège partagée avec {'environ ' if not complete else ''}{total} autre(s) société(s)"
                     + (" ; domiciliataire identifié" if domiciliataires else " ; plusieurs centaines de sociétés au même point"
                        if n_point >= 300 else "")
                     + (f" ; {len(links)} partagent un dirigeant ou un nom de famille avec la cible" if links else ""))

    def public_roles(self, root: Entity):
        """Élus et représentants d'intérêts parmi les personnes et sociétés de l'investigation (référentiels en base)."""
        from . import public_roles

        try:
            public_roles.log_summary(self, public_roles.screen(self, root))
        except Exception as exc:  # ne doit jamais faire échouer l'investigation
            self.rollback()
            self.logline(f"Croisement élus / représentants d'intérêts impossible ({type(exc).__name__}: {exc})", "error")

    async def public_contracts(self, root: Entity):
        """Marchés publics de la cible et des sociétés de ses dirigeants, acheteurs identifiés (rapprochement avec les élus)."""
        from . import public_contracts

        try:
            public_contracts.log_summary(self, await public_contracts.collect(self, root))
            self.db.commit()
        except Exception as exc:  # ne doit jamais faire échouer l'investigation
            self.rollback()
            log.exception("commande publique")
            self.logline(f"Marchés publics (DECP) impossibles à lire ({type(exc).__name__}: {exc})", "error")

    async def press_and_judicial(self, root: Entity):
        if root.kind == "person":
            # Personne : presse seulement (les décisions de justice sont pseudonymisées pour les personnes physiques)
            if self.options["press"] and self.settings.enable_press:
                companies = self.linked_company_names(root)
                await self.press_web([PressTarget(root, "person", self.press_person_name(root), companies, is_root=True,
                                                  surname=(root.data or {}).get("nom"))])
            self.db.commit()
            return
        ident = (root.data or {}).get("identite") or {}
        name = clean(ident.get("nom_raison_sociale")) or clean(ident.get("nom_complet")) or root.label
        if is_masked(name) or name.startswith("Entreprise non diffusible"):
            self.logline("Presse et justice : dénomination non diffusible, recherches ignorées", "warning")
            return
        ctx = [root.siren, (root.data.get("siege") or {}).get("commune"), name]
        if self.options["press"] and self.settings.enable_press:
            persons = [e for e in self.entities.values() if e.kind == "person" and e.depth == 0][:3]
            # Contexte de la société : ses dirigeants (requête « société + dirigeant ») ; contexte d'un dirigeant : la société.
            targets = [PressTarget(root, "company", name, [self.press_person_name(p) for p in persons], siren=root.siren, is_root=True)]
            targets += [PressTarget(p, "person", self.press_person_name(p), [name], surname=(p.data or {}).get("nom")) for p in persons]
            await self.press_web(targets)
        if self.options["judicial"] and registry.judilibre.is_configured():
            from .sanctions import set_source
            res = await self.safe(f"Judilibre « {name} »", registry.judilibre.search(name))
            set_source(root, "judilibre", statut="ok" if res else "inaccessible", recherche=name,
                       correspondances=len(res.data) if res else 0, total=(res.payload or {}).get("total") if res else None,
                       **({} if res else {"erreur": "Judilibre n'a pas répondu ou a refusé les identifiants PISTE (voir le journal)."}))
            if res:
                sid = self.record(res)
                for dec in res.data:
                    self.db.add(Document(
                        investigation_id=self.inv.id, entity_id=root.id, kind="decision", title=dec["title"][:500],
                        url=dec["url"], date=to_date(dec["date"]), publisher="Cour de cassation – Judilibre",
                        excerpt=dec["excerpt"], qualification=dec["qualification"],
                        homonym_risk=homonym_risk(name, dec["excerpt"] or "", ctx),
                        data={"solution": dec["solution"], "keywords": dec["keywords"]}, source_id=sid,
                    ))
        elif self.options["judicial"]:
            self.logline("Judilibre non configuré : recherche de décisions de justice ignorée (compte PISTE gratuit requis)", "warning")
        self.db.commit()

    @staticmethod
    def press_person_name(person: Entity) -> str:
        """« Prénom NOM » avec le seul premier prénom : c'est la forme employée par la presse."""
        d = person.data or {}
        if d.get("nom"):
            return f"{(d.get('prenoms') or '').split(' ')[0].split(',')[0]} {d['nom']}".strip()
        return person.label

    def linked_company_names(self, person: Entity, limit: int = 5) -> list[str]:
        """Sociétés dont la personne est (ou a été) dirigeante, pour contextualiser la recherche presse."""
        ids = [r.target_id for r in self.db.scalars(select(Relation).where(
            Relation.investigation_id == self.inv.id, Relation.source_id == person.id))]
        names = []
        for i in ids:
            e = self.db.get(Entity, i)
            if e and e.kind == "company" and not e.label.startswith(("SIREN ", "Entreprise non diffusible")):
                names.append(clean(((e.data or {}).get("identite") or {}).get("nom_raison_sociale")) or e.label)
        return list(dict.fromkeys(names))[:limit]

    async def press_web(self, targets: list[PressTarget]):
        """Presse et web : articles déjà parus sur chaque cible, notés par pertinence et contrôlés contre l'homonymie."""
        total = {"faible": 0, "moyen": 0, "eleve": 0}
        for t in targets:
            arts = await press_search.search_target(self, t)
            for a in arts:
                total[a["homonym_risk"]] += 1
                self.db.add(Document(
                    investigation_id=self.inv.id, entity_id=t.entity.id, kind="presse", title=(a["title"] or "")[:500],
                    url=a["url"], date=to_date(a["date"]), publisher=(a.get("publisher") or "")[:200] or None,
                    excerpt="; ".join(a["motifs"])[:1000] or None, qualification=a["qualification"], homonym_risk=a["homonym_risk"],
                    data={"score": a["score"], "motifs": a["motifs"], "keywords": a["keywords"], "langue": a.get("language"),
                          "requetes": a["requetes"], "sources": a["sources"], "media_url": a.get("publisher_url"),
                          "cible": t.name, "source_ids": a["source_ids"]},
                    source_id=a["source_ids"][0] if a["source_ids"] else None,
                ))
            ent_data = t.entity.data or {}
            t.entity.data = {**ent_data, "recherches_web": press_search.web_links(t)}
        self.db.commit()
        n = sum(total.values())
        self.logline(f"Presse et web : {n} article(s) déjà paru(s) — {total['faible']} rattaché(s) à la cible, "
                     f"{total['moyen']} au nom exact à vérifier, {total['eleve']} non vérifié(s) (homonymes possibles)")

    def rne_fallback(self, root: Entity, rne: dict, sid: str):
        """Composition issue du RNE (INPI) quand l'Annuaire la masque : rapprochement avec date de naissance possible."""
        added = 0
        for dg in rne.get("dirigeants") or []:
            if not dg.get("actif", True):
                continue
            if dg.get("type_dirigeant") == "personne physique" and dg.get("nom") and not is_masked(dg.get("nom")):
                pkey = person_key(dg["nom"], dg.get("prenoms"), dg.get("date_de_naissance"))
                person, _ = self.upsert_entity("person", pkey, person_label(dg["nom"], dg.get("prenoms")), 0, sid)
                if person:
                    person.data = {**(person.data or {}), "nom": dg["nom"], "prenoms": dg.get("prenoms"),
                                   "date_de_naissance": dg.get("date_de_naissance"), "origine": "RNE (INPI)"}
                    self.add_relation(person, root, "dirigeant", (dg.get("qualite") or "") + " – selon RNE", sid)
                    added += 1
            elif dg.get("siren"):
                other, created = self.upsert_entity("company", company_key(dg["siren"]), dg.get("denomination") or dg["siren"], 1, sid,
                                                    siren=dg["siren"])
                if other:
                    self.add_relation(other, root, "dirigeant_pm", (dg.get("qualite") or "") + " – selon RNE", sid)
                    if created and self.options["expand_pm"] and self.max_depth >= 1:
                        self.queue.append((dg["siren"], 1))
                    added += 1
        if rne.get("denomination") and root.label.startswith("Entreprise non diffusible"):
            root.label = rne["denomination"]
            self.inv.title = f"{root.label} ({root.siren})"
        self.logline(f"Composition complétée depuis le RNE (INPI) : {added} dirigeant(s)")

    async def optional_registries(self, root: Entity):
        if registry.insee.is_configured():
            res = await self.safe("INSEE Sirene – historique", registry.insee.unite_legale(root.siren))
            if res:
                sid = self.record(res)
                root.data = {**root.data, "sirene_historique": res.data}
                for p in res.data["periodes"]:
                    if p["changements"] and p["date_debut"]:
                        self.add_event(root, to_date(p["date_debut"]), "sirene_modification",
                                       f"Sirene : changement de {', '.join(p['changements'])}",
                                       f"Dénomination : {p['denomination']} · NAF : {p['activite']} · État : {p['etat']}", sid=sid)
            res = await self.safe("INSEE Sirene – établissements", registry.insee.etablissements(root.siren))
            if res:
                sid = self.record(res)
                root.data = {**root.data, "etablissements": res.data}
                for e in res.data:
                    self.add_event(root, to_date(e["date_creation"]), "etablissement",
                                   f"Ouverture de l'établissement {e['siret']}", e["adresse"], sid=sid)
        else:
            self.logline("INSEE Sirene non configuré : historique des établissements limité (clé gratuite requise)", "warning")
        if registry.inpi.is_configured():
            res = await self.safe("INPI RNE – composition", registry.inpi.company(root.siren))
            if res:
                sid = self.record(res)
                root.data = {**root.data, "rne": res.data}
                ident = root.data.get("identite") or {}
                if ident.get("non_diffusible") or not root.data.get("dirigeants_source"):
                    self.rne_fallback(root, res.data, sid)
            res = await self.safe("INPI RNE – documents", registry.inpi.attachments(root.siren))
            if res:
                sid = self.record(res)
                for doc in res.data["documents"]:
                    self.db.add(Document(
                        investigation_id=self.inv.id, entity_id=root.id, kind=doc["kind"], title=doc["title"][:500],
                        url=doc["url"], date=to_date(doc.get("date") or doc.get("date_cloture")), publisher="INPI – RNE",
                        qualification="information", homonym_risk="faible", data=doc, source_id=sid,
                    ))
                self.store_accounts(root, res.data, sid)
                self.db.flush()
                # Les actes d'abord : ils révèlent des associés et des sociétés que la cascade doit suivre
                await self.safe("INPI RNE – lecture des actes", self.read_acts(root, res.data["documents"], sid),
                                timeout=self.settings.ocr_budget_min * 60 + 120)
                await self.safe("INPI RNE – analyse des comptes déposés", self.audit_account_pdfs(root, res.data["documents"]),
                                timeout=180 + self.settings.ocr_budget_min * 60)
                await self.link_acts(root)
                self.store_lectures(root)
        else:
            msg = "INPI RNE non configuré : actes et comptes PDF non listés (compte gratuit requis)"
            if (root.data.get("identite") or {}).get("non_diffusible"):
                msg += ". Pour une entreprise non diffusible, le RNE permettrait aussi de récupérer la composition avec dates de naissance"
            self.logline(msg, "warning")
        self.db.commit()

    async def audit_account_pdfs(self, root: Entity, documents: list[dict], limit: int = 2):
        """Télécharge les derniers comptes publics déposés (PDF), en extrait le texte (sans OCR) et
        y recherche le rapport du commissaire aux comptes, l'opinion émise, les mentions de dons…
        Un fichier à la fois, supprimé aussitôt analysé (mémoire limitée)."""
        import hashlib
        import os
        import tempfile

        from .accounts_audit import extract_pdf_isolated

        comptes = [d for d in documents if d["kind"] == "comptes" and not d.get("confidentiel")]
        comptes.sort(key=lambda d: d.get("date_cloture") or d.get("date") or "", reverse=True)
        audits = []
        for doc in comptes[:limit]:
            fd, path = tempfile.mkstemp(suffix=".pdf")
            os.close(fd)
            try:
                self.checkpoint()
                size = await registry.inpi.download_pdf(doc["url"], path)
                with open(path, "rb") as f:
                    sha = hashlib.file_digest(f, "sha256").hexdigest()
                result = await asyncio.to_thread(extract_pdf_isolated, path)
                result = await self.ocr_if_scanned(root, doc, path, sha, result)
            except Exception as exc:
                self.logline(f"Comptes clos le {doc.get('date_cloture')} : analyse impossible ({type(exc).__name__})", "warning")
                continue
            finally:
                if os.path.exists(path):
                    os.unlink(path)
            sid = self.record(ConnectorResult(
                connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)", url=doc["url"],
                public_url=f"https://data.inpi.fr/entreprises/{root.siren}", status_code=200, sha256=sha, data=None,
                payload={"date_cloture": doc.get("date_cloture"), "taille_octets": size,
                         "pages": result["pages_total"], "texte_exploitable": result["texte_exploitable"]},
            ))
            audits.append({"date_cloture": doc.get("date_cloture"), "date_depot": doc.get("date"), "url": doc["url"],
                           "source_id": sid, **result})
            etat = ("document numérisé, lu par OCR (lignes sûres seulement)" if result.get("lecture_ocr") else "texte analysé"
                    if result["texte_exploitable"] else "document numérisé, texte non exploitable (OCR indisponible ou budget atteint)")
            self.logline(f"Comptes clos le {doc.get('date_cloture')} : {result['pages_total']} page(s), {etat}")
            gc.collect()
        root.data = {**root.data, "audit_documents": audits}
        self.db.flush()

    # ------------------------------------------------------------------ lecture des actes (OCR)
    ACT_TYPES = re.compile(r"cession|apport|capital|statuts|proces[- ]verbal|\bpv\b|decision|transmission|"
                           r"fusion|souscri|actions?|parts?|nantissement|agrement|nomination|renouvel|mandat|changement de|demission|associes?|dissolution|liquidation|"
                           r"prorogation|poursuite d.activite", re.I)
    # Lus en premier : les actes qui disent qui détient la société
    ACT_FIRST = re.compile(r"cession|statuts|souscri|apport|capital|associes?", re.I)
    ACT_MANDATES = re.compile(r"renouvel|nomination|mandat|changement de|commissaires? aux apports", re.I)

    def ocr_ok(self) -> bool:
        from .ocr import ocr_available

        if not self.settings.ocr_enabled or not ocr_available():
            return False
        if self.ocr_deadline is None:
            self.ocr_deadline = time.monotonic() + max(1, self.settings.ocr_budget_min) * 60
        if time.monotonic() > self.ocr_deadline:
            if not self.ocr_budget_hit:
                self.ocr_budget_hit = True
                self.logline(f"Lecture des documents numérisés : budget de {self.settings.ocr_budget_min} min atteint, "
                             "documents suivants non lus (lisibles depuis l'onglet Documents)", "warning")
            return False
        return True

    def doc_row(self, ent: Entity, doc: dict, sid: str | None) -> Document:
        """Document de la bibliothèque correspondant à un acte ou des comptes INPI (créé si besoin)."""
        row = self.db.scalar(select(Document).where(Document.investigation_id == self.inv.id, Document.url == doc["url"]))
        if not row:
            row = Document(investigation_id=self.inv.id, entity_id=ent.id, kind=doc["kind"], title=(doc.get("title") or "Document")[:500],
                           url=doc["url"], date=to_date(doc.get("date") or doc.get("date_cloture")), publisher="INPI – RNE",
                           qualification="information", homonym_risk="faible", data=doc, source_id=sid)
            self.db.add(row)
            self.db.flush()
        return row

    def lecture_bucket(self, ent: Entity) -> dict:
        return self.lectures.setdefault(ent.siren or ent.id, {
            "entity_id": ent.id, "siren": ent.siren, "societe": ent.label,
            "documents": [], "operations": [], "a_verifier": [], "passages_a_verifier": []})

    def add_reading(self, ent: Entity, doc: dict, reading: dict, sid: str):
        """Range le résultat d'une lecture : opérations lues (texte natif ou dactylographié bien reconnu)
        d'un côté, tout ce qui est manuscrit ou incertain de l'autre, chacun avec son document d'origine."""
        from .act_index import index_reading
        from .act_links import FACT_KEYS

        summary = {k: reading.get(k) for k in ("pages_total", "pages_lues", "pages_texte", "pages_ocr", "pages_non_lues",
                                                "lignes_ocr", "lignes_incertaines", "erreurs")}
        facts = {k: v for k, v in (reading.get("faits") or {}).items() if k in FACT_KEYS} or None

        def save() -> Document:
            row = self.doc_row(ent, doc, sid)
            row.data = {**(row.data or {}), "lecture": {**summary, "operations": len(reading.get("operations") or []),
                                                        "a_verifier": len(reading.get("a_verifier") or [])}}
            index_reading(self.db, ent, doc, facts)
            return row

        row = self.write(save)
        pdf = f"/api/investigations/{self.inv.id}/documents/{row.id}/pdf"
        ref = {"document_id": row.id, "document": doc.get("title"), "date_document": doc.get("date"), "pdf": pdf, "source_id": sid,
               "siren_document": ent.siren, "societe_document": ent.label}
        if doc.get("date_cloture"):
            ref["exercice"] = doc["date_cloture"]
        b = self.lecture_bucket(ent)
        b["documents"].append({**ref, **summary, "kind": doc.get("kind"), "faits": facts})
        b["operations"] += [{**o, **ref, "pdf": f"{pdf}#page={o['page']}"} for o in reading.get("operations") or []]
        b["a_verifier"] += [{**o, **ref, "pdf": f"{pdf}#page={o['page']}"} for o in reading.get("a_verifier") or []]
        b["passages_a_verifier"] += [{**p, **ref, "pdf": f"{pdf}#page={p['page']}"} for p in reading.get("passages_a_verifier") or []]

    async def read_pdf_url(self, ent: Entity, doc: dict) -> tuple[dict, str]:
        import hashlib
        import os
        import tempfile

        from .ocr import read_document_isolated

        siren, max_pages = ent.siren, self.settings.ocr_max_pages if self.ocr_ok() else 0
        self.checkpoint()  # téléchargement et OCR durent plusieurs minutes : aucune transaction ouverte pendant ce temps
        fd, path = tempfile.mkstemp(suffix=".pdf")
        os.close(fd)
        try:
            size = await registry.inpi.download_pdf(doc["url"], path)
            with open(path, "rb") as f:
                sha = hashlib.file_digest(f, "sha256").hexdigest()
            reading = await asyncio.to_thread(read_document_isolated, path, siren, max_pages, timeout=self.read_timeout())
        finally:
            if os.path.exists(path):
                os.unlink(path)
        reading.pop("_pages_sures", None)
        result = ConnectorResult(
            connector="inpi_rne", source_name="INPI – RNE (acte déposé, PDF)", url=doc["url"],
            public_url=f"https://data.inpi.fr/entreprises/{siren}", status_code=200, sha256=sha, data=None,
            payload={"titre": doc.get("title"), "date": doc.get("date"), "taille_octets": size,
                     **{k: reading.get(k) for k in ("pages_total", "pages_texte", "pages_ocr", "lignes_incertaines")}})
        return reading, self.write(lambda: self.record(result))

    async def read_acts(self, ent: Entity, documents: list[dict], list_sid: str | None = None):
        """Lit les actes les plus récents touchant au capital (cessions, apports, augmentations, statuts, PV) :
        texte natif ou OCR, montants contre titres, et passages manuscrits à vérifier à la main."""
        from .accounts_audit import _norm

        actes = [d for d in documents if d.get("kind") == "acte"
                 and self.ACT_TYPES.search(_norm(" ".join([d.get("title") or "", *[t or "" for t in d.get("types") or []]])))]
        actes.sort(key=lambda d: d.get("date") or "", reverse=True)
        actes.sort(key=lambda d: not self.ACT_FIRST.search(_norm(" ".join([d.get("title") or "", *[t or "" for t in d.get("types") or []]]))))
        b = self.lecture_bucket(ent)
        b["actes_disponibles"] = sum(1 for d in documents if d.get("kind") == "acte")
        b["actes_capital"] = len(actes)
        # Liste des dépôts : un renouvellement ou un rapport de commissaire aux apports peut y figurer sans avoir été lu
        b["depots_actes"] = [{"date": (d.get("date") or "")[:10], "titre": d.get("title")} for d in documents if d.get("kind") == "acte"]
        limit = self.settings.ocr_docs_per_company
        # En plus des actes sur le capital : les derniers portant sur les mandats, et les rapports sur les apports
        extra = [d for d in actes[limit:] if self.ACT_MANDATES.search(_norm(d.get("title") or ""))]
        extra.sort(key=lambda d: d.get("date") or "", reverse=True)
        for doc in actes[:limit] + extra[:self.settings.ocr_mandate_docs]:
            if not self.ocr_ok() and self.ocr_budget_hit:
                b.setdefault("non_lus", []).append({"document": doc.get("title"), "date": doc.get("date"),
                                                    "document_id": self.doc_row(ent, doc, list_sid).id})
                continue
            try:
                reading, sid = await self.read_pdf_url(ent, doc)
            except Exception as exc:
                self.logline(f"Acte « {doc.get('title')} » de {ent.label} : lecture impossible ({type(exc).__name__})", "warning")
                continue
            self.add_reading(ent, doc, reading, sid)
            self.logline(f"Acte « {(doc.get('title') or '')[:60]} » ({ent.label}) : {reading['pages_total']} page(s), "
                         f"{reading['pages_ocr']} lue(s) par OCR, {len(reading['operations'])} opération(s) lue(s), "
                         f"{len(reading['a_verifier'])} mention(s) et {len(reading['passages_a_verifier'])} page(s) à vérifier à la main")
            gc.collect()
        self.db.flush()

    async def ocr_if_scanned(self, ent: Entity, doc: dict, path: str, sha: str, result: dict) -> dict:
        """Comptes numérisés : OCR, puis analyse (CAC, participations…) sur les seules lignes sûres.
        Les mentions manuscrites ou incertaines vont dans la lecture « à vérifier à la main »."""
        from .accounts_audit import analyze_pdf_text
        from .ocr import read_document_isolated

        native = bool(result.get("texte_exploitable"))
        if not native and not self.ocr_ok():
            return result
        siren = ent.siren
        self.checkpoint()
        # Texte natif : pas d'OCR, seuls les faits (filiales, mandats déclarés, cautions) sont relevés
        try:
            reading = await asyncio.to_thread(read_document_isolated, path, siren, 0 if native else self.settings.ocr_max_pages,
                                              timeout=120 if native else self.read_timeout())
        except Exception as exc:
            if not native:
                raise
            # L'analyse du texte est déjà faite : seul le relevé complémentaire manque
            self.logline(f"Comptes de {ent.label} : relevé des faits impossible ({type(exc).__name__})", "warning")
            return result
        sure = reading.pop("_pages_sures", [])
        sid = self.record(ConnectorResult(
            connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)" if native else "INPI – RNE (comptes déposés, PDF lu par OCR)", url=doc["url"],
            public_url=f"https://data.inpi.fr/entreprises/{ent.siren}", status_code=200, sha256=sha, data=None,
            payload={"date_cloture": doc.get("date_cloture"), **{k: reading.get(k) for k in ("pages_total", "pages_ocr", "lignes_incertaines")}}))
        self.add_reading(ent, doc, reading, sid)
        if native:
            return result
        analysis = analyze_pdf_text(sure)
        return {**result, **analysis, "pages_total": result.get("pages_total"), "lecture_ocr": True,
                "texte_exploitable": analysis["texte_exploitable"]}

    def read_timeout(self) -> int:
        """Un seul document ne peut pas consommer plus de la moitié du budget de lecture commun."""
        total = max(1, self.settings.ocr_budget_min) * 60
        left = (self.ocr_deadline - time.monotonic()) if self.ocr_deadline else total
        return int(max(120, min(left, total / 2) + 60))

    async def link_acts(self, ent: Entity):
        """Relie à la cartographie ce que les actes ont révélé. Une erreur ici ne fait jamais échouer l'investigation."""
        from .act_links import link_facts

        try:
            await link_facts(self, ent, self.lecture_bucket(ent))
        except Exception as exc:
            log.exception("Liens tirés des actes")
            self.logline(f"Actes de {ent.label} : liens non établis ({type(exc).__name__})", "warning")

    def cross_acts(self, root: Entity):
        """Recoupe le réseau avec les actes lus lors d'autres investigations (index local)."""
        from .act_index import cross_check

        try:
            found = cross_check(self, root)
        except Exception as exc:
            log.exception("Index des actes")
            self.logline(f"Recoupement avec les actes déjà lus impossible ({type(exc).__name__})", "warning")
            return
        for c in found:
            if c["certain"] and c["siren_societe"]:
                owner, _ = self.upsert_entity("company", company_key(c["siren_societe"]), c["societe"],
                                              self.db.get(Entity, c["entity_id"]).depth + 1, None, siren=c["siren_societe"])
                self.add_relation(owner, self.db.get(Entity, c["entity_id"]), "cite_acte", f"Cité dans un acte : {c['role']}"[:200],
                                  pdf=c["pdf"], index=True)
        root.data = {**root.data, "recoupements_actes": found}
        if found:
            self.logline(f"Actes lus lors d'autres investigations : {len(found)} citation(s) de sociétés ou personnes de ce réseau")
        self.db.commit()

    async def read_linked_acts(self, root: Entity):
        """Lit aussi les actes des sociétés entrées au capital de la cible (ou détenues par elle) : c'est souvent là que
        se trouve le maillon suivant. Limité à quelques sociétés et au budget de lecture commun."""
        if not registry.inpi.is_configured():
            return
        order = {"actionnaire": 0, "ancien_actionnaire": 0, "dirigeant_pm": 1, "participation": 2}
        targets: dict[str, int] = {}
        for r in self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id, Relation.kind.in_(order))):
            if root.id in (r.source_id, r.target_id):
                other = r.target_id if r.source_id == root.id else r.source_id
                targets[other] = min(order[r.kind], targets.get(other, 9))
        by_id = {e.id: e for e in self.entities.values()}
        linked = [by_id[i] for i in sorted(targets, key=targets.get) if i in by_id and by_id[i].kind == "company" and by_id[i].siren]
        done, known = 0, set(self.entities)
        for ent in linked:
            if done >= self.settings.ocr_linked_companies or not self.ocr_ok() or self.memory_tight():
                break
            if ent.siren in self.lectures:
                continue
            res = await self.safe(f"INPI documents {ent.siren}", registry.inpi.attachments(ent.siren), timeout=STEP_TIMEOUT)
            if not res:
                continue
            done += 1
            sid = self.record(res)
            self.store_accounts(ent, res.data, sid)
            await self.safe(f"Lecture des actes {ent.siren}", self.read_acts(ent, res.data["documents"], sid),
                            timeout=self.settings.ocr_budget_min * 60 + 120)
            await self.link_acts(ent)
        if done:
            self.store_lectures(root)
        # La cascade est terminée : les sociétés découvertes ici n'ont encore ni identité ni dirigeants
        new = [e for e in list(self.entities.values()) if e.kind == "company" and e.siren and e.key not in known
               and not (e.data or {}).get("identite")]
        for ent in new[:self.settings.ocr_linked_companies * 2]:
            if self.memory_tight():
                break
            await self.safe(f"Société découverte dans un acte {ent.siren}", self.process_company(ent.siren, ent.depth), timeout=STEP_TIMEOUT)
        self.db.commit()

    @staticmethod
    def store_accounts(ent: Entity, data: dict, sid: str):
        """Comptes détaillés (liasse) et dates de dépôt : ils alimentent les contrôles de légalité de chaque société."""
        ent.data = {**(ent.data or {}), "comptes_inpi": {
            "bilans_saisis": data.get("bilans_saisis") or [], "source_id": sid,
            "depots": [{k: d.get(k) for k in ("date", "date_cloture", "type_bilan", "confidentialite")}
                       for d in data.get("documents") or [] if d["kind"] == "comptes"]}}

    async def read_linked_accounts(self, root: Entity):
        """Comptes détaillés des sociétés les plus proches de la cible, pour que la même recherche contrôle aussi leur
        situation. D'abord celles que dirigent les mêmes personnes, puis les autres sociétés reliées directement."""
        limit = self.settings.linked_accounts_companies
        if limit <= 0 or not registry.inpi.is_configured():
            return
        by_id = {e.id: e for e in self.entities.values()}
        kinds = ("dirigeant", "dirigeant_pm", "actionnaire", "participation")
        rels = list(self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id, Relation.kind.in_(kinds))))
        heads = {r.source_id for r in rels if r.target_id == root.id} | {root.id}
        score = Counter()
        for r in rels:
            if r.source_id in heads:
                score[r.target_id] += 2
            if r.target_id == root.id:
                score[r.source_id] += 1
        targets = [by_id[i] for i, _ in score.most_common() if i in by_id and i != root.id]
        targets = [e for e in targets if e.kind == "company" and e.siren and not (e.data or {}).get("comptes_inpi")
                   and not str(((e.data or {}).get("identite") or {}).get("nature_juridique") or "").startswith(("4", "7", "9"))]
        read = 0
        for ent in targets[:limit]:
            if self.memory_tight():
                self.logline("Mémoire du serveur proche de sa limite : comptes détaillés des autres sociétés liées non lus", "warning")
                break
            res = await self.safe(f"INPI documents {ent.siren}", registry.inpi.attachments(ent.siren), timeout=LINKED_STEP_TIMEOUT, breaker=True)
            if res:
                self.store_accounts(ent, res.data, self.record(res))
                read += 1
                self.db.commit()
        if targets:
            self.logline(f"Comptes détaillés de {read} société(s) liée(s) obtenus pour les contrôles de légalité"
                         + (f" ({len(targets) - limit} autre(s) au-delà du plafond de {limit})" if len(targets) > limit else ""))

    def store_lectures(self, root: Entity):
        from .ocr import ocr_available

        root.data = {**root.data, "lecture_actes": {
            "ocr_disponible": bool(self.settings.ocr_enabled and ocr_available()),
            "budget_atteint": self.ocr_budget_hit, "budget_min": self.settings.ocr_budget_min,
            "societes": copy.deepcopy(list(self.lectures.values()))}}
        flag_modified(root, "data")  # les lectures sont complétées sur place : la comparaison ne verrait aucun changement
        self.db.flush()

    async def cascade(self) -> float:
        """Parcours en largeur : mandats des personnes, puis sociétés liées, niveau par niveau."""
        level = 0
        started = time.monotonic()
        span = 40 / (self.max_depth + 1)  # part de la barre de progression par niveau
        sem = asyncio.Semaphore(self.settings.concurrency)

        async def limited(coro):
            async with sem:
                return await coro

        while level <= self.max_depth:
            base = 30 + span * level
            if self.options["expand_persons"] and level < self.max_depth:
                persons = [e for e in self.entities.values()
                           if e.kind == "person" and e.depth == level and not e.expanded and e.key not in self.seen_persons]
                for p in persons:
                    self.seen_persons.add(p.key)
                self.logline(f"Niveau {level} : recherche des mandats de {len(persons)} personne(s)")
                for i in range(0, len(persons), self.batch):
                    if self.memory_tight():
                        self.logline(f"Mémoire du serveur proche de sa limite ({rss_mb()} Mo) : mandats de "
                                     f"{len(persons) - i} personne(s) non recherchés", "warning")
                        break
                    chunk = persons[i:i + self.batch]
                    results = await asyncio.gather(*(limited(self.fetch_person(p)) for p in chunk))
                    for p, res in zip(chunk, results):
                        self.apply_person(p, level, res)
                    self.set_progress(int(base + span * 0.4 * min(1, (i + len(chunk)) / max(len(persons), 1))))
            next_items = []
            for s, d in self.queue:
                ent = self.entities.get(company_key(s))
                if d == level + 1 and not (ent and ent.expanded) and (s, d) not in next_items:
                    next_items.append((s, d))
            self.queue = deque((s, d) for (s, d) in self.queue if d != level + 1)
            if next_items:
                self.logline(f"Niveau {level + 1} : analyse de {len(next_items)} société(s) liée(s)")
            # Priorité aux sociétés les plus connectées au réseau déjà collecté
            degree = Counter()
            for rel in self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id)):
                degree[rel.source_id] += 1
                degree[rel.target_id] += 1
            def prio(item):
                ent = self.entities.get(company_key(item[0]))
                return -(degree.get(ent.id, 0) if ent else 0)
            next_items.sort(key=prio)
            stop_reason = None
            done_n = 0

            async def develop(s_, d_):
                nonlocal stop_reason
                if stop_reason:
                    return None
                if self.memory_tight():
                    stop_reason = f"Mémoire du serveur proche de sa limite ({rss_mb()} Mo)"
                    return None
                if time.monotonic() - started > self.cascade_budget:
                    stop_reason = f"Budget de temps de la cascade atteint ({self.cascade_budget // 60} min)"
                    return None
                return s_, d_, await self.fetch_company(s_, d_)

            # File glissante : une société lente ne bloque plus les autres
            pending = [asyncio.ensure_future(limited(develop(s_, d_))) for s_, d_ in next_items]
            try:
                for fut in asyncio.as_completed(pending):
                    out = await fut
                    if out is None:
                        continue
                    s_, d_, pre = out
                    await self.process_company(s_, d_, prefetched=pre)
                    done_n += 1
                    self.set_progress(int(base + span * (0.4 + 0.6 * done_n / len(next_items))))
                    if done_n % 16 == 0:
                        self.logline(f"Niveau {level + 1} : {done_n}/{len(next_items)} sociétés analysées ({len(self.entities)} entités)")
            finally:
                for f in pending:  # arrêt demandé : on annule les collectes restantes
                    f.cancel()
            if stop_reason:
                self.logline(f"{stop_reason} : {len(next_items) - done_n} société(s) non développée(s) (les moins connectées), "
                             "conclusion avec les données collectées", "warning")
                next_items = []
            self.logline(f"Niveau {level + 1} traité : {len(self.entities)} entités au total")
            self.set_progress(int(30 + span * (level + 1)))
            if time.monotonic() - started > self.cascade_budget:
                break
            if not next_items and not any(e.kind == "person" and not e.expanded and e.depth == level + 1 for e in self.entities.values()):
                break
            level += 1
            if len(self.entities) >= self.settings.max_entities:
                self.logline(f"Plafond de {self.settings.max_entities} entités atteint : cascade arrêtée", "warning")
                break
        return started

    async def climb_holdings(self, starts: list[Entity]):
        """Remonte les chaînes de holdings au-delà de la profondeur demandée.

        À chaque niveau, les sociétés qui dirigent (dirigeant personne morale) une société de la chaîne sont
        développées si la cascade ne l'a pas fait : identité, siège, dirigeants. Leurs propres dirigeants
        personnes morales forment le niveau suivant. Plafonné en niveaux et en nombre de sociétés."""
        max_levels, cap = self.settings.holding_max_levels, self.settings.holding_max_companies
        if max_levels <= 0 or not starts:
            return
        frontier = {e.id for e in starts}
        seen = set(frontier)
        fetched, reached = 0, 0
        for level in range(1, max_levels + 1):
            parents = []
            for r in self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id,
                                                            Relation.kind == "dirigeant_pm")):
                if r.target_id in frontier and r.source_id not in seen:
                    ent = self.db.get(Entity, r.source_id)
                    if ent is not None and ent.kind == "company" and ent.siren:
                        parents.append(ent)
                        seen.add(ent.id)
            if not parents:
                break
            reached = level
            todo = [p for p in parents if not any((p.data or {}).get(k) for k in ("identite", "introuvable", "collecte_incomplete"))]
            for p in todo:
                if fetched >= cap or self.memory_tight() or len(self.entities) >= self.settings.max_entities:
                    self.logline(f"Holdings : remontée arrêtée au niveau {level} (plafond atteint)", "warning")
                    self.db.commit()
                    return self.logline_holdings(reached, fetched)
                await self.process_company(p.siren, p.depth)
                fetched += 1
            self.db.commit()
            frontier = {p.id for p in parents}
        self.logline_holdings(reached, fetched)

    def logline_holdings(self, levels: int, fetched: int):
        if levels:
            self.logline(f"Holdings : chaîne de dirigeants personnes morales remontée sur {levels} niveau(x)"
                         + (f", {fetched} holding(s) développée(s) au-delà de la cascade" if fetched else ""))

    async def scan_participations(self, companies: list[Entity], max_companies: int = 5):
        """Lit les derniers comptes déposés (PDF, INPI) de chaque société et relève les filiales et participations
        citées. Un SIREN cité, ou un nom identique à une société du registre, devient un lien « participation »."""
        from .accounts_audit import extract_pdf_isolated

        report = []
        if not registry.inpi.is_configured():
            self.logline("Participations : identifiants INPI non configurés, comptes déposés non lus "
                         "(INPI_USERNAME et INPI_PASSWORD, compte gratuit sur data.inpi.fr)", "warning")
            return [{"statut": "inpi_non_configure"}]
        import hashlib
        import os
        import tempfile

        for ent in companies[:max_companies]:
            item = {"entity_id": ent.id, "siren": ent.siren, "societe": ent.label}
            report.append(item)
            res = await self.safe(f"INPI documents {ent.siren}", registry.inpi.attachments(ent.siren), timeout=STEP_TIMEOUT)
            if not res:
                item["statut"] = "indisponible"
                continue
            sid = self.record(res)
            self.store_accounts(ent, res.data, sid)
            await self.safe(f"Lecture des actes {ent.siren}", self.read_acts(ent, res.data["documents"], sid),
                            timeout=self.settings.ocr_budget_min * 60 + 120)
            comptes = sorted([d for d in res.data["documents"] if d["kind"] == "comptes"],
                             key=lambda d: d.get("date_cloture") or d.get("date") or "", reverse=True)
            public = [d for d in comptes if not d.get("confidentiel")]
            if not comptes:
                item["statut"] = "aucun_compte"
                continue
            if not public:
                item.update(statut="confidentiels", exercice=comptes[0].get("date_cloture"))
                continue
            doc = public[0]
            item["exercice"] = doc.get("date_cloture")
            fd, path = tempfile.mkstemp(suffix=".pdf")
            os.close(fd)
            try:
                self.checkpoint()
                await registry.inpi.download_pdf(doc["url"], path)
                with open(path, "rb") as f:
                    sha = hashlib.file_digest(f, "sha256").hexdigest()
                result = await asyncio.to_thread(extract_pdf_isolated, path)
                result = await self.ocr_if_scanned(ent, doc, path, sha, result)
            except Exception as exc:
                item["statut"] = "illisible"
                self.logline(f"Participations {ent.label} : comptes illisibles ({type(exc).__name__})", "warning")
                continue
            finally:
                if os.path.exists(path):
                    os.unlink(path)
            psid = self.record(ConnectorResult(
                connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)", url=doc["url"],
                public_url=f"https://data.inpi.fr/entreprises/{ent.siren}", status_code=200, sha256=sha, data=None,
                payload={"date_cloture": doc.get("date_cloture"), "participations": result.get("participations")}))
            if not result.get("texte_exploitable"):
                item["statut"] = "scanne"  # document numérisé : texte non lisible sans OCR
                continue
            parts = result.get("participations") or {}
            found = []
            for siren in parts.get("sirens") or []:
                if siren == ent.siren:
                    continue
                other = self.entities.get(company_key(siren))
                label = other.label if other else None
                if not other:
                    r = await self.safe(f"Annuaire {siren}", registry.annuaire.get_company(siren), timeout=LINKED_STEP_TIMEOUT)
                    if not r:
                        continue
                    label = r.data.get("nom_complet") or siren
                    other, _ = self.upsert_entity("company", company_key(siren), label, ent.depth + 1, self.record(r), siren=siren)
                if other:
                    self.add_relation(ent, other, "participation", f"Citée dans les comptes {doc.get('date_cloture') or ''}".strip(),
                                      psid, via="siren")
                    found.append({"societe": label, "siren": siren, "via": "SIREN cité"})
            for name in (parts.get("noms") or [])[:10]:
                key = normalize(re.sub(r"\b(sas|sasu|sarl|eurl|sa|sci|snc|sc|societe|ste)\b", "", normalize(name))).strip()
                if len(key) < 3 or any(key in normalize(f["societe"]) for f in found):
                    continue
                r = await self.safe(f"Recherche « {name} »", registry.annuaire.search(name, per_page=5), timeout=LINKED_STEP_TIMEOUT)
                hit = None
                for c in (r.data if r else []):
                    cname = normalize(re.sub(r"(?i)\b(sas|sasu|sarl|eurl|sa|sci|snc|sc|societe|ste)\b", "", c.get("nom_raison_sociale") or c.get("nom_complet") or "")).strip()
                    if cname == key and c.get("siren") != ent.siren:
                        hit = c
                        break
                if not hit:
                    found.append({"societe": name, "siren": None, "via": "nom cité, non rapproché du registre"})
                    continue
                other, _ = self.upsert_entity("company", company_key(hit["siren"]), hit.get("nom_complet") or name, ent.depth + 1,
                                              self.record(r), siren=hit["siren"])
                if other:
                    self.add_relation(ent, other, "participation", f"Citée dans les comptes {doc.get('date_cloture') or ''}".strip(),
                                      psid, via="nom")
                    found.append({"societe": other.label, "siren": hit["siren"], "via": "nom identique au registre (à vérifier)"})
            item.update(statut="lu", participations=found, pages=parts.get("pages") or [], source_id=psid)
            self.logline(f"Comptes {doc.get('date_cloture')} de {ent.label} : "
                         + (f"{len(found)} filiale(s) ou participation(s) citée(s)" if found else "aucune participation identifiable"))
            gc.collect()
        self.db.commit()
        return report

    def record_history(self):
        """Conserve l'état de chaque société collectée et inscrit au journal les changements depuis le passage précédent."""
        from . import history

        root_changes, total, companies = [], 0, 0
        try:
            for ent in list(self.entities.values()):
                if ent.kind != "company" or not ent.siren or not (ent.data or {}).get("identite"):
                    continue
                annonces, scope = self.history_bodacc.get(ent.siren, (None, "complet"))
                state = history.state_from_entity(ent.data, annonces, scope)
                if not state:
                    continue
                changes = history.record(self.db, ent.siren, state, "enquete", self.inv.id, label=ent.label)
                companies += 1
                total += len(changes)
                if ent.is_root:
                    root_changes = changes
            self.db.commit()
        except Exception as exc:  # l'historique ne doit jamais faire échouer l'investigation
            self.rollback()
            self.logline(f"Historique des changements impossible ({type(exc).__name__}: {exc})", "warning")
            return
        if root_changes:
            prev = root_changes[0].previous_at
            self.logline(f"Changements depuis le passage du {prev.strftime('%d/%m/%Y') if prev else '?'} : "
                         + " ; ".join(c.title for c in root_changes[:6]) + (" ; …" if len(root_changes) > 6 else ""), "warning")
        self.logline(f"Historique : état de {companies} société(s) enregistré, {total} changement(s) détecté(s) "
                     "depuis les passages précédents")
        self.history_bodacc.clear()

    # ------------------------------------------------------------------ investigation sur une personne
    async def run_person(self):
        """Racine = personne physique. Mandats au RNE (via l'Annuaire), mandats passés publiés au BODACC,
        puis cascade sur ses sociétés, sanctions personnelles, détection d'anomalies et fiche personne."""
        from .ai import summarize_investigation
        from .person import birth_label, build_profile, identities, same_person_name
        from .redflags import detect_red_flags

        inv = self.inv
        p = self.options.get("person") or {}
        nom, prenoms = (p.get("nom") or "").strip(), (p.get("prenoms") or "").strip() or None
        birth = (p.get("date_naissance") or "").strip()[:7] or None
        if not nom:
            raise RuntimeError("Nom de la personne manquant")
        label = person_label(nom, prenoms)
        root, _ = self.upsert_entity("person", person_key(nom, prenoms, birth), label, 0, None, is_root=True)
        root.data = {"nom": nom.upper(), "prenoms": prenoms, "date_de_naissance": birth, "origine": "Recherche par nom"}
        root.expanded = True
        self.seen_persons.add(root.key)
        inv.title = label + (f", né(e) en {birth_label(birth)}" if birth else " (date de naissance non précisée)")
        self.db.commit()
        if not birth:
            self.logline("Date de naissance non précisée : risque d'homonymie élevé, les mandats de personnes "
                         "différentes portant le même nom peuvent être mélangés", "warning")

        # 1. Mandats au Registre national des entreprises (dirigeants repris par l'Annuaire)
        res = await self.safe(f"Mandats de {label}", registry.annuaire.search_person_all(nom, prenoms, birth))
        if res is None:
            raise RuntimeError("Annuaire des entreprises indisponible : réessayez dans quelques minutes")
        sid = self.record(res)
        if birth:  # autres identités portant le même nom (pour signaler l'homonymie)
            others = await self.safe(f"Homonymes de {label}", registry.annuaire.search_person_all(nom, prenoms, None, max_pages=2),
                                     timeout=LINKED_STEP_TIMEOUT)
            groups = identities(others.data, nom, prenoms) if others else []
        else:
            groups = identities(res.data, nom, prenoms)
        root.data = {**root.data, "identites_homonymes": [
            {k: g[k] for k in ("label", "date_de_naissance", "naissance", "nb_societes", "nb_actives", "communes")} for g in groups]}
        confirmed: set[str] = set()
        for company in res.data:
            siren = company.get("siren")
            match = next((dg for dg in company.get("dirigeants") or [] if dg.get("type_dirigeant") == "personne physique"
                          and same_person_name(dg, nom, prenoms)
                          and (not birth or (dg.get("date_de_naissance") or "")[:7] == birth)), None)
            if not match or not siren:
                continue
            other, created = self.upsert_entity("company", company_key(siren), company.get("nom_complet") or siren, 1, sid, siren=siren)
            if not other:
                break
            other.data = {**(other.data or {}), "profil_mandat": mandate_profile(company)}
            self.add_relation(root, other, "dirigeant", match.get("qualite") or "Dirigeant", sid,
                              identite_confirmee=bool(birth), naissance_registre=(match.get("date_de_naissance") or "")[:7] or None)
            confirmed.add(siren)
            if created and self.max_depth >= 1:
                self.queue.append((siren, 1))
        self.logline(f"Registre national des entreprises : {len(confirmed)} mandat(s) au nom de {label}"
                     + (f" né(e) en {birth_label(birth)}" if birth else "")
                     + (f" ; {len(groups)} identité(s) différente(s) portent ce nom" if len(groups) > 1 else ""))
        self.set_progress(15)

        # 2. Mandats passés publiés au BODACC (compositions depuis 2008)
        res = await self.safe(f"BODACC – mentions de {label}", registry.bodacc.person_mentions(nom, prenoms), timeout=STEP_TIMEOUT)
        if res and res.data:
            sid = self.record(res)
            by_siren: dict[str, list[dict]] = {}
            for m in res.data:
                for siren in m["registre"][:1]:
                    by_siren.setdefault(siren, []).append(m)
            added = 0
            for siren, ms in sorted(by_siren.items(), key=lambda kv: -len(kv[1])):
                ms.sort(key=lambda m: m.get("date") or "")
                roles = sorted({m["fonction"] for m in ms if m.get("fonction")})
                info = {"premiere_mention": ms[0].get("date"), "derniere_mention": ms[-1].get("date"),
                        "dernier_statut": ms[-1].get("statut"),
                        "extraits": [{"date": m.get("date"), "texte": m.get("extrait"), "url": m.get("url")} for m in ms[-3:]]}
                ent = self.entities.get(company_key(siren))
                if siren in confirmed and ent:
                    rel = self.db.scalar(select(Relation).where(Relation.investigation_id == inv.id, Relation.source_id == root.id,
                                                                Relation.target_id == ent.id, Relation.kind == "dirigeant"))
                    if rel:
                        rel.data = {**(rel.data or {}), **info}
                        if sid not in rel.source_ids:
                            rel.source_ids = [*rel.source_ids, sid]
                    continue
                if added >= 40:
                    continue
                other, created = self.upsert_entity("company", company_key(siren), ms[-1].get("denomination") or siren, 1, sid, siren=siren)
                if not other:
                    break
                self.add_relation(root, other, "ancien_dirigeant", (", ".join(roles) or "Mention") + " – selon BODACC", sid,
                                  identite_confirmee=False, **info)
                added += 1
                if created and self.max_depth >= 1:
                    self.queue.append((siren, 1))
            self.logline(f"BODACC : {len(res.data)} mention(s) dans des compositions publiées, {added} société(s) supplémentaire(s) "
                         "(mandats passés probables, à confirmer : le BODACC ne publie pas la date de naissance)")
        self.db.commit()
        self.set_progress(30)

        # 3. Cascade sur les sociétés de la personne (profil, comptes, procédures, codirigeants…)
        started = await self.cascade()
        self.db.commit()
        self.log_source_stats(started)
        self.set_progress(72)

        # 4. Filiales et participations citées dans les comptes déposés de ses sociétés
        own = [self.entities[company_key(x)] for x in confirmed if company_key(x) in self.entities]
        own.sort(key=lambda e: (((e.data or {}).get("identite") or {}).get("etat_administratif") == "C",
                                not str(((e.data or {}).get("identite") or {}).get("activite_principale") or "").startswith(("64", "70.10"))))
        await self.safe("Remontée des holdings", self.climb_holdings(own), timeout=STEP_TIMEOUT * 4)
        root.data = {**root.data, "participations": await self.scan_participations(own)}
        await self.safe("Comptes des sociétés liées", self.read_linked_accounts(root), timeout=LINKED_STEP_TIMEOUT * 10)
        for ent in own:
            if ent.siren in self.lectures:
                await self.link_acts(ent)
        self.store_lectures(root)
        self.cross_acts(root)
        self.db.commit()

        # 5. Interdictions de gérer, faillites personnelles, sanctions AMF, gels des avoirs
        await self.complementary_checks(root)
        try:
            from .sanctions import log_screening, screen
            log_screening(self, root, await screen(self, root))
        except Exception as exc:
            self.rollback()
            self.logline(f"Criblage des sanctions impossible ({type(exc).__name__}: {exc})", "error")
        await self.h2a_check(root)
        self.public_roles(root)
        await self.public_contracts(root)
        await self.press_and_judicial(root)
        self.record_history()
        self.set_progress(85)

        flags = detect_red_flags(self.db, inv)
        self.logline(f"{len(flags)} signal(aux) d'alerte détecté(s)")
        root.data = {**root.data, "profil_personne": build_profile(self.db, inv, root)}
        self.db.commit()
        self.set_progress(92)

        summary, engine = await summarize_investigation(self.db, inv)
        inv.summary, inv.summary_engine = summary, engine
        inv.status, inv.progress = "done", 100
        inv.finished_at = datetime.now(timezone.utc)
        self.logline("Investigation terminée")
        self.db.commit()

    # ------------------------------------------------------------------ orchestration
    async def run(self):
        from .ai import summarize_investigation
        from .redflags import detect_red_flags

        inv = self.inv
        inv.status, inv.progress, inv.error = "running", 1, None
        inv.options = {**(inv.options or {}), "_version": current_version()}
        inv.log = []
        for model in (RedFlag, Document, Event, Financial, Relation, Entity, SourceRecord):
            self.db.execute(delete(model).where(model.investigation_id == inv.id))
        self.db.commit()
        self.logline(f"Démarrage de l'investigation « {inv.query} » (profondeur {self.max_depth})")
        if self.options.get("mode") == "person":
            await self.run_person()
            return

        siren = await self.resolve_root()
        if not siren:
            raise RuntimeError(f"Aucune entreprise trouvée pour « {inv.query} »")
        inv.root_siren = siren
        self.db.commit()

        await self.process_company(siren, 0)
        root = self.entities.get(company_key(siren))
        if root is None or (root.data or {}).get("collecte_incomplete"):
            raise RuntimeError(f"Annuaire des entreprises indisponible pour le SIREN {siren} : réessayez dans quelques minutes")
        if (root.data or {}).get("introuvable"):
            raise RuntimeError(f"SIREN {siren} introuvable dans l'Annuaire des entreprises")
        root.is_root = True
        inv.title = f"{root.label} ({siren})"
        self.set_progress(15)

        await self.optional_registries(root)
        self.set_progress(25)

        if self.options["shared_address"]:
            await self.shared_address(root)
        self.set_progress(30)

        started = await self.cascade()
        self.db.commit()
        await self.safe("Actes des sociétés liées", self.read_linked_acts(root), timeout=self.settings.ocr_budget_min * 60 + 300)
        self.cross_acts(root)
        await self.safe("Remontée des holdings", self.climb_holdings([root]), timeout=STEP_TIMEOUT * 4)
        await self.safe("Comptes des sociétés liées", self.read_linked_accounts(root), timeout=LINKED_STEP_TIMEOUT * 10)
        self.log_source_stats(started)
        self.set_progress(72)
        await self.complementary_checks(root)
        try:
            from .sanctions import log_screening, screen
            log_screening(self, root, await screen(self, root))
        except Exception as exc:  # le criblage ne doit jamais faire échouer l'investigation
            self.rollback()
            self.logline(f"Criblage des sanctions impossible ({type(exc).__name__}: {exc})", "error")
        await self.h2a_check(root)
        self.public_roles(root)
        await self.public_contracts(root)
        try:
            from .benchmark import benchmark_entity
            bench = await asyncio.wait_for(benchmark_entity(self.db, root), 90)
            if bench:
                self.logline(f"Comparaison sectorielle : {bench['echantillon']} société(s) comparable(s) (NAF {bench['naf']})")
        except Exception as exc:  # facultatif : ne bloque jamais l'investigation
            self.rollback()
            self.logline(f"Comparaison sectorielle impossible ({type(exc).__name__}: {exc})", "warning")
        name = clean((root.data.get("identite") or {}).get("nom_raison_sociale")) or root.label
        if name and not name.startswith(("SIREN ", "Entreprise non diffusible")):
            res = await self.safe("Marchés publics (BOAMP)", registry.boamp.attributions(name), timeout=60)
            if res:
                sid = self.record(res)
                root.data = {**root.data, "boamp": {**res.data, "source_id": sid}}
                if res.data["retenus"]:
                    self.logline(f"BOAMP : {res.data['retenus']} avis d'attribution au nom de « {name} »"
                                 + (f", dont {res.data['en_groupement']} avec plusieurs titulaires (lots ou groupement)" if res.data["en_groupement"] else ""))
                self.db.commit()

        await self.press_and_judicial(root)
        self.record_history()
        self.set_progress(85)

        flags = detect_red_flags(self.db, inv)
        self.logline(f"{len(flags)} signal(aux) d'alerte détecté(s)")
        self.set_progress(92)

        summary, engine = await summarize_investigation(self.db, inv)
        inv.summary, inv.summary_engine = summary, engine
        inv.status, inv.progress = "done", 100
        inv.finished_at = datetime.now(timezone.utc)
        self.logline("Investigation terminée")
        self.db.commit()


def _person_parts(dg: dict) -> tuple[str, str]:
    return normalize(dg.get("nom") or ""), (normalize(dg.get("prenoms") or "").split() or [""])[0]


def address_director_links(root_dirigeants: list[dict], neighbours: list[dict]) -> list[dict]:
    """Sociétés voisines (même adresse) qui partagent avec la cible un dirigeant (personne : nom, prénom et, quand il est
    publié des deux côtés, mois de naissance ; personne morale : SIREN), ou un dirigeant du même nom de famille.
    Les commissaires aux comptes sont ignorés : un même cabinet audite des centaines de sociétés."""
    def is_cac(dg):
        return "commissaire" in normalize(dg.get("qualite") or "")

    people = [(dg, *_person_parts(dg)) for dg in root_dirigeants
              if dg.get("type_dirigeant") == "personne physique" and dg.get("nom") and not is_cac(dg)]
    pms = {dg.get("siren") for dg in root_dirigeants if dg.get("type_dirigeant") == "personne morale" and dg.get("siren") and not is_cac(dg)}
    out = []
    for c in neighbours:
        same, family = [], []
        for dg in c.get("dirigeants") or []:
            if is_cac(dg):
                continue
            if dg.get("type_dirigeant") == "personne morale":
                if dg.get("siren") in pms:
                    same.append(dg.get("denomination") or dg.get("siren"))
                continue
            nom, prenom = _person_parts(dg)
            for rdg, rnom, rprenom in people:
                if not nom or nom != rnom:
                    continue
                b1, b2 = (rdg.get("date_de_naissance") or "")[:7], (dg.get("date_de_naissance") or "")[:7]
                if prenom == rprenom and (not b1 or not b2 or b1 == b2):
                    same.append(person_label(dg.get("nom"), dg.get("prenoms")))
                else:
                    family.append(person_label(dg.get("nom"), dg.get("prenoms")))
        if same or family:
            out.append({"siren": c.get("siren"), "nom": c.get("nom_complet"), "motif": "dirigeant_commun" if same else "meme_nom",
                        "personnes": sorted(set(same or family))[:6],
                        "activite_principale": c.get("activite_principale"), "etat_administratif": c.get("etat_administratif")})
    return sorted(out, key=lambda x: x["motif"] != "dirigeant_commun")


def _count(items) -> dict:
    out: dict = {}
    for i in items:
        out[i] = out.get(i, 0) + 1
    return out


RUNNING: set[str] = set()


_SLOTS: dict[int, asyncio.Semaphore] = {}


def _slots() -> asyncio.Semaphore:
    """Limite le nombre d'investigations simultanées (une seule par défaut, pour tenir dans 512 Mo)."""
    loop_id = id(asyncio.get_running_loop())
    if loop_id not in _SLOTS:
        _SLOTS[loop_id] = asyncio.Semaphore(max(1, get_settings().max_concurrent_investigations))
    return _SLOTS[loop_id]


async def run_investigation(investigation_id: str):
    RUNNING.add(investigation_id)
    try:
        slots = _slots()
        if slots.locked():
            with SessionLocal() as db:
                inv = db.get(Investigation, investigation_id)
                if inv:
                    inv.log = [*(inv.log or []), {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                                  "level": "info", "msg": "En file d'attente : une autre investigation est en cours"}]
                    db.commit()
        async with slots:
            if get_settings().worker_process:
                await _run_in_subprocess(investigation_id)
            else:
                await _run(investigation_id)
    finally:
        RUNNING.discard(investigation_id)
        gc.collect()


_PROCS: dict = {}


async def _run_in_subprocess(investigation_id: str):
    """Exécute l'investigation dans un processus fils. Annulation (bouton Arrêter) : SIGTERM au fils,
    qui conclut avec les données collectées. Fin anormale (ex. tué par manque de mémoire) : erreur claire,
    l'API n'est pas affectée."""
    import os
    import sys
    from pathlib import Path

    env = {**os.environ, "MALLOC_ARENA_MAX": "2",
           # le processus de l'API occupe ~100 Mo : le fils doit rester sous ~300 Mo sur une instance de 512 Mo
           "MEMORY_SOFT_LIMIT_MB": os.environ.get("WORKER_MEMORY_SOFT_LIMIT_MB", "300")}
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "app.worker", investigation_id, cwd=str(Path(__file__).resolve().parents[2]), env=env,
    )
    _PROCS[investigation_id] = proc
    try:
        try:
            code = await proc.wait()
        except asyncio.CancelledError:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 30)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            raise
    finally:
        _PROCS.pop(investigation_id, None)
    if code != 0:
        with SessionLocal() as db:
            inv = db.get(Investigation, investigation_id)
            if inv and inv.status in ("running", "pending"):
                last_mem = next((l.get("mem") for l in reversed(inv.log or []) if l.get("mem")), None)
                if code in (-9, 137):
                    msg = ("Investigation arrêtée par manque de mémoire"
                           + (f" (dernière mesure : {last_mem} Mo)" if last_mem else "")
                           + ". Le serveur reste disponible. Relancez-la avec une profondeur plus faible.")
                else:
                    msg = f"Le processus d'analyse s'est arrêté de façon inattendue (code {code}). Relancez l'investigation."
                inv.status, inv.error, inv.finished_at = "error", msg, datetime.now(timezone.utc)
                inv.log = [*(inv.log or []), {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                              "level": "error", "msg": msg}]
                db.commit()
        log.error("Processus de l'investigation %s terminé avec le code %s", investigation_id, code)


def finalize_partial(db: Session, inv: Investigation, reason: str) -> None:
    """Conclut une investigation arrêtée : red flags et synthèse (sans réseau) sur les données déjà collectées."""
    from .ai import build_context, deterministic_summary
    from .redflags import detect_red_flags

    now = datetime.now(timezone.utc)
    try:
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv.id, Entity.is_root.is_(True)))
        if root:
            detect_red_flags(db, inv)
            if root.kind == "person":
                from .person import build_profile
                root.data = {**(root.data or {}), "profil_personne": build_profile(db, inv, root)}
            inv.summary = deterministic_summary(build_context(db, inv)) + f"\n\nRésultats PARTIELS : {reason}."
            inv.summary_engine = "règles (résultats partiels)"
            inv.status = "done"
        else:
            inv.status, inv.error = "stopped", reason
    except Exception as exc:  # ne jamais laisser l'investigation bloquée « en cours »
        db.rollback()
        inv = db.get(Investigation, inv.id)
        inv.status, inv.error = "stopped", f"{reason} ({exc})"
    inv.finished_at = now
    inv.log = [*(inv.log or []), {"t": now.isoformat(timespec="seconds"), "level": "warning", "msg": reason}]
    db.commit()


async def _run(investigation_id: str):
    with SessionLocal() as db:
        inv = db.get(Investigation, investigation_id)
        if not inv:
            return
        investigator = Investigator(db, inv)
        try:
            await investigator.run()
        except asyncio.CancelledError:
            db.rollback()
            inv = db.get(Investigation, investigation_id)
            finalize_partial(db, inv, "Investigation arrêtée par l'utilisateur")
        except Exception as exc:
            db.rollback()
            inv = db.get(Investigation, investigation_id)
            inv.status = "error"
            inv.error = str(exc)
            inv.log = [*(inv.log or []), {"t": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                          "level": "error", "msg": f"Échec : {exc}"}]
            log.error("Investigation %s en erreur : %s", investigation_id, traceback.format_exc())
            db.commit()


def launch(investigation_id: str):
    """Lance l'investigation en tâche de fond dans la boucle d'événements courante."""
    task = asyncio.create_task(run_investigation(investigation_id))
    _TASKS.add(task)
    _BY_ID[investigation_id] = task
    task.add_done_callback(_TASKS.discard)
    task.add_done_callback(lambda _t: _BY_ID.pop(investigation_id, None))


async def stop(db: Session, inv: Investigation) -> None:
    """Arrête une investigation : annule sa tâche (les données collectées sont conservées)."""
    task = _BY_ID.get(inv.id)
    if task and not task.done():
        task.cancel()
        try:
            await asyncio.wait_for(asyncio.shield(task), 15)
        except (asyncio.CancelledError, asyncio.TimeoutError, Exception):
            pass
        db.expire_all()
        return
    if inv.status in ("running", "pending"):  # tâche perdue : on clôt directement
        finalize_partial(db, inv, "Investigation arrêtée par l'utilisateur")


_BY_ID: dict[str, asyncio.Task] = {}


_TASKS: set = set()
STALE_AFTER = 300  # secondes sans battement de cœur => tâche considérée comme perdue


def current_version() -> str | None:
    """Commit déployé (variable fournie par Render), pour distinguer déploiement et plantage."""
    import os

    return os.environ.get("RENDER_GIT_COMMIT") or os.environ.get("APP_VERSION")


def rss_mb() -> int | None:
    """Mémoire résidente du processus (Linux), en Mo."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        return None
    return None


def resume_interrupted() -> list[str]:
    """Au démarrage du serveur : toute investigation restée « en cours » a été interrompue (redémarrage,
    manque de mémoire, déploiement, mise en veille). Elle est passée en erreur, SANS relance automatique,
    pour éviter une boucle de plantages ; l'utilisateur peut la relancer (le cache HTTP accélère la reprise)."""
    with SessionLocal() as db:
        stuck = db.scalars(select(Investigation).where(Investigation.status.in_(("running", "pending")))).all()
        now = datetime.now(timezone.utc)
        version = current_version()
        relaunch = []
        for inv in stuck:
            started = any("Démarrage" in (l.get("msg") or "") for l in (inv.log or []))
            if inv.status == "pending" and not started:
                # Elle attendait son tour : elle n'est pour rien dans l'arrêt du serveur, on la relance
                inv.log = [*(inv.log or []), {"t": now.isoformat(timespec="seconds"), "level": "warning",
                                              "msg": "Serveur redémarré pendant l'attente : relance automatique"}]
                relaunch.append(inv.id)
                continue
            inv.status = "error"
            started = (inv.options or {}).get("_version")
            if version and started and started != version:
                inv.error = ("Investigation interrompue par le déploiement d'une nouvelle version de l'application "
                             f"({started[:7]} → {version[:7]}). Relancez-la.")
            else:
                last_mem = next((l.get("mem") for l in reversed(inv.log or []) if l.get("mem")), None)
                inv.error = ("Investigation interrompue par un redémarrage du serveur, probablement par manque de mémoire"
                             + (f" (dernière mesure : {last_mem} Mo)" if last_mem else "")
                             + ". Relancez-la, éventuellement avec une profondeur plus faible.")
            inv.finished_at = now
            inv.log = [*(inv.log or []), {"t": now.isoformat(timespec="seconds"), "level": "error", "msg": inv.error}]
        db.commit()
        if stuck:
            log.warning("%d investigation(s) interrompue(s) au démarrage, %d relancée(s)", len(stuck), len(relaunch))
    return relaunch


def mark_if_stale(db: Session, inv: Investigation) -> None:
    """Filet de sécurité : une investigation « en cours » sans tâche active ni progression récente passe en erreur."""
    if inv.status not in ("running", "pending") or inv.id in RUNNING:
        return
    updated = inv.updated_at if inv.updated_at.tzinfo else inv.updated_at.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - updated).total_seconds() < STALE_AFTER:
        return
    now = datetime.now(timezone.utc)
    inv.status = "error"
    inv.error = "Investigation interrompue (tâche perdue). Relancez-la, éventuellement avec une profondeur plus faible."
    inv.finished_at = now
    inv.log = [*(inv.log or []), {"t": now.isoformat(timespec="seconds"), "level": "error", "msg": inv.error}]
    db.commit()


async def read_one_document(inv_id: str, doc_id: str) -> None:
    """Lecture à la demande d'un acte ou de comptes INPI (bouton « Lire » de l'onglet Documents),
    sans budget de temps global : seule la limite de pages par document s'applique."""
    db = SessionLocal()
    try:
        inv = db.get(Investigation, inv_id)
        row = db.get(Document, doc_id)
        if not inv or not row or row.investigation_id != inv_id:
            return
        ent = db.get(Entity, row.entity_id) if row.entity_id else None
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        if not ent or not root:
            return
        inv_ = Investigator(db, inv)
        inv_.ocr_deadline = time.monotonic() + 3600
        prev = (root.data or {}).get("lecture_actes") or {}
        for b in prev.get("societes") or []:
            inv_.lectures[b.get("siren") or b.get("entity_id")] = b
        doc = {**(row.data or {}), "url": row.url, "kind": row.kind, "title": row.title}
        b = inv_.lecture_bucket(ent)
        for k in ("documents", "operations", "a_verifier", "passages_a_verifier"):  # relecture : remplace l'ancienne
            b[k] = [x for x in b.get(k) or [] if x.get("document_id") != row.id]
        b["non_lus"] = [x for x in b.get("non_lus") or [] if x.get("document_id") != row.id]
        try:
            reading, sid = await inv_.read_pdf_url(ent, doc)
            inv_.add_reading(ent, doc, reading, sid)
            inv_.entities = {e.key: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
            await inv_.link_acts(ent)
            inv_.logline(f"Lecture à la demande de « {row.title[:60]} » : {len(reading['operations'])} opération(s) lue(s), "
                         f"{len(reading['a_verifier'])} mention(s) à vérifier à la main")
        except Exception as exc:
            inv_.checkpoint()  # session remise en état si la base a coupé la connexion
            row.data = {**(row.data or {}), "lecture": {"erreur": f"{type(exc).__name__}: {exc}"[:300]}}
        inv_.store_lectures(root)
        db.commit()
    finally:
        db.close()
