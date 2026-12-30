"""Moteur d'investigation en cascade.

Parcours en largeur à partir d'une entreprise racine :
  entreprise -> dirigeants (personnes physiques et morales)
  personne   -> autres mandats (recherche par nom + prénom + mois de naissance)
  dirigeant personne morale -> société liée (holding / associée)
  siège      -> sociétés domiciliées à la même adresse
avec profondeur configurable, plafond d'entités, déduplication par clé et
traçabilité de chaque fait vers la SourceRecord qui l'a produit."""
import asyncio
import re
import gc
import logging
import time
from collections import Counter, deque
from datetime import date, datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..connectors import registry
from ..connectors.base import ConnectorNotConfigured, ConnectorResult
from ..connectors.bodacc import to_date
from ..db import SessionLocal
from ..models import (
    Document, Entity, Event, Financial, Investigation, InvestigationCheckpoint, RedFlag, Relation, SourceRecord,
)
from .ahead import Ahead
from .http import HttpError
from .normalize import (
    TRANCHES_EFFECTIFS, address_signature, clean, is_masked, to_float, company_key, officer_company_key, valid_siren, parse_bodacc_person, person_key, person_label, split_prenoms,
    mandate_profile,
)
from . import press_search, sources
from .act_reading import ActReading, ActsUnread, GiveWay
from .resume import AGAIN, Resumable, clear
from .tx import Transactions
from .press_search import PressTarget
from .qualify import homonym_risk, normalize

log = logging.getLogger(__name__)

LINKED_BODACC_FAMILIES = ("collective", "radiation", "conciliation", "retablissement_professionnel")
STEP_TIMEOUT = 90          # délai maximal d'un appel de connecteur (nouvelles tentatives comprises)
MEMORY_SOFT_LIMIT_MB = int(__import__("os").environ.get("MEMORY_SOFT_LIMIT_MB", "380"))  # instance de 512 Mo
LINKED_STEP_TIMEOUT = 30   # délai par source pour les sociétés et personnes liées
RETRY_PAUSE = 20           # secondes laissées à une source avant de redemander les sociétés qu'elle n'a pas servies
REFUSED_MAX = 1000         # entités écartées par le plafond dont la clé est retenue pour les compter
# La concurrence est réglée par CONCURRENCY (2 par défaut, adapté à 512 Mo de RAM).

DEFAULT_OPTIONS = {
    "expand_persons": True,
    "expand_pm": True,
    "shared_address": True,
    "press": True,
    "judicial": True,
    "offshore": True,
    "bodacc_linked": True,  # BODACC aussi pour les sociétés liées (procédures collectives)
}


class Investigator(Transactions, Resumable, ActReading):
    def __init__(self, db: Session, inv: Investigation):
        self.db = db
        self.inv = inv
        self.settings = get_settings()
        self.options = {**DEFAULT_OPTIONS, **(inv.options or {})}
        self.max_depth = min(inv.depth, self.settings.max_depth)
        self.max_entities = min(self.options.get("max_entities") or self.settings.max_entities, self.settings.max_entities_limit)
        self.entities: dict[str, Entity] = {}
        self.refused: set[str] = set()  # sociétés et personnes repérées mais écartées par le plafond d'entités
        self.queue: deque[tuple[str, int]] = deque()
        self.seen_persons: set[str] = set()
        self.failed: set[str] = set()  # libellés des étapes en échec (source indisponible, délai dépassé)
        self.batch = max(2, self.settings.concurrency * 2)
        # Statistiques par source et disjoncteur : une source qui échoue 3 fois de suite est
        # écartée pour le reste de la cascade au lieu de faire attendre le délai maximal à chaque société.
        self.source_stats: dict[str, dict] = {}
        self.source_failures: dict[str, int] = {}
        self.source_disabled: set[str] = set()
        self.init_reading()
        # Historique : annonces BODACC réduites aux champs comparés, par SIREN, avec l'étendue de la lecture
        self.history_bodacc: dict[str, tuple[list[dict], str]] = {}
        self.ahead = Ahead()
        self.init_resume()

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

    def full(self) -> bool:
        return len(self.entities) >= self.max_entities

    def truncation(self) -> dict | None:
        """Ce que le plafond d'entités a laissé de côté, pour ne jamais présenter une collecte tronquée comme complète."""
        if not self.full():
            return None
        waiting = {s for s, _ in self.queue if not self.is_expanded(s)}
        if not self.refused and not waiting:
            return None
        companies = sum(1 for k in self.refused if not k.startswith("person:"))
        return {"plafond": self.max_entities, "maximum": self.settings.max_entities_limit, "societes_ecartees": companies,
                "personnes_ecartees": len(self.refused) - companies, "au_moins": len(self.refused) >= REFUSED_MAX,
                "societes_non_analysees": len(waiting)}

    def note_truncation(self, root: Entity):
        data = {k: v for k, v in (root.data or {}).items() if k != "collecte_tronquee"}
        cut = self.truncation()
        root.data = {**data, "collecte_tronquee": cut} if cut else data

    def upsert_entity(self, kind: str, key: str, label: str, depth: int, source_id: str | None, **fields) -> tuple[Entity, bool]:
        ent = self.entities.get(key)
        created = False
        if ent is None:
            if self.full():
                if len(self.refused) < REFUSED_MAX:
                    self.refused.add(key)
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
            self.failed.add(label)  # non demandée : la donnée manque, elle n'est pas « introuvable »
            return None
        st = self.source_stats.setdefault(src, {"n": 0, "err": 0, "s": 0.0})
        t0 = time.monotonic()
        ok = False
        try:
            self.checkpoint()  # aucune transaction ouverte pendant l'appel
            res = await asyncio.wait_for(coro, timeout)
            ok = True
            self.failed.discard(label)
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
                                 "cascade", "warning")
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
        if not valid_siren(siren):  # point de reprise ou lien d'une ancienne version
            return {}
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
        if known := self.entities.get(company_key(siren)):  # obtenue après un premier échec
            known.data = {k: v for k, v in (known.data or {}).items() if k not in ("collecte_incomplete", "introuvable")}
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
            if dg.get("type_dirigeant") == "personne morale" and (ident := officer_company_key(dg)):
                key, pm_siren = ident
                other, created = self.upsert_entity("company", key, dg.get("denomination") or pm_siren, depth + 1, sid, siren=pm_siren)
                is_auditor = "commissaire" in normalize(dg.get("qualite"))
                if other:
                    self.add_relation(other, ent, "commissaire_aux_comptes" if is_auditor else "dirigeant_pm",
                                      dg.get("qualite") or "", sid)
                    if created and pm_siren and not is_auditor and self.options["expand_pm"] and depth + 1 <= self.max_depth:
                        self.queue.append((pm_siren, depth + 1))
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
        self.inv.updated_at = datetime.now(timezone.utc)
        self.save_state()  # dans la même transaction que la société : elle est enregistrée et rayée de la file, ou ni l'un ni l'autre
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
            self.remember_bodacc(ent.siren, [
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
        self.save_state()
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
            elif ident := officer_company_key(dg):
                key, pm_siren = ident
                other, created = self.upsert_entity("company", key, dg.get("denomination") or pm_siren, 1, sid, siren=pm_siren)
                if other:
                    self.add_relation(other, root, "dirigeant_pm", (dg.get("qualite") or "") + " – selon RNE", sid)
                    if created and pm_siren and self.options["expand_pm"] and self.max_depth >= 1:
                        self.queue.append((pm_siren, 1))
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
                known = set(self.db.scalars(select(Document.url).where(Document.investigation_id == self.inv.id)))
                for doc in res.data["documents"]:
                    if doc["url"] in known:  # déjà listé avant une coupure
                        continue
                    self.db.add(Document(
                        investigation_id=self.inv.id, entity_id=root.id, kind=doc["kind"], title=doc["title"][:500],
                        url=doc["url"], date=to_date(doc.get("date") or doc.get("date_cloture")), publisher="INPI – RNE",
                        qualification="information", homonym_risk="faible", data=doc, source_id=sid,
                    ))
                self.store_accounts(root, res.data, sid)
                self.db.flush()
                # Texte des comptes seulement : ce qui est numérisé est lu plus tard, avec les actes (read_everything)
                self.ocr_later = True
                await self.safe("INPI RNE – analyse des comptes déposés", self.audit_account_pdfs(root, res.data["documents"]),
                                timeout=STEP_TIMEOUT * 4)
        else:
            msg = "INPI RNE non configuré : actes et comptes PDF non listés (compte gratuit requis)"
            if (root.data.get("identite") or {}).get("non_diffusible"):
                msg += ". Pour une entreprise non diffusible, le RNE permettrait aussi de récupérer la composition avec dates de naissance"
            self.logline(msg, "warning")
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

    async def cascade(self) -> float:
        """Parcours en largeur : mandats des personnes, puis sociétés liées, niveau par niveau."""
        level = self.level  # 0, ou le niveau atteint avant une coupure
        started = time.monotonic()
        span = 40 / (self.max_depth + 1)  # part de la barre de progression par niveau
        sem = asyncio.Semaphore(self.settings.concurrency)

        async def limited(coro):
            async with sem:
                return await coro

        while level <= self.max_depth:
            base = 30 + span * level
            self.level = level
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
                    self.checkpoint()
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
            self.in_progress = list(next_items)  # toujours à faire si l'exécution est coupée pendant ce niveau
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
                return s_, d_, await self.fetch_company(s_, d_)

            self.checkpoint()  # les liens viennent d'être relus : aucune transaction ouverte pendant les collectes
            # File glissante : une société lente ne bloque plus les autres
            pending = [asyncio.ensure_future(limited(develop(s_, d_))) for s_, d_ in next_items]
            try:
                for fut in asyncio.as_completed(pending):
                    out = await fut
                    if out is None:
                        continue
                    s_, d_, pre = out
                    await self.replay(lambda: self.process_company(s_, d_, prefetched=pre))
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
            else:
                await self.retry_missing(level + 1)
            self.in_progress = []
            self.level = level + 1
            self.save_state()
            self.logline(f"Niveau {level + 1} traité : {len(self.entities)} entités au total")
            self.set_progress(int(30 + span * (level + 1)))
            if not next_items and not self.queue and not any(e.kind == "person" and not e.expanded and e.depth == level + 1 for e in self.entities.values()):
                break
            level += 1
            if self.full():
                cut = self.truncation() or {}
                self.logline(f"Plafond de {self.max_entities} entités atteint : cascade arrêtée"
                             + (f", {'au moins ' if cut['au_moins'] else ''}{cut['societes_ecartees']} société(s) et {cut['personnes_ecartees']} personne(s) "
                                f"repérées mais écartées, {cut['societes_non_analysees']} société(s) non analysée(s)" if cut else ""), "warning")
                break
        return started

    async def retry_missing(self, depth: int):
        """Redemande une fois les sociétés de ce niveau que l'Annuaire n'a pas servies (lenteur ou panne passagère). Elles
        n'ont encore ni identité, ni dirigeants, ni annonces : sans cela, leur branche entière manquerait au réseau."""
        lost = [e for e in self.entities.values() if e.kind == "company" and e.depth == depth and valid_siren(e.siren)
                and (e.data or {}).get("collecte_incomplete")]
        if not lost:
            return
        self.logline(f"Annuaire : {len(lost)} société(s) non obtenue(s), nouvel essai dans {RETRY_PAUSE} s", "warning")
        self.checkpoint()
        await asyncio.sleep(RETRY_PAUSE)
        self.source_disabled.clear()  # une source encore en panne sera de nouveau écartée après trois échecs
        self.source_failures.clear()
        got = 0
        for ent in lost:
            if self.memory_tight() or "Annuaire" in self.source_disabled:
                break
            siren = ent.siren
            pre = await self.fetch_company(siren, depth)
            if pre.get("annuaire"):
                await self.replay(lambda: self.process_company(siren, depth, prefetched=pre))
                got += 1
        self.logline(f"Annuaire : {got}/{len(lost)} société(s) récupérée(s) au second essai"
                     + (", les autres restent signalées comme incomplètes" if got < len(lost) else ""), "info" if got == len(lost) else "warning")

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
                if fetched >= cap or self.memory_tight() or self.full():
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
        from .doc_cache import deposit

        report = []
        if not registry.inpi.is_configured():
            self.logline("Participations : identifiants INPI non configurés, comptes déposés non lus "
                         "(INPI_USERNAME et INPI_PASSWORD, compte gratuit sur data.inpi.fr)", "warning")
            return [{"statut": "inpi_non_configure"}]
        for ent in companies[:max_companies]:
            item = {"entity_id": ent.id, "siren": ent.siren, "societe": ent.label}
            report.append(item)
            res = await self.safe(f"INPI documents {ent.siren}", registry.inpi.attachments(ent.siren), timeout=STEP_TIMEOUT)
            if not res:
                item["statut"] = "indisponible"
                continue
            sid = self.record(res)
            self.store_accounts(ent, res.data, sid)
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
            try:
                self.checkpoint()
                async with deposit(doc["url"], accounts=True) as dep:
                    result = await asyncio.to_thread(extract_pdf_isolated, dep.path)
                    result = await self.ocr_if_scanned(ent, doc, dep, result)
            except Exception as exc:
                item["statut"] = "illisible"
                self.logline(f"Participations {ent.label} : comptes illisibles ({type(exc).__name__})", "warning")
                continue
            psid = self.record(ConnectorResult(
                connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)", url=doc["url"],
                public_url=f"https://data.inpi.fr/entreprises/{ent.siren}", status_code=200, sha256=dep.sha256, data=None,
                fetched_at=dep.fetched_at, payload={"date_cloture": doc.get("date_cloture"), "participations": result.get("participations")}))
            if not result.get("texte_exploitable"):
                item["statut"] = "a_lire" if result.get("ocr_a_faire") else "scanne"  # document numérisé : texte non lisible sans OCR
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
        from .person import birth_label, build_profile

        p = self.options.get("person") or {}
        nom, prenoms = (p.get("nom") or "").strip(), (p.get("prenoms") or "").strip()
        birth = (p.get("date_naissance") or "").strip()[:7] or None
        if not nom:
            raise RuntimeError("Nom de la personne manquant")
        label = person_label(nom, prenoms)
        root, _ = self.upsert_entity("person", person_key(nom, prenoms, birth), label, 0, None, is_root=True)
        if not self.resumed:
            root.data = {"nom": nom.upper(), "prenoms": prenoms, "date_de_naissance": birth, "origine": "Recherche par nom"}
            root.expanded = True
            self.inv.title = label + (f", né(e) en {birth_label(birth)}" if birth else " (date de naissance non précisée)")
            self.db.commit()
            if not birth:
                self.logline("Date de naissance non précisée : risque d'homonymie élevé, les mandats de personnes "
                             "différentes portant le même nom peuvent être mélangés", "warning")
        self.seen_persons.add(root.key)

        await self.step("mandats", "Mandats au registre national", lambda: self.person_mandates(root, nom, prenoms, birth), 15, required=True)
        await self.step("mandats_bodacc", "Mandats publiés au BODACC", lambda: self.person_past_mandates(root, nom, prenoms), 30)
        await self.step("cascade", "Cascade", self.run_cascade, 72)

        async def participations():
            """Filiales et participations citées dans les comptes déposés de ses sociétés."""
            own = self.own_companies(root)
            await self.safe("Remontée des holdings", self.climb_holdings(own), timeout=STEP_TIMEOUT * 4)
            report = await self.scan_participations(own)
            root.data = {**root.data, "participations": report}
            await self.safe("Comptes des sociétés liées", self.read_linked_accounts(root), timeout=LINKED_STEP_TIMEOUT * 10)

        async def acts():
            own = self.own_companies(root)
            complete = await self.read_all(own)
            report = list((root.data or {}).get("participations") or [])
            waiting = [e for e in own if any(p.get("entity_id") == e.id and p.get("statut") == "a_lire" for p in report)]
            if waiting:  # comptes numérisés laissés de côté pour les premiers résultats
                done = {p["entity_id"]: p for p in await self.scan_participations(waiting, len(waiting))}
                root.data = {**root.data, "participations": [done.get(p.get("entity_id"), p) for p in report]}
                for ent in waiting:
                    await self.link_acts(ent)
            return complete

        def profile():
            return {"profil_personne": build_profile(self.db, self.inv, root)}

        self.ocr_later = True
        await self.step("participations", "Comptes de ses sociétés", participations)
        await self.public_life(root)
        await self.screening(root)
        await self.step("presse", "Presse", lambda: self.press_and_judicial(root))
        await self.read_everything(root, acts, self.own_companies(root), profile)
        await self.conclude(root, profile)

    def own_companies(self, root: Entity) -> list[Entity]:
        """Sociétés de la personne (mandats confirmés), les holdings en activité d'abord."""
        confirmed = self.confirmed_mandates(root)
        own = [e for e in self.entities.values() if e.id in confirmed]
        own.sort(key=lambda e: (((e.data or {}).get("identite") or {}).get("etat_administratif") == "C",
                                not str(((e.data or {}).get("identite") or {}).get("activite_principale") or "").startswith(("64", "70.10"))))
        return own

    def confirmed_mandates(self, root: Entity) -> set[str]:
        """Sociétés dont le registre confirme le mandat (par opposition aux seules mentions du BODACC)."""
        return set(self.db.scalars(select(Relation.target_id).where(
            Relation.investigation_id == self.inv.id, Relation.source_id == root.id, Relation.kind == "dirigeant")))

    async def person_mandates(self, root: Entity, nom: str, prenoms: str, birth: str | None):
        """Mandats au Registre national des entreprises (dirigeants repris par l'Annuaire)."""
        from .person import birth_label, identities, same_person_name

        label = root.label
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

    async def person_past_mandates(self, root: Entity, nom: str, prenoms: str):
        """Mandats passés publiés au BODACC (compositions depuis 2008)."""
        inv, label = self.inv, root.label
        ids = self.confirmed_mandates(root)
        confirmed = {e.siren for e in self.entities.values() if e.id in ids}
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

    # ------------------------------------------------------------------ orchestration
    async def run(self):
        from .sanctions import amf_listings

        inv = self.inv
        inv.status, inv.error, inv.finished_at = "running", None, None
        self.active = True
        if self.restore():
            sources.track(self.health)
            self.logline(f"Reprise de l'investigation : {len(self.entities)} entité(s) et {len(self.done_steps)} étape(s) déjà enregistrées", "warning")
        else:
            inv.progress, inv.log, inv.sources_state = 1, [], {}
            inv.risk_score = inv.risk_detail = None
            self.health = sources.Health()
            sources.track(self.health)
            for model in (RedFlag, Document, Event, Financial, Relation, Entity, SourceRecord, InvestigationCheckpoint):
                self.db.execute(delete(model).where(model.investigation_id == inv.id))
            self.db.commit()
            self.logline(f"Démarrage de l'investigation « {inv.query} » (profondeur {self.max_depth})")
        # Listes officielles longues à obtenir et indépendantes de la cible : demandées dès le départ, lues en fin de parcours
        if "sanctions" not in self.done_steps:
            self.ahead.start("amf", amf_listings)
        if "h2a" not in self.done_steps:
            self.ahead.start("h2a", registry.h2a.decisions)
        try:
            if self.options.get("mode") == "person":
                await self.run_person()
            else:
                await self.run_company()
        finally:
            await self.ahead.close()

    async def run_company(self):
        await self.step("identite", "Identité de l'entreprise", self.identify, 15, required=True)
        root = self.entities[company_key(self.inv.root_siren)]
        await self.step("registres", "Registres INSEE et INPI", lambda: self.optional_registries(root), 25)
        if self.options["shared_address"]:
            await self.step("adresses", "Adresses partagées", lambda: self.shared_address(root), 30)
        await self.step("cascade", "Cascade", self.run_cascade)

        await self.step("holdings", "Remontée des holdings",
                        lambda: self.safe("Remontée des holdings", self.climb_holdings([root]), timeout=STEP_TIMEOUT * 4))
        await self.step("comptes_lies", "Comptes des sociétés liées",
                        lambda: self.safe("Comptes des sociétés liées", self.read_linked_accounts(root), timeout=LINKED_STEP_TIMEOUT * 10), 72)
        await self.public_life(root)
        await self.step("secteur", "Comparaison sectorielle", lambda: self.sector_comparison(root))
        await self.step("boamp", "Marchés publics (BOAMP)", lambda: self.boamp_notices(root))
        await self.screening(root)
        await self.step("presse", "Presse et justice", lambda: self.press_and_judicial(root))

        async def acts():
            complete = await self.read_all([root])
            comptes = [d.data for d in self.db.scalars(select(Document).where(Document.entity_id == root.id, Document.kind == "comptes"))]
            await self.audit_account_pdfs(root, comptes)
            await self.link_acts(root)  # les comptes citent aussi des filiales et des mandats
            return await self.read_linked_acts(root) and complete

        await self.read_everything(root, acts, [root])
        await self.conclude(root)

    # ------------------------------------------------------------------ lecture des actes, après les premiers résultats
    async def read_everything(self, root: Entity, acts, holders: list[Entity], extra=None):
        """Publie les premiers résultats, lit tous les actes sans limite de temps, puis complète l'investigation avec ce qu'ils
        ont révélé : sociétés et personnes nouvelles suivies, contrôlées et criblées comme les autres."""
        self.ocr_later = False
        if not registry.inpi.is_configured():
            return

        async def read():
            try:
                complete = await acts()
            except (GiveWay, asyncio.CancelledError):  # pause ou arrêt : les dernières lectures restent visibles
                if self.unsaved:
                    try:
                        self.keep_lectures()
                    except SQLAlchemyError:
                        log.exception("Dernières lectures non enregistrées")
                raise
            self.store_lectures(root)
            if not complete:
                self.causes["Lecture des actes"] = why = self.unread_reason()
                raise ActsUnread(f"{why}. « Reprendre » ne redemandera que ceux-là")

        if "actes" not in self.done_steps:
            # Reprise d'une lecture incomplète : ce qu'elle va révéler doit être suivi à son tour
            self.done_steps = [k for k in self.done_steps if not k.endswith(AGAIN)]
            await self.step("premiers_resultats", "Premiers résultats", lambda: self.publish(root, extra))
            self.save_progress()
            await self.step("actes", "Lecture des actes", read)
        self.suffix = AGAIN
        try:
            await self.follow_acts(root, holders)
        finally:
            self.suffix = ""

    async def publish(self, root: Entity, extra=None):
        """Signaux, score et synthèse (par règles, sans IA) d'après ce qui est déjà collecté : consultables pendant la lecture."""
        from .ai import build_context, deterministic_summary
        from .redflags import detect_red_flags

        if self.resumed or self.replayed:
            self.remove_duplicates()
        self.inv.sources_state = {k: dict(v) for k, v in self.health.state.items()}
        detect_red_flags(self.db, self.inv)
        self.note_truncation(root)
        if extra:
            root.data = {**root.data, **extra()}
        self.inv.summary = (deterministic_summary(build_context(self.db, self.inv))
                            + "\n\nRésultats PROVISOIRES : la lecture des actes déposés se poursuit et peut les compléter.")
        self.inv.summary_engine = "règles (résultats provisoires)"
        self.open_results(root, len(self.entities))
        self.logline("Premiers résultats consultables. La lecture des actes se poursuit, sans limite de temps")
        self.set_progress(80)

    async def follow_acts(self, root: Entity, holders: list[Entity]):
        async def cascade():
            self.level = 0
            await self.run_cascade()

        async def linked():
            await self.safe("Remontée des holdings", self.climb_holdings(holders), timeout=STEP_TIMEOUT * 4)
            await self.develop_found()
            await self.safe("Comptes des sociétés liées", self.read_linked_accounts(root), timeout=LINKED_STEP_TIMEOUT * 10)

        if self.new_entities():
            await self.step("cascade", "Sociétés et personnes révélées par les actes", cascade)
            await self.step("holdings", "Sociétés révélées par les actes", linked)
            await self.public_life(root)
            await self.screening(root)
        else:
            await self.step("h2a", "Sanctions H2A", lambda: self.h2a_check(root))  # commissaires aux comptes lus dans les comptes numérisés
        await self.step("recoupements", "Recoupement des actes", lambda: self.cross_acts(root))

    async def identify(self):
        inv = self.inv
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

    async def run_cascade(self):
        self.log_source_stats(await self.cascade())

    async def public_life(self, root: Entity):
        """Interdictions de gérer, élus et représentants d'intérêts, puis marchés publics (rapprochés des élus)."""
        await self.step("interdictions", "Interdictions de gérer (BODACC)", lambda: self.complementary_checks(root))
        await self.step("elus", "Élus et représentants d'intérêts", lambda: self.public_roles(root))
        await self.step("marches", "Marchés publics", lambda: self.public_contracts(root))

    async def screening(self, root: Entity):
        """Sanctions (AMF, gels, UE, H2A), en dernier : les listes demandées au départ ont eu le temps d'arriver."""
        from .sanctions import log_screening, screen

        async def sanctions():
            log_screening(self, root, await screen(self, root))

        await self.step("sanctions", "Criblage des sanctions", sanctions)
        await self.step("h2a", "Sanctions H2A", lambda: self.h2a_check(root))
        if self.options["offshore"]:
            await self.step("offshore", "Offshore Leaks (ICIJ)", lambda: self.offshore_check(root))

    async def offshore_check(self, root: Entity):
        from . import offshore

        offshore.log_result(self, await offshore.screen(self, root))

    async def sector_comparison(self, root: Entity):
        from .benchmark import benchmark_entity

        try:
            bench = await asyncio.wait_for(benchmark_entity(self.db, root), 90)
        except (HttpError, asyncio.TimeoutError) as exc:  # facultatif
            self.logline(f"Comparaison sectorielle impossible ({type(exc).__name__}: {exc})", "warning")
            return
        if bench:
            self.logline(f"Comparaison sectorielle : {bench['echantillon']} société(s) comparable(s) (NAF {bench['naf']})")

    async def boamp_notices(self, root: Entity):
        name = clean((root.data.get("identite") or {}).get("nom_raison_sociale")) or root.label
        if not name or name.startswith(("SIREN ", "Entreprise non diffusible")):
            return
        res = await self.safe("Marchés publics (BOAMP)", registry.boamp.attributions(name), timeout=60)
        if res:
            sid = self.record(res)
            root.data = {**root.data, "boamp": {**res.data, "source_id": sid}}
            if res.data["retenus"]:
                self.logline(f"BOAMP : {res.data['retenus']} avis d'attribution au nom de « {name} »"
                             + (f", dont {res.data['en_groupement']} avec plusieurs titulaires (lots ou groupement)" if res.data["en_groupement"] else ""))

    async def conclude(self, root: Entity, extra=None):
        """Historique, signaux, score et synthèse, puis effacement du point de reprise."""
        from .ai import summarize_investigation
        from .redflags import detect_red_flags

        inv = self.inv
        if self.resumed or self.replayed or "actes" in self.done_steps:  # certaines étapes ont été refaites
            self.remove_duplicates()
        await self.step("historique", "Historique des changements", self.record_history, 85)
        down = [s["nom"] for s in sources.report(self.health.state) if s["statut"] == "indisponible"]
        copies = [f"{s['nom']} (copie du {s['copie_du']})" for s in sources.report(self.health.state) if s["statut"] == "copie"]
        if down or copies:
            self.logline("Mode dégradé : " + " ; ".join(x for x in (
                f"sans réponse : {', '.join(down)}" if down else "", f"copies antérieures : {', '.join(copies)}" if copies else "") if x), "warning")

        async def score():
            inv.sources_state = {k: dict(v) for k, v in self.health.state.items()}
            flags = detect_red_flags(self.db, inv)
            self.note_truncation(root)
            if extra:
                root.data = {**root.data, **extra()}
            return flags

        flags = await self.replay(score)
        self.logline(f"{len(flags)} signal(aux) d'alerte détecté(s), score de risque {inv.risk_score}/100"
                     + (" (incomplet)" if inv.risk_detail["incomplet"] else ""))
        self.set_progress(92)
        summary, engine = await summarize_investigation(self.db, inv)
        self.active = False

        def finish():
            inv.summary, inv.summary_engine = summary, engine
            inv.status, inv.progress = "done", 100
            inv.finished_at = datetime.now(timezone.utc)
            inv.lease_owner = inv.lease_until = None
            if self.broken:  # point de reprise conservé : « Reprendre » retente ces seules étapes
                inv.error = "Résultats incomplets, étape(s) en échec : " + ", ".join(
                    f"{b} ({self.causes[b]})" if b in self.causes else b for b in self.broken)
            else:
                clear(self.db, inv.id)

        self.write(finish)
        self.logline("Investigation terminée")
        self.update_neighbours()

    def update_neighbours(self):
        """Ce dossier peut révéler un lien dans un dossier plus ancien : ses règles inter-dossiers sont recalculées."""
        from .cross_rules import neighbours, refresh

        inv_id = self.inv.id
        try:
            with SessionLocal() as db:  # session à part : une erreur ici ne touche pas le dossier terminé
                n = refresh(db, neighbours(db, inv_id))
        except Exception:
            log.exception("Dossiers voisins de %s non actualisés", inv_id)
            return
        if n:
            self.logline(f"Liens entre dossiers : {n} dossier(s) antérieur(s) mis à jour")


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
