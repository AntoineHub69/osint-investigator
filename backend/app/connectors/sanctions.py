"""Listes officielles de sanctions, gratuites et sans compte.

- AMF : décisions de la Commission des sanctions et transactions homologuées (liste publiée par l'AMF
  sur www.amf-france.org, celle qu'affiche la page « Décisions de la Commission des sanctions »).
- Registre national des gels des avoirs (Direction générale du Trésor), publié en open data sur
  data.economie.gouv.fr : personnes et entités dont les avoirs sont gelés (sanctions UE, ONU, nationales).

Les listes sont téléchargées entières (quelques centaines de Ko) et mises en cache 24 h, puis
croisées localement avec les sociétés et les personnes de l'investigation (voir services/sanctions.py)."""
import asyncio
import html
import json
import re
from urllib.parse import urlencode
from datetime import datetime, timezone

from ..services import sources
from ..services.http import HttpError, get_json, last_copy, request
from .base import Connector, ConnectorResult

AMF_BASE = "https://www.amf-france.org"
GELS_BASE = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/registre-national-des-gels"
DAY = 24 * 3600


def _strip_html(text: str | None) -> str:
    text = re.sub(r"<br\s*/?>|</p>\s*<p>", "\n", text or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", text)).replace("\r", "").strip()


def _ts_to_date(ts) -> str | None:
    try:
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None


def parse_amf_listing(payload: dict, kind: str) -> list[dict]:
    """Normalise la liste JSON de l'AMF (sanctions ou transactions)."""
    out = []
    for row in payload.get("data") or []:
        info = row.get("infos") or {}
        visees = info.get("text_egard") or info.get("text_acteur") or ""
        personnes = [re.sub(r"\s+", " ", p).strip(" ,;") for p in _strip_html(visees).split("\n")]
        pdf = ((info.get("download") or {}).get("sanction") or {}).get("links", {}).get("url") or ""
        out.append({
            "type": kind,
            "reference": info.get("title"),
            "date": _ts_to_date(row.get("date")),
            "theme": html.unescape(row.get("theme") or ""),
            "personnes_visees": [p for p in personnes if p],
            "sanction": re.sub(r"\s*\n\s*", " ; ", _strip_html(info.get("text"))),
            "recours": info.get("recours") or None,
            "url": (info.get("link") or {}).get("url") or None,
            "pdf": (AMF_BASE + pdf) if pdf.startswith("/") else (pdf or None),
        })
    return out


class AmfSanctionsConnector(Connector):
    id = "amf"
    name = "AMF – Commission des sanctions et transactions"
    description = ("Décisions de sanction de l'Autorité des marchés financiers (manquements boursiers, obligations "
                   "professionnelles, conseillers en investissement) et transactions homologuées.")
    homepage = "https://www.amf-france.org/fr/sanction-transaction/Decisions-de-la-commission-des-sanctions"
    access = "libre"
    limits = "Liste complète publiée par l'AMF (une requête par jour grâce au cache). Personnes physiques sans date de naissance : homonymie possible."
    categories = ("sanctions",)

    async def listing(self, kind: str = "sanction", retries: int = 5) -> ConnectorResult:
        """Liste complète. Site en panne après plusieurs essais : dernière copie conservée en base, si elle existe
        (payload["copie_du"] donne alors sa date et payload["erreur"] la cause)."""
        end = int(datetime.now(timezone.utc).timestamp()) // DAY * DAY + DAY  # stable sur la journée (cache)
        prefix = f"{AMF_BASE}/fr/rest/listing_{kind}/all/0/"
        extra = {}
        try:
            res = await asyncio.wait_for(
                request("GET", f"{prefix}{end}", retries=retries, headers={"Accept": "application/json"},
                        validate=lambda r: r.text.lstrip().startswith("{")), 45)  # moins que le délai de l'étape (60 s)
        except (HttpError, asyncio.TimeoutError) as exc:
            res = last_copy(prefix)
            if res is None:
                raise
            res.copy_reason = str(exc) or "délai dépassé"
            sources.note_copy(sources.policy_for(prefix), res.fetched_at)
        if res.copy_reason:
            extra = {"copie_du": res.fetched_at.date().isoformat(), "erreur": res.copy_reason}
        items = parse_amf_listing(json.loads(res.text), kind)
        return ConnectorResult.from_http(self, res, items, payload={"type": kind, "count": len(items), **extra},
                                         public_url=self.homepage)


class GelsAvoirsConnector(Connector):
    id = "gels_avoirs"
    name = "Registre national des gels des avoirs (DG Trésor)"
    description = "Personnes et entités faisant l'objet d'une mesure de gel des avoirs (sanctions UE, ONU et nationales)."
    homepage = "https://gels-avoirs.dgtresor.gouv.fr"
    access = "libre"
    limits = "Open data data.economie.gouv.fr, mis à jour à chaque publication du Trésor ; liste chargée une fois par jour."
    categories = ("sanctions",)

    async def names(self) -> ConnectorResult:
        res = await request("GET", f"{GELS_BASE}/exports/json", params={"select": "idregistre,nature,nom"},
                            validate=lambda r: r.text.lstrip().startswith("["))
        items = json.loads(res.text)
        return ConnectorResult.from_http(self, res, items, payload={"count": len(items)},
                                         public_url="https://data.economie.gouv.fr/explore/dataset/registre-national-des-gels/")

    async def detail(self, idregistre: int) -> ConnectorResult:
        res, payload = await get_json(f"{GELS_BASE}/records", params={"where": f"idregistre={int(idregistre)}", "limit": 1})
        row = (payload.get("results") or [{}])[0]
        detail = parse_gel_detail(row)
        return ConnectorResult.from_http(self, res, detail, payload={"idregistre": idregistre},
                                         public_url="https://data.economie.gouv.fr/explore/dataset/registre-national-des-gels/table/?"
                                         + urlencode({"q": detail.get("nom") or ""}))


def parse_gel_detail(row: dict) -> dict:
    """Aplatit le champ « registredetail » (JSON en texte) du registre des gels."""
    try:
        details = json.loads(row.get("registredetail") or "[]")
    except ValueError:
        details = []
    out = {"idregistre": row.get("idregistre"), "nom": row.get("nom"), "nature": row.get("nature"),
           "prenoms": [], "alias": [], "naissances": [], "motifs": None, "fondements": [], "adresses": []}
    for block in details:
        t, vals = block.get("TypeChamp"), block.get("Valeur") or []
        for v in vals:
            if t == "PRENOM":
                out["prenoms"].append((v.get("Prenom") or "").strip())
            elif t == "ALIAS":
                out["alias"].append((v.get("Alias") or "").strip())
            elif t == "DATE_DE_NAISSANCE":
                y, m = (v.get("Annee") or "").strip(), (v.get("Mois") or "").strip()
                if y:
                    out["naissances"].append(f"{y}-{m.zfill(2)}" if m else y)
            elif t == "MOTIFS":
                out["motifs"] = (v.get("Motifs") or "").strip()[:1500]
            elif t == "FONDEMENT_JURIDIQUE":
                out["fondements"].append(v.get("FondementJuridiqueLabel"))
            elif t in ("ADRESSE_PM", "ADRESSE_PP"):
                out["adresses"].append(", ".join(x for x in (v.get("Adresse"), v.get("Pays")) if x))
    return out
