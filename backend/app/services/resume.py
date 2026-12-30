"""Reprise d'une investigation interrompue (redémarrage du serveur, mise en veille, manque de mémoire).

L'investigation est découpée en étapes nommées. Une étape terminée est inscrite au point de reprise et n'est jamais
refaite. À l'intérieur des étapes longues, l'avancement est enregistré au fil de l'eau : chaque société de la cascade et
chaque acte lu. La reprise retrouve en base les entités, les liens et les lectures, et repart de là.

Une étape coupée au milieu peut réécrire des événements ou des documents : remove_duplicates() retire les doublons."""
from __future__ import annotations

import inspect as pyinspect
import json
import logging
from collections import deque

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from ..models import Document, Entity, Event, InvestigationCheckpoint
from . import sources

log = logging.getLogger(__name__)
STATE = "etat"
READING = "lecture"   # présent dès que les premiers résultats sont consultables ; porte l'avancement de la lecture des actes
AGAIN = ":2"          # suffixe des étapes refaites après la lecture des actes


def checkpoint_row(db, inv_id: str, key: str = STATE) -> InvestigationCheckpoint | None:
    return db.get(InvestigationCheckpoint, (inv_id, key))


def clear(db, inv_id: str) -> None:
    db.execute(delete(InvestigationCheckpoint).where(InvestigationCheckpoint.investigation_id == inv_id))


class Resumable:
    def init_resume(self):
        self.done_steps: list[str] = []
        self.level = 0                                   # niveau de cascade en cours
        self.in_progress: list[tuple[str, int]] = []     # sociétés du niveau en cours, retirées de la file
        self.health = sources.Health(self.inv.sources_state)
        self.resumed = False
        self.replayed = False
        self.active = False                              # vrai pendant l'exécution : chaque validation enregistre l'avancement
        self.broken: list[str] = []                      # étapes en échec, à retenter en cas de reprise
        self.causes: dict[str, str] = {}                 # raison d'un échec, montrée avec l'étape
        self.suffix = ""                                 # AGAIN pendant les étapes refaites après la lecture

    # ------------------------------------------------------------------ enregistrement
    def save_state(self, progressed: bool = True):
        """Point de reprise, écrit dans la transaction en cours : la base ne contient jamais une société découverte sans
        qu'elle soit aussi dans la file. progressed : une étape, une société ou un acte vient d'être terminé, le compteur
        d'essais sans avancée repart de zéro."""
        todo = [(s, d) for s, d in self.in_progress if not self.is_expanded(s)]
        value = {"etapes": list(self.done_steps), "niveau": self.level, "file": [*todo, *self.queue],
                 "echecs": sorted(self.failed), "ecartees": sorted(self.refused)}
        row = checkpoint_row(self.db, self.inv.id)
        if row is None:
            self.db.add(InvestigationCheckpoint(investigation_id=self.inv.id, key=STATE, value=value))
            self.db.flush()
        else:
            row.value = value
        if progressed:
            self.inv.attempts = 0
        self.inv.sources_state = {k: dict(v) for k, v in self.health.state.items()}

    def is_expanded(self, siren: str) -> bool:
        ent = self.entities.get(f"company:{siren}")
        return bool(ent and ent.expanded)

    def remember_bodacc(self, siren: str, annonces: list[dict], scope: str):
        self.history_bodacc[siren] = (annonces, scope)
        key, value = f"bodacc:{siren}", {"annonces": annonces, "etendue": scope}
        row = checkpoint_row(self.db, self.inv.id, key)
        if row is None:
            self.db.add(InvestigationCheckpoint(investigation_id=self.inv.id, key=key, value=value))
        else:
            row.value = value

    # ------------------------------------------------------------------ reprise
    def restore(self) -> bool:
        """Recharge l'avancement enregistré. Faux s'il n'y en a pas : l'investigation part alors de zéro."""
        row = checkpoint_row(self.db, self.inv.id)
        if row is None:
            return False
        v = row.value or {}
        self.done_steps = list(v.get("etapes") or [])
        self.level = v.get("niveau") or 0
        self.queue = deque((s, d) for s, d in v.get("file") or [])
        self.failed = set(v.get("echecs") or [])
        self.refused = set(v.get("ecartees") or [])
        self.entities = {e.key: e for e in self.db.scalars(select(Entity).where(Entity.investigation_id == self.inv.id))}
        self.seen_persons = {k for k, e in self.entities.items() if e.kind == "person" and e.expanded}
        for r in self.db.scalars(select(InvestigationCheckpoint).where(InvestigationCheckpoint.investigation_id == self.inv.id,
                                                                       InvestigationCheckpoint.key.startswith("bodacc:"))):
            self.history_bodacc[r.key.split(":", 1)[1]] = (r.value["annonces"], r.value["etendue"])
        root = self.root_entity()
        for b in (((root.data or {}).get("lecture_actes") or {}).get("societes") or []) if root else []:
            self.lectures[b.get("siren") or b.get("entity_id")] = json.loads(json.dumps(b))  # copie : complétée sur place
        self.passages_kept = sum(len(json.dumps(b.get("passages_a_verifier") or [], ensure_ascii=False)) for b in self.lectures.values())
        self.resumed = True
        return True

    def root_entity(self) -> Entity | None:
        return next((e for e in self.entities.values() if e.is_root), None)

    def read_urls(self, bucket: dict) -> set[str]:
        """Adresses des documents déjà lus et rangés dans ce lot."""
        ids = [d["document_id"] for d in bucket.get("documents") or []]
        return set(self.db.scalars(select(Document.url).where(Document.id.in_(ids)))) if ids else set()

    # ------------------------------------------------------------------ étapes
    async def step(self, key: str, label: str, fn, progress: int | None = None, required: bool = False):
        """Exécute une étape une seule fois. Une étape facultative en échec est signalée au journal sans arrêter la suite ;
        elle n'est pas inscrite comme terminée et sera donc retentée si l'investigation est reprise."""
        key += self.suffix
        if key in self.done_steps:
            return

        async def run():
            out = fn()
            return await out if pyinspect.isawaitable(out) else out

        try:
            await self.replay(run)
        except Exception as exc:
            if required:
                raise
            if isinstance(exc, SQLAlchemyError) or not self.db.is_active:
                self.rollback()
            log.exception("Étape %s", key)
            self.failed.add(label)
            self.broken.append(label)
            self.logline(f"{label} : étape incomplète ({type(exc).__name__}: {exc})", "error")
            self.checkpoint()
        else:
            self.done_steps.append(key)
            self.write(self.save_state)
        if progress:
            self.set_progress(progress)

    def remove_duplicates(self) -> int:
        """Retire les événements et documents écrits deux fois par une étape coupée puis refaite."""
        kept_docs = {d["document_id"] for b in self.lectures.values() for d in b.get("documents") or []}

        def key_event(e: Event):
            return (e.entity_id, e.date, e.category, e.title, e.description, e.url, json.dumps(e.data, sort_keys=True, default=str))

        def key_doc(d: Document):
            return (d.entity_id, d.kind, d.url, d.title, d.date, d.qualification, None if d.url else json.dumps(d.data, sort_keys=True, default=str))

        n = 0
        for model, key in ((Event, key_event), (Document, key_doc)):
            seen = set()
            rows = list(self.db.scalars(select(model).where(model.investigation_id == self.inv.id)))
            rows.sort(key=lambda r: r.id not in kept_docs)  # un document déjà lu l'emporte sur sa copie
            for r in rows:
                k = key(r)
                if k in seen:
                    self.db.delete(r)
                    n += 1
                seen.add(k)
        self.db.commit()
        return n
