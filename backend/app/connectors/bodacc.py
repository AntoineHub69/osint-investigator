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

    async def person_mentions(self, nom: str, prenom: str | None, max_records: int = 300) -> ConnectorResult:
        """Annonces où la personne apparaît dans la composition publiée (nomination, départ, en fonction).

        Permet de retrouver des mandats PASSÉS que le registre ne montre plus (dirigeant parti d'une société
        toujours active). Le BODACC ne publie pas la date de naissance : chaque mention est une piste à confirmer."""
        from ..services.qualify import normalize

        nom_q = (nom or "").replace('"', "").strip()
        pre = (prenom or "").split()[0].replace('"', "") if prenom else ""
        where = f'search(listepersonnes, "{nom_q}")' + (f' and search(listepersonnes, "{pre}")' if pre else "")
        records, offset, first_res, total = [], 0, None, 0
        while offset < max_records:
            res, payload = await get_json(BASE, params={
                "where": where, "order_by": "dateparution desc", "limit": 100, "offset": offset,
                "select": "id,dateparution,familleavis,familleavis_lib,commercant,registre,listepersonnes,url_complete,tribunal"})
            first_res = first_res or res
            total = payload.get("total_count", 0)
            batch = payload.get("results", [])
            records.extend(batch)
            if len(batch) < 100 or len(records) >= total:
                break
            offset += 100
        out = []
        for r in records:
            personnes = _loads(r.get("listepersonnes")) or {}
            personne = personnes.get("personne") if isinstance(personnes, dict) else None
            for p in (personne if isinstance(personne, list) else [personne or {}]):
                admin = (p or {}).get("administration") or ""
                for hit in find_person_in_text(admin, nom_q, pre):
                    out.append({
                        "id": r.get("id"), "date": r.get("dateparution"), "famille": r.get("familleavis"),
                        "denomination": (p or {}).get("denomination") or r.get("commercant"),
                        "registre": sorted({x.replace(" ", "") for x in (r.get("registre") or []) if len(x.replace(" ", "")) == 9}),
                        "url": r.get("url_complete"), "tribunal": r.get("tribunal"), **hit,
                    })
        return ConnectorResult.from_http(self, first_res, out, payload={"where": where, "total": total, "lues": len(records),
                                                                         "mentions": len(out)})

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


_ROLE_BEFORE = re.compile(r"([A-Za-zÀ-ÿ'’ \-]{3,90}?)\s*:\s*$")
_ENDED = re.compile(r"\b(partant|d[ée]part|d[ée]mission\w*|ancien|sortant|r[ée]voqu\w*|cessation|d[ée]c[èe]s|fin de (?:fonction|mandat))\b", re.I)
_NAMED = re.compile(r"\b(nomination|nomm[ée]e?|en fonction|entr[ée]e?)\b", re.I)
_KNOWN_ROLES = ("membre du directoire", "president du conseil de surveillance", "membre du conseil de surveillance",
                "directeur general delegue", "directeur general", "president", "co-gerant", "gerant", "liquidateur",
                "administrateur", "associe", "commissaire aux comptes")
_ROLE_NOISE = re.compile(r"\b(?:partant|sortant)\b", re.I)
_ROLE_PREFIX = re.compile(r"^(?:(?:nomination|nouveau|nouvel|nouvelle|modification)\s+)?(?:(?:du|de la|de l'|d'|des|le|la)\s*)?", re.I)


def _normalize_with_map(text: str) -> tuple[str, list[int]]:
    """Texte en minuscules sans accents, avec la position d'origine de chaque caractère."""
    import unicodedata

    out, idx = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKD", ch):
            if unicodedata.combining(c):
                continue
            out.append(c.lower())
            idx.append(i)
    return "".join(out), idx


def find_person_in_text(text: str, nom: str, prenom: str | None) -> list[dict]:
    """Repère « NOM Prénom », « Nom, Prénom », « NOM (Prénom) » ou « Prénom NOM » dans une composition publiée
    et en extrait la fonction et le sens de la mention (nomination, en fonction, départ)."""
    from ..services.qualify import normalize

    if not text or not nom:
        return []
    t, idx = _normalize_with_map(text)
    n = re.escape(normalize(nom)).replace(r"\ ", r"[\s-]+")
    p = re.escape(normalize(prenom)) if prenom else None
    pattern = rf"\b{n}\s*[,(]?\s*{p}\b|\b{p}\s+{n}\b" if p else rf"\b{n}\b"
    out = []
    for m in re.finditer(pattern, t):
        start = max(0, m.start() - 120)
        before = t[start:m.start()]
        after = t[m.end():m.end() + 60]
        if re.search(r"n[ée]e?\s*(?:\(e\))?\s*$", before):
            continue  # « née X » : nom de naissance d'une autre personne
        cut = max((mm.end() for mm in re.finditer(r"[;.]|\b\d{4}\b", before)), default=0)
        seg = before[cut:]
        rm = _ROLE_BEFORE.search(seg)
        role = None
        if rm:
            o0, o1 = idx[start + cut + rm.start(1)], idx[start + cut + rm.end(1) - 1] + 1
            role = text[o0:o1]
        else:
            low = seg[-50:]
            known = [r for r in _KNOWN_ROLES if r in low]
            if known:
                k = max(known, key=lambda r: (low.rfind(r), len(r)))
                pos = start + cut + max(0, len(seg) - 50) + low.rfind(k)
                role = text[idx[pos]:idx[pos + len(k) - 1] + 1]
        if role:
            role = _ROLE_PREFIX.sub("", _ROLE_NOISE.sub("", role).strip(" ,-")).strip(" ,-")
            role = role[:1].upper() + role[1:] if role else None
        ctx_before = seg[rm.start(1):] if rm else seg[-40:]
        ctx_after = re.split(r"[;,]", after)[0][:40]
        statut = ("depart" if _ENDED.search(ctx_before + " " + ctx_after)
                  else "nomination" if _NAMED.search(ctx_before + " " + ctx_after) else "mention")
        o_start, o_end = idx[m.start()], idx[m.end() - 1] + 1
        out.append({"fonction": (role or None) and role[:80], "statut": statut,
                    "extrait": text[max(0, o_start - 80):o_end + 40].strip()})
    return out[:3]
