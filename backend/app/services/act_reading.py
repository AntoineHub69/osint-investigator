"""Lecture des actes et des comptes numérisés déposés à l'INPI, sans limite de temps ni de nombre.

La lecture vient après les premiers résultats : l'investigation est alors consultable, et le reste jusqu'au bout.
- Tous les actes de la cible, puis de chaque société reliée directement à elle, sont lus, les plus instructifs d'abord.
- Rien n'est perdu en cas de coupure : pages lues (doc_cache) et documents terminés (lecture_actes) sont en base.
- Rien ne bloque la suite : une page ou un téléchargement qui n'avance plus est abandonné et signalé (ocr, doc_cache).
- Une lecture longue cède la place (GiveWay) à une investigation qui attend ses premiers résultats, puis reprend."""
from __future__ import annotations

import asyncio
import copy
import gc
import json
import logging
import re
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from ..connectors import registry
from ..connectors.base import ConnectorResult
from ..connectors.bodacc import to_date
from ..db import SessionLocal
from ..models import Document, Entity, Investigation, InvestigationCheckpoint, Relation
from .http import HttpError, ResponseTooLarge
from .normalize import company_key, valid_siren
from .resume import READING, checkpoint_row

log = logging.getLogger(__name__)

LIST_TIMEOUT = 90          # liste des dépôts d'une société
RETRY_WAITS = (30, 300)    # attentes avant de redemander les documents que l'INPI n'a pas servis (secondes)
OUTAGE = 5                 # téléchargements manqués de suite : l'INPI est en panne, inutile d'essayer les suivants
TURN_EVERY = 30            # secondes entre deux examens de la file d'attente
SAVE_EVERY = 5             # pages lues entre deux enregistrements en base
PURGE_EVERY = 20           # documents lus entre deux purges du cache
PASSAGES_MAX = 2_000_000   # caractères d'extraits manuscrits conservés par investigation
NO_ANSWER = "INPI sans réponse"
LINKS = {"actionnaire": 0, "ancien_actionnaire": 0, "dirigeant_pm": 1, "participation": 2}   # liens suivis, par priorité


class GiveWay(BaseException):
    """La lecture cède la place et reprendra où elle en est. N'est pas une erreur : aucun « except Exception » ne la retient."""


class ActsUnread(RuntimeError):
    """Des actes n'ont pas pu être obtenus : l'étape reste à refaire."""


class ActReading:
    """Lecture des documents d'une investigation (complète Investigator)."""

    ACT_TYPES = re.compile(r"cession|apport|capital|statuts|proces[- ]verbal|\bpv\b|decision|transmission|"
                           r"fusion|souscri|actions?|parts?|nantissement|agrement|nomination|renouvel|mandat|changement de|demission|associes?|dissolution|liquidation|"
                           r"prorogation|poursuite d.activite", re.I)
    # Lus en premier : les actes qui disent qui détient la société
    ACT_FIRST = re.compile(r"cession|statuts|souscri|apport|capital|associes?", re.I)

    def init_reading(self):
        self.lectures: dict[str, dict] = {}    # résultats par société
        self.ocr_later = False                 # premiers résultats : les documents numérisés attendent
        self.unsaved = 0                       # documents lus depuis le dernier enregistrement complet
        self.passages_kept = 0
        self.current: dict | None = None       # document en cours, pour le suivi
        self.read_here = 0                     # documents lus par ce processus
        self.inpi_down = False
        self.turn_checked = 0.0

    # ------------------------------------------------------------------ suivi
    def ocr_ok(self) -> bool:
        from .ocr import ocr_available

        return bool(self.settings.ocr_enabled and ocr_available())

    def acts_progress(self) -> dict:
        buckets = self.lectures.values()
        return {"total": sum(b.get("actes_disponibles") or 0 for b in buckets),
                "lus": sum(1 for b in buckets for d in b["documents"] if d.get("kind") == "acte"),
                "non_lus": sum(len(b.get("non_lus") or []) for b in buckets), "societes": len(self.lectures)}

    def save_progress(self, progressed: bool = True):
        """Avancement affiché par l'interface, dans sa propre ligne : l'enregistrer ne réécrit pas les résultats."""
        if not self.active or (row := checkpoint_row(self.db, self.inv.id, READING)) is None:
            return

        def save():
            row.value = {**(row.value or {}), **self.acts_progress(), "en_cours": self.current,
                         "maj": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            if progressed:
                self.inv.attempts = 0  # une longue lecture qui avance ne compte pas comme un échec répété

        self.write(save)

    def keep_lectures(self):
        if (root := self.root_entity()) is None:
            return

        def keep():
            self.store_lectures(root)
            self.save_state()

        self.write(keep)
        self.unsaved = 0

    def give_way_if_needed(self):
        """Cède la place à une investigation plus pressée, ou à un processus neuf si la mémoire approche de la limite."""
        if not self.active or time.monotonic() - self.turn_checked < TURN_EVERY:
            return
        from .jobs import should_give_way

        self.turn_checked = time.monotonic()
        if should_give_way(self.inv.id, self.acts_progress()):
            self.logline("Lecture des actes en pause : une autre investigation passe d'abord", "info")
            raise GiveWay
        if self.settings.worker_process and self.read_here and self.memory_tight():
            raise GiveWay

    async def read_whole(self, ent: Entity, doc: dict, dep) -> dict:
        """Toutes les pages du document, puis leur analyse, avec suivi et enregistrement au fil de l'eau."""
        from .ocr import analyze_isolated, read_document_isolated

        if not self.ocr_ok():
            return await analyze_isolated(dep.path, ent.siren)
        saved = shown = -1

        async def progress(pages: int, total: int | None):
            nonlocal saved, shown
            if pages != shown:
                if pages - saved >= SAVE_EVERY and saved >= 0:
                    await asyncio.to_thread(dep.keep)
                    saved = pages
                saved, shown = max(saved, 0), pages
                self.current = {"titre": (doc.get("title") or "Document")[:120], "societe": ent.label, "page": pages, "pages": total}
                self.save_progress()
            self.give_way_if_needed()

        return await read_document_isolated(dep.path, ent.siren, on_progress=progress)

    # ------------------------------------------------------------------ un document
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
        for k in ("documents", "operations", "a_verifier", "passages_a_verifier"):  # relecture : remplace la précédente
            b[k] = [x for x in b.get(k) or [] if x.get("document_id") != row.id]
        b["documents"].append({**ref, **summary, "kind": doc.get("kind"), "faits": facts})
        b["operations"] += [{**o, **ref, "pdf": f"{pdf}#page={o['page']}"} for o in reading.get("operations") or []]
        b["a_verifier"] += [{**o, **ref, "pdf": f"{pdf}#page={o['page']}"} for o in reading.get("a_verifier") or []]
        passages = reading.get("passages_a_verifier") or []
        if self.passages_kept > PASSAGES_MAX:  # la page à ouvrir reste indiquée, sans ses extraits
            passages = [{k: v for k, v in p.items() if k not in ("passages", "zones_non_lues")} for p in passages]
        self.passages_kept += len(json.dumps(passages, ensure_ascii=False))
        b["passages_a_verifier"] += [{**p, **ref, "pdf": f"{pdf}#page={p['page']}"} for p in passages]
        self.unsaved += 1
        # Le résultat de toutes les lectures est réécrit en entier : de moins en moins souvent quand leur nombre augmente, sinon
        # une longue enquête écrirait des centaines de Mo. Après une coupure, les derniers sont repris du cache, sans OCR.
        if self.active and self.unsaved * 10 >= sum(len(x["documents"]) for x in self.lectures.values()):
            self.keep_lectures()

    async def read_pdf_url(self, ent: Entity, doc: dict) -> tuple[dict, str]:
        from .doc_cache import deposit

        siren = ent.siren
        self.checkpoint()  # téléchargement et OCR durent plusieurs minutes : aucune transaction ouverte pendant ce temps
        async with deposit(doc["url"]) as dep:
            reading = await self.read_whole(ent, doc, dep)
        reading["deja_lu"] = dep.cached
        reading.pop("_pages_sures", None)
        result = ConnectorResult(
            connector="inpi_rne", source_name="INPI – RNE (acte déposé, PDF)", url=doc["url"],
            public_url=f"https://data.inpi.fr/entreprises/{siren}", status_code=200, sha256=dep.sha256, data=None,
            fetched_at=dep.fetched_at, payload={"titre": doc.get("title"), "date": doc.get("date"), "taille_octets": dep.size,
                     **{k: reading.get(k) for k in ("pages_total", "pages_texte", "pages_ocr", "lignes_incertaines")}})
        return reading, self.write(lambda: self.record(result))

    async def ocr_if_scanned(self, ent: Entity, doc: dict, dep, result: dict) -> dict:
        """Comptes numérisés : OCR, puis analyse (CAC, participations…) sur les seules lignes sûres.
        Les mentions manuscrites ou incertaines vont dans la lecture « à vérifier à la main »."""
        from .accounts_audit import analyze_pdf_text
        from .doc_cache import fully_read
        from .ocr import analyze_isolated

        native = bool(result.get("texte_exploitable"))
        if not native and not fully_read(doc["url"]):
            if not self.ocr_ok():
                return result
            if self.ocr_later:
                return {**result, "ocr_a_faire": True}
        siren = ent.siren
        self.checkpoint()
        # Texte natif : pas d'OCR, seuls les faits (filiales, mandats déclarés, cautions) sont relevés
        try:
            reading = await analyze_isolated(dep.path, siren) if native else await self.read_whole(ent, doc, dep)
        except Exception as exc:
            if not native:
                raise
            # L'analyse du texte est déjà faite : seul le relevé complémentaire manque
            self.logline(f"Comptes de {ent.label} : relevé des faits impossible ({type(exc).__name__})", "warning")
            return result
        sure = reading.pop("_pages_sures", [])
        sid = self.record(ConnectorResult(
            connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)" if native else "INPI – RNE (comptes déposés, PDF lu par OCR)", url=doc["url"],
            public_url=f"https://data.inpi.fr/entreprises/{ent.siren}", status_code=200, sha256=dep.sha256, data=None,
            fetched_at=dep.fetched_at, payload={"date_cloture": doc.get("date_cloture"), **{k: reading.get(k) for k in ("pages_total", "pages_ocr", "lignes_incertaines")}}))
        self.add_reading(ent, doc, reading, sid)
        if native:
            return result
        analysis = analyze_pdf_text(sure)
        return {**result, **analysis, "pages_total": result.get("pages_total"), "lecture_ocr": True,
                "texte_exploitable": analysis["texte_exploitable"]}

    async def audit_account_pdfs(self, root: Entity, documents: list[dict], limit: int = 2):
        """Télécharge les derniers comptes publics déposés (PDF), en extrait le texte et y recherche le rapport du commissaire aux comptes, l'opinion émise, les mentions de dons…
        Un fichier à la fois, supprimé aussitôt analysé (mémoire limitée). Un document numérisé attend la lecture des actes."""
        from .accounts_audit import extract_pdf_isolated
        from .doc_cache import deposit

        comptes = [d for d in documents if d["kind"] == "comptes" and not d.get("confidentiel")]
        comptes.sort(key=lambda d: d.get("date_cloture") or d.get("date") or "", reverse=True)
        # Déjà analysés, sauf ceux dont l'OCR a été remis à plus tard
        audits = [a for a in (root.data or {}).get("audit_documents") or [] if self.ocr_later or not a.get("ocr_a_faire")]
        read = {a["url"] for a in audits}
        for doc in comptes[:limit]:
            if doc["url"] in read:
                continue
            try:
                self.checkpoint()
                async with deposit(doc["url"], accounts=True) as dep:
                    result = await asyncio.to_thread(extract_pdf_isolated, dep.path)
                    result = await self.ocr_if_scanned(root, doc, dep, result)
            except Exception as exc:
                self.logline(f"Comptes clos le {doc.get('date_cloture')} : analyse impossible ({type(exc).__name__})", "warning")
                continue
            sid = self.record(ConnectorResult(
                connector="inpi_rne", source_name="INPI – RNE (comptes déposés, PDF)", url=doc["url"],
                public_url=f"https://data.inpi.fr/entreprises/{root.siren}", status_code=200, sha256=dep.sha256, data=None,
                fetched_at=dep.fetched_at, payload={"date_cloture": doc.get("date_cloture"), "taille_octets": dep.size,
                         "pages": result["pages_total"], "texte_exploitable": result["texte_exploitable"]},
            ))
            audits.append({"date_cloture": doc.get("date_cloture"), "date_depot": doc.get("date"), "url": doc["url"],
                           "source_id": sid, **result})
            etat = ("document numérisé, lu par OCR (lignes sûres seulement)" if result.get("lecture_ocr") else "texte analysé"
                    if result["texte_exploitable"] else "document numérisé, texte non exploitable (OCR indisponible)")
            if result.get("ocr_a_faire"):
                etat = "document numérisé, lu à la suite des actes"
            self.logline(f"Comptes clos le {doc.get('date_cloture')} : {result['pages_total']} page(s), {etat}")
            root.data = {**root.data, "audit_documents": list(audits)}
            gc.collect()
        root.data = {**root.data, "audit_documents": audits}
        self.db.flush()

    # ------------------------------------------------------------------ les actes d'une société
    def filed_acts(self, ent: Entity, documents: list[dict]) -> list[dict]:
        """Tous les actes déposés : d'abord ceux qui disent qui détient la société, puis les autres actes sociaux, puis le reste ;
        dans chaque groupe, les plus récents d'abord. Leur nombre alimente le suivi."""
        from .accounts_audit import _norm

        def words(d):
            return _norm(" ".join([d.get("title") or "", *[t or "" for t in d.get("types") or []]]))

        actes = [d for d in documents if d.get("kind") == "acte"]
        actes.sort(key=lambda d: d.get("date") or "", reverse=True)
        actes.sort(key=lambda d: 0 if self.ACT_FIRST.search(words(d)) else 1 if self.ACT_TYPES.search(words(d)) else 2)
        b = self.lecture_bucket(ent)
        b["actes_disponibles"] = len({d.get("url") for d in actes})
        b["actes_capital"] = sum(1 for d in actes if self.ACT_TYPES.search(words(d)))
        # Liste des dépôts : un renouvellement ou un rapport de commissaire aux apports peut y figurer sans avoir été lu
        b["depots_actes"] = [{"date": (d.get("date") or "")[:10], "titre": d.get("title")} for d in actes]
        return actes

    async def read_acts(self, ent: Entity, documents: list[dict], list_sid: str | None = None) -> bool:
        """Lit tous les actes d'une société : texte natif ou OCR, montants contre titres, et passages manuscrits à vérifier à
        la main. Un document que l'INPI n'a pas servi est redemandé plus tard. Faux s'il en manque encore."""
        todo = self.filed_acts(ent, documents)
        b = self.lecture_bucket(ent)
        read = self.read_urls(b)
        todo = [d for d in {d.get("url"): d for d in todo}.values() if d.get("url") not in read]  # le reste : lu avant une coupure
        unreadable, waits = [], [] if self.inpi_down else list(RETRY_WAITS)
        while todo:
            missed, streak = [], 0
            for i, doc in enumerate(todo):
                self.give_way_if_needed()
                try:
                    reading, sid = await self.read_pdf_url(ent, doc)
                except Exception as exc:
                    self.logline(f"Acte « {doc.get('title')} » de {ent.label} : lecture impossible ({type(exc).__name__})", "warning")
                    if not _may_come_back(exc):
                        unreadable.append((doc, "document illisible ou retiré par l'INPI"))
                        continue
                    missed.append(doc)
                    streak += 1
                    if streak >= OUTAGE:
                        missed += todo[i + 1:]
                        break
                    continue
                streak = 0
                self.add_reading(ent, doc, reading, sid)
                self.log_reading(ent, doc, reading)
                await self.after_document()
            todo = missed
            if not todo or not waits:
                break
            wait = waits.pop(0)
            self.logline(f"INPI : {len(todo)} acte(s) de {ent.label} non obtenu(s), nouvel essai dans {wait} s", "warning")
            await self.wait_turn(wait)
        self.inpi_down = bool(todo)
        self.current = None

        def finish():
            b["non_lus"] = [{"document": d.get("title"), "date": d.get("date"), "raison": why, "document_id": self.doc_row(ent, d, list_sid).id}
                            for d, why in [*unreadable, *((d, NO_ANSWER) for d in todo)]]
            b["complet"] = not todo

        self.write(finish)
        if self.active:
            self.keep_lectures()
            self.save_progress()
        return not todo

    def log_reading(self, ent: Entity, doc: dict, reading: dict):
        lost = reading.get("pages_non_lues") or 0
        self.logline(f"Acte « {(doc.get('title') or '')[:60]} » ({ent.label}) : {reading['pages_total']} page(s), "
                     f"{reading['pages_ocr']} lue(s) par OCR{' (déjà lu, repris du cache)' if reading.get('deja_lu') else ''}, "
                     + (f"{lost} illisible(s), " if lost else "") + f"{len(reading['operations'])} opération(s) lue(s), "
                     f"{len(reading['a_verifier'])} mention(s) et {len(reading['passages_a_verifier'])} page(s) à vérifier à la main")

    async def after_document(self):
        from .doc_cache import purge

        self.current = None
        self.read_here += 1
        self.save_progress()
        if self.active and (p := self.acts_progress())["total"]:
            self.set_progress(80 + int(12 * p["lus"] / max(p["total"], 1)))
        if self.read_here % PURGE_EVERY == 0:  # la purge de fin d'investigation peut n'arriver que dans plusieurs heures
            try:
                await asyncio.to_thread(purge)
            except Exception as exc:
                log.warning("Purge du cache des documents impossible : %s", exc)
        gc.collect()

    async def wait_turn(self, seconds: float):
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            self.give_way_if_needed()
            self.checkpoint()
            await asyncio.sleep(min(left, TURN_EVERY))

    # ------------------------------------------------------------------ toute l'investigation
    async def list_deposits(self, ent: Entity) -> tuple[list[dict], str | None] | None:
        """Dépôts d'une société. None si l'INPI n'a pas répondu : la liste est à redemander."""
        async def ask():
            try:
                return await registry.inpi.attachments(ent.siren)
            except HttpError as exc:
                if _may_come_back(exc):
                    raise
                return exc  # réponse définitive : redemander cette liste ne donnerait rien de plus

        b = self.lecture_bucket(ent)
        b.pop("depots_motif", None)
        res = await self.safe(f"INPI documents {ent.siren}", ask(), timeout=LIST_TIMEOUT)
        b["depots_indisponibles"] = not res
        if not res:
            return None
        if isinstance(res, HttpError):
            absent = res.status_code in (404, 410)
            b["depots_indisponibles"] = not absent
            b["depots_motif"] = ("aucun dossier au registre de l'INPI" if absent else
                                 "liste des dépôts trop volumineuse" if isinstance(res, ResponseTooLarge) else f"refusée par l'INPI, HTTP {res.status_code}")
            b["complet"] = True
            self.logline(f"INPI : dépôts de {ent.label} non consultables ({b['depots_motif']}), ses actes ne sont pas lus",
                         "info" if absent else "warning")
            return [], None
        sid = self.record(res)
        self.store_accounts(ent, res.data, sid)
        self.filed_acts(ent, res.data["documents"])
        return res.data["documents"], sid

    async def read_all(self, companies: list[Entity]) -> bool:
        """Lit les actes de ces sociétés. Les dépôts sont d'abord tous recensés, pour que le suivi annonce le vrai total."""
        todo, missing = [], []
        for ent in companies:
            b = self.lecture_bucket(ent)
            if b.get("complet"):
                if not b.get("lie"):  # coupure entre la lecture et l'établissement des liens
                    await self.link_read(ent)
                continue
            found = await self.list_deposits(ent)
            if found is None:
                missing.append(ent)
            else:
                todo.append((ent, *found))
        self.save_progress()
        complete = True
        for ent, documents, sid in todo:
            complete &= await self.read_acts(ent, documents, sid)
            await self.link_read(ent)
        if missing:  # une coupure passagère de l'INPI ne doit pas faire perdre tous les actes d'une société
            self.logline(f"INPI : liste des dépôts de {len(missing)} société(s) non obtenue, nouvel essai dans {RETRY_WAITS[0]} s", "warning")
            await self.wait_turn(RETRY_WAITS[0])
        for ent in missing:
            found = await self.list_deposits(ent)
            if found is None:
                complete = False
                continue
            complete &= await self.read_acts(ent, *found)
            await self.link_read(ent)
        return complete

    def unread_reason(self) -> str:
        """Ce qui manque et pourquoi, en clair : affiché en tête du dossier."""
        lists = [b["societe"] for b in self.lectures.values() if b.get("depots_indisponibles") and not b.get("complet")]
        acts = {b["societe"]: n for b in self.lectures.values()
                if (n := sum(1 for d in b.get("non_lus") or [] if d.get("raison") == NO_ANSWER))}

        def names(items):
            return ", ".join(items[:3]) + (f" et {len(items) - 3} autre(s)" if len(items) > 3 else "")

        parts = [f"liste des dépôts non obtenue pour {names(lists)}"] if lists else []
        if acts:
            parts.append(f"{sum(acts.values())} acte(s) non servi(s) pour {names(list(acts))}")
        return "INPI sans réponse : " + (" ; ".join(parts) or "actes non obtenus")

    async def link_read(self, ent: Entity):
        await self.link_acts(ent)
        self.lecture_bucket(ent)["lie"] = True
        self.keep_lectures()

    async def read_linked_acts(self, root: Entity) -> bool:
        """Lit aussi les actes de toutes les sociétés reliées directement à la cible (associés, dirigeants, filiales) : c'est
        souvent là que se trouve le maillon suivant. Un acte peut révéler une nouvelle société reliée : elle est lue à son tour."""
        if not registry.inpi.is_configured():
            return True
        complete, tried = True, {root.id}
        while True:
            targets: dict[str, int] = {}
            for r in self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id, Relation.kind.in_(LINKS))):
                if root.id in (r.source_id, r.target_id):
                    other = r.target_id if r.source_id == root.id else r.source_id
                    targets[other] = min(LINKS[r.kind], targets.get(other, 9))
            by_id = {e.id: e for e in self.entities.values()}
            linked = [by_id[i] for i in sorted(targets, key=targets.get) if i in by_id and i not in tried
                      and by_id[i].kind == "company" and valid_siren(by_id[i].siren)]
            if not linked:
                break
            tried |= {e.id for e in linked}
            complete &= await self.read_all(linked)
        self.store_lectures(root)
        self.db.commit()
        return complete

    async def develop_found(self):
        """Identité et dirigeants des sociétés que seuls les actes ont révélées, au-delà de la profondeur de la cascade."""
        found = {i for r in self.db.scalars(select(Relation).where(Relation.investigation_id == self.inv.id))
                 if (r.data or {}).get("lu_dans") for i in (r.source_id, r.target_id)}
        for ent in [e for e in self.entities.values() if e.id in found and e.kind == "company" and e.siren and not e.is_root]:
            if any((ent.data or {}).get(k) for k in ("identite", "introuvable", "collecte_incomplete")):
                continue
            await self.safe(f"Société découverte dans un acte {ent.siren}", self.process_company(ent.siren, ent.depth), timeout=LIST_TIMEOUT)
        self.db.commit()

    def open_results(self, root: Entity, entities: int):
        """Rend l'investigation consultable pendant la lecture (l'interface se fie à cette ligne)."""
        if checkpoint_row(self.db, self.inv.id, READING) is None:
            self.db.add(InvestigationCheckpoint(investigation_id=self.inv.id, key=READING, value={"entites": entities, **self.acts_progress()}))

    def new_entities(self) -> bool:
        """Vrai si les actes (ou une étape qui les a suivis) ont ajouté une société ou une personne aux premiers résultats."""
        row = checkpoint_row(self.db, self.inv.id, READING)
        return row is None or len(self.entities) > (row.value or {}).get("entites", 0)

    # ------------------------------------------------------------------ liens et résultat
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

    def store_lectures(self, root: Entity):
        from .ocr import ocr_available

        root.data = {**root.data, "lecture_actes": {
            "ocr_disponible": bool(self.settings.ocr_enabled and ocr_available()),
            "actes_deposes": self.acts_progress()["total"], "actes_lus": self.acts_progress()["lus"],
            "societes": copy.deepcopy(list(self.lectures.values()))}}
        flag_modified(root, "data")  # les lectures sont complétées sur place : la comparaison ne verrait aucun changement
        self.db.flush()


def _may_come_back(exc: Exception) -> bool:
    """Vrai si l'échec vient du réseau ou de l'INPI, pas du document lui-même."""
    if isinstance(exc, HttpError):
        if isinstance(exc, ResponseTooLarge):
            return False
        return exc.status_code is None or exc.status_code in (401, 403, 429) or exc.status_code >= 500
    return isinstance(exc, (httpx.HTTPError, asyncio.TimeoutError))


async def read_one_document(inv_id: str, doc_id: str) -> None:
    from . import jobs

    jobs.READING_ALONE.add(doc_id)
    jobs.keep_awake()
    try:
        await _read_one(inv_id, doc_id)
    finally:
        jobs.READING_ALONE.discard(doc_id)


async def _read_one(inv_id: str, doc_id: str) -> None:
    """Lecture à la demande d'un acte ou de comptes INPI (bouton « Lire » de l'onglet Documents),
    en entier et sans limite de temps."""
    from .investigation import Investigator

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
        doc = {**(row.data or {}), "url": row.url, "kind": row.kind, "title": row.title}
        try:
            reading, sid = await inv_.read_pdf_url(ent, doc)
            db.refresh(root)  # un autre document a pu être lu entre-temps
            for b in ((root.data or {}).get("lecture_actes") or {}).get("societes") or []:
                inv_.lectures[b.get("siren") or b.get("entity_id")] = b
            b = inv_.lecture_bucket(ent)
            inv_.add_reading(ent, doc, reading, sid)
            inv_.entities = {e.key: e for e in db.scalars(select(Entity).where(Entity.investigation_id == inv_id))}
            await inv_.link_acts(ent)
            b["non_lus"] = [x for x in b.get("non_lus") or [] if x.get("document_id") != row.id]
            inv_.logline(f"Lecture à la demande de « {row.title[:60]} » : {len(reading['operations'])} opération(s) lue(s), "
                         f"{len(reading['a_verifier'])} mention(s) à vérifier à la main")
            inv_.store_lectures(root)
        except Exception as exc:
            inv_.checkpoint()  # session remise en état si la base a coupé la connexion
            row.data = {**(row.data or {}), "lecture": {"erreur": f"{type(exc).__name__}: {exc}"[:300]}}
        db.commit()
    finally:
        db.close()
