"""Liste consolidée des sanctions financières de l'Union européenne (Commission européenne, FSF).

Fichier XML public et sans compte publié par la Commission (« Financial Sanctions Files ») : toutes les
personnes, entités et organismes visés par une mesure restrictive de l'UE (gel des fonds, interdiction de
mise à disposition), avec leurs alias, dates de naissance, nationalités et le règlement qui les désigne.

Le fichier pèse plusieurs dizaines de Mo : il est téléchargé en flux vers un fichier temporaire, lu élément
par élément (iterparse) et réduit à un index compact (noms, naissances, programme, règlement) gardé sur
disque 24 h, pour ne jamais charger le XML entier en mémoire sur une instance de 512 Mo."""
from __future__ import annotations

import json
import os
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..services import sources
from ..services.http import HttpError, HttpResult, download_to_file
from .base import Connector, ConnectorResult

# Jeton public documenté par la Commission pour le téléchargement sans compte.
FSF_URL = "https://webgate.ec.europa.eu/fsd/fsf/public/files/xmlFullSanctionsList_1_1/content?token=dG9rZW4tMjAxNw"
FSF_PAGE = "https://data.europa.eu/data/datasets/consolidated-list-of-persons-groups-and-entities-subject-to-eu-financial-sanctions"
SANCTIONS_MAP = "https://www.sanctionsmap.eu/"
DAY = 24 * 3600
INDEX_PATH = os.path.join(tempfile.gettempdir(), "osint-eu-fsf-index.json")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _birth(el: ET.Element) -> str | None:
    full = (el.get("birthdate") or "").strip()
    if len(full) >= 7:
        return full[:7]
    y, m = (el.get("year") or "").strip(), (el.get("monthOfYear") or "").strip()
    if y:
        return f"{y}-{m.zfill(2)}" if m and m != "0" else y
    return None


def parse_fsf(source) -> tuple[list[dict], str | None]:
    """Lit le XML FSF (chemin ou flux) et renvoie (entrées compactes, date de génération du fichier)."""
    out: list[dict] = []
    generated = None
    for event, el in ET.iterparse(source, events=("start", "end")):
        tag = _local(el.tag)
        if event == "start":
            if tag == "export":
                generated = el.get("generationDate")
            continue
        if tag != "sanctionEntity":
            continue
        entry = {"ref": el.get("euReferenceNumber") or el.get("logicalId"), "onu": el.get("unitedNationId") or None,
                 "nature": None, "noms": [], "naissances": [], "nationalites": [], "programmes": [], "reglements": [],
                 "remarque": None}
        for child in el:
            ct = _local(child.tag)
            if ct == "subjectType":
                entry["nature"] = "personne" if (child.get("code") == "person" or child.get("classificationCode") == "P") else "entite"
            elif ct == "nameAlias":
                whole = (child.get("wholeName") or " ".join(x for x in (child.get("firstName"), child.get("middleName"), child.get("lastName")) if x) or "").strip()
                if whole:
                    entry["noms"].append({"complet": whole, "prenom": (child.get("firstName") or "").strip() or None,
                                          "nom": (child.get("lastName") or "").strip() or None,
                                          "fonction": (child.get("function") or "").strip() or None})
            elif ct == "birthdate":
                b = _birth(child)
                if b and b not in entry["naissances"]:
                    entry["naissances"].append(b)
            elif ct == "citizenship":
                c = (child.get("countryDescription") or child.get("countryIso2Code") or "").strip()
                if c and c not in entry["nationalites"]:
                    entry["nationalites"].append(c)
            elif ct == "regulation":
                prog = (child.get("programme") or "").strip()
                if prog and prog not in entry["programmes"]:
                    entry["programmes"].append(prog)
                url = next((_t.text for _t in child if _local(_t.tag) == "publicationUrl" and _t.text), None)
                entry["reglements"].append({"numero": child.get("numberTitle"), "date": child.get("publicationDate"), "url": url})
            elif ct == "remark" and child.text and not entry["remarque"]:
                entry["remarque"] = child.text.strip()[:600]
        entry["reglements"] = entry["reglements"][:5]
        entry["noms"] = entry["noms"][:25]
        if entry["noms"]:
            out.append(entry)
        el.clear()
    return out, generated


class EuSanctionsConnector(Connector):
    id = "sanctions_ue"
    name = "Sanctions financières de l'Union européenne (liste consolidée)"
    description = ("Personnes, entités et organismes visés par une mesure restrictive de l'UE (gel des fonds), "
                   "avec alias, dates de naissance, nationalités et règlement de désignation.")
    homepage = FSF_PAGE
    access = "libre"
    limits = "Fichier XML public de la Commission européenne (plusieurs dizaines de Mo), téléchargé au plus une fois par jour."
    categories = ("sanctions",)

    async def entries(self) -> ConnectorResult:
        cached, reason = self._load_index(), None
        if cached is not None:
            sources.note_success(sources.policy_for(FSF_URL), cached=True)
        else:
            fd, path = tempfile.mkstemp(suffix=".xml", prefix="eu-fsf-")
            os.close(fd)
            try:
                size = await download_to_file(FSF_URL, path, headers={"Accept": "application/xml"}, max_bytes=150_000_000)
                try:
                    entries, generated = parse_fsf(path)
                except ET.ParseError:
                    entries = None
                if not entries:  # page d'erreur ou fichier coupé, servi avec un statut 200
                    exc = HttpError("Liste consolidée de l'UE vide ou illisible", 200, FSF_URL)
                    sources.note_failure(sources.policy_for(FSF_URL), str(exc))
                    raise exc
                cached = {"fetched_at": time.time(), "generated": generated, "size": size, "entries": entries}
                self._save_index(cached)
            except HttpError as exc:
                policy = sources.policy_for(FSF_URL)
                cached, reason = self._load_index(policy.max_copy_age), str(exc)
                if cached is None:
                    raise
                sources.note_copy(policy, datetime.fromtimestamp(cached["fetched_at"], tz=timezone.utc))
            finally:
                os.unlink(path)
        fetched = datetime.fromtimestamp(cached["fetched_at"], tz=timezone.utc)
        res = HttpResult(url=FSF_URL, status_code=200, from_cache=True, fetched_at=fetched, copy_reason=reason,
                         text=json.dumps({"generationDate": cached["generated"], "entries": len(cached["entries"])}))
        return ConnectorResult.from_http(self, res, cached["entries"],
                                         payload={"generationDate": cached["generated"], "count": len(cached["entries"]),
                                                  "taille_octets": cached.get("size")},
                                         public_url=SANCTIONS_MAP)

    @staticmethod
    def _load_index(max_age: int = DAY) -> dict | None:
        try:
            if time.time() - os.path.getmtime(INDEX_PATH) > max_age:
                return None
            with open(INDEX_PATH, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    @staticmethod
    def _save_index(data: dict) -> None:
        tmp = INDEX_PATH + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, INDEX_PATH)
        except OSError:
            pass
