"""BODACC – Bulletin officiel des annonces civiles et commerciales (DILA, open data).

Gratuit, sans compte (plateforme Opendatasoft). Couvre immatriculations, modifications
(dirigeants, siège, capital, commissaires aux comptes), dépôts des comptes,
procédures collectives, ventes et radiations depuis 2008."""
import json
import re
from datetime import date

from .base import Connector, ConnectorResult
from ..services.http import get_json

BASE = "https://bodacc-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/annonces-commerciales/records"

FAMILLES = {
    "creation": "Création",
    "immatriculation": "Immatriculation",
    "modification": "Modification",
    "dpc": "Dépôt des comptes",
    "collective": "Procédure collective",
    "conciliation": "Conciliation",
    "retablissement_professionnel": "Rétablissement professionnel",
    "vente": "Vente / cession",
    "radiation": "Radiation",
    "divers": "Annonce diverse",
}


class BodaccConnector(Connector):
    id = "bodacc"
    name = "BODACC (DILA – open data)"
    description = (
        "Annonces légales : créations, modifications (dirigeants, siège, capital, CAC), dépôts des comptes, "
        "procédures collectives, ventes, radiations."
    )
    homepage = "https://www.bodacc.fr"
    access = "libre"
    limits = "API Opendatasoft : 100 enregistrements par page, 10 000 par requête. Quotas anonymes par IP."
    categories = ("juridique", "procedures", "gouvernance")

    async def personal_sanctions(self, nom: str, prenom: str | None) -> ConnectorResult:
        """Jugements de faillite personnelle ou d'interdiction de gérer publiés au nom d'une personne.
        Le BODACC ne publie pas la date de naissance : homonymie possible, résultat à vérifier."""
        from ..services.qualify import normalize

        nom_q = (nom or "").replace('"', "").strip()
        pre = normalize((prenom or "").split()[0]) if prenom else ""
        target = f"{nom_q},*"  # prénom filtré ensuite, sans accents ni casse
        where = (f'commercant like "{target}" and (search(jugement, "interdiction de gérer") '
                 'or search(jugement, "faillite personnelle") or search(jugement, "interdiction de diriger"))')
        res, payload = await get_json(BASE, params={"where": where, "order_by": "dateparution desc", "limit": 50,
                                                     "select": "id,commercant,dateparution,tribunal,jugement,url_complete"})
        out = []
        for r in payload.get("results", []):
            j = _loads(r.get("jugement")) or {}
            prenoms_pub = normalize((r.get("commercant") or "").partition(",")[2])
            if pre and pre not in prenoms_pub.split():
                continue
            out.append({"date": r.get("dateparution"), "personne": r.get("commercant"), "tribunal": r.get("tribunal"),
                        "nature": j.get("nature"), "complement": (j.get("complementJugement") or "")[:600],
                        "url": r.get("url_complete")})
        return ConnectorResult.from_http(self, res, out, payload={"where": where, "total": payload.get("total_count")})

    async def announcements(self, siren: str, max_records: int = 500, familles: tuple[str, ...] | None = None) -> ConnectorResult:
        records: list[dict] = []
        offset, first_res = 0, None
        while offset < max_records:
            res, payload = await get_json(
                BASE,
                params={
                    "where": f'registre like "{siren}"' + (
                        " and familleavis in (" + ", ".join(f'"{f}"' for f in familles) + ")" if familles else ""
                    ),
                    "order_by": "dateparution desc",
                    "limit": 100,
                    "offset": offset,
                },
            )
            first_res = first_res or res
            batch = payload.get("results", [])
            records.extend(batch)
            if len(batch) < 100 or len(records) >= payload.get("total_count", 0):
                break
            offset += 100
        parsed = [parse_announcement(r) for r in records if siren in (r.get("registre") or [])]
        return ConnectorResult.from_http(
            self,
            first_res,
            parsed,
            payload={"siren": siren, "count": len(parsed), "ids": [p["id"] for p in parsed]},
            public_url=f"https://www.bodacc.fr/pages/annonces-commerciales/?q.registre={siren}",
        )


def _loads(value):
    if not value:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


CUT_RE = re.compile(
    r"\s(?:modification|nomination|d[ée]part|d[ée]mission|remplac\w*|en fonction|confirm\w*|renouvel\w*|partant|"
    r"non renouvel\w*|changement|d[ée]c[èe]s|en qualit[ée]|à compter)\b",
    re.IGNORECASE,
)
ROLE_RE = re.compile(r"([A-Za-zÀ-ÿ'’ \-]+?)\s*:\s*([^;]+)")


def parse_administration(text: str | None) -> list[dict]:
    """« Président : DUPONT Jean, Paul ; Commissaire aux comptes titulaire : X » -> liste de rôles."""
    if not text:
        return []
    out = []
    for part in re.split(r"[;\n]", text):
        m = ROLE_RE.match(part.strip())
        if not m:
            continue
        role, who = m.group(1).strip(), m.group(2).strip().rstrip(".")
        who = CUT_RE.split(who, maxsplit=1)[0].strip(" ,.")
        if not who or who.lower() in {"néant", "neant"}:
            continue
        out.append({"role": role, "nom": who})
    return out


def parse_announcement(r: dict) -> dict:
    personnes = _loads(r.get("listepersonnes")) or {}
    personne = personnes.get("personne") if isinstance(personnes, dict) else None
    if isinstance(personne, list):
        personne = personne[0] if personne else None
    personne = personne or {}
    modif = _loads(r.get("modificationsgenerales")) or {}
    jugement = _loads(r.get("jugement")) or {}
    depot = _loads(r.get("depot")) or {}
    acte = _loads(r.get("acte")) or {}
    radiation = _loads(r.get("radiationaurcs")) or {}
    precedent = _loads(r.get("listeprecedentexploitant")) or {}
    famille = r.get("familleavis") or "inconnue"

    adresse = personne.get("adresseSiegeSocial") or {}
    adresse_txt = " ".join(
        str(adresse.get(k)) for k in ("numeroVoie", "typeVoie", "nomVoie", "codePostal", "ville") if adresse.get(k)
    )

    description_parts = []
    if modif.get("descriptif"):
        description_parts.append(modif["descriptif"])
    if jugement.get("nature"):
        description_parts.append(jugement["nature"])
    if jugement.get("complementJugement"):
        description_parts.append(jugement["complementJugement"])
    if depot.get("typeDepot"):
        description_parts.append(f"{depot['typeDepot']} (clôture {depot.get('dateCloture', '?')})")
    if isinstance(radiation, dict) and radiation.get("radiationPM"):
        description_parts.append(str(radiation.get("radiationPM")))
    if isinstance(acte, dict) and acte.get("descriptif"):
        description_parts.append(acte["descriptif"])

    return {
        "id": r.get("id"),
        "date": r.get("dateparution"),
        "famille": famille,
        "famille_lib": FAMILLES.get(famille, r.get("familleavis_lib") or famille),
        "type": r.get("typeavis_lib"),
        "tribunal": r.get("tribunal"),
        "denomination": personne.get("denomination") or r.get("commercant"),
        "forme_juridique": personne.get("formeJuridique"),
        "capital": (personne.get("capital") or {}).get("montantCapital") if isinstance(personne.get("capital"), dict) else None,
        "activite": personne.get("activite"),
        "adresse": adresse_txt or None,
        "administration": personne.get("administration"),
        "roles": parse_administration(personne.get("administration")),
        "descriptif": " — ".join(description_parts) or None,
        "modification": modif or None,
        "jugement": jugement or None,
        "depot": depot or None,
        "date_cloture_comptes": depot.get("dateCloture"),
        "precedent_exploitant": precedent or None,
        "registre": sorted({x.replace(" ", "") for x in (r.get("registre") or []) if len(x.replace(" ", "")) == 9}),
        "url": r.get("url_complete"),
    }


def to_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None
