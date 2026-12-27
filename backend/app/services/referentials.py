"""Référentiels publics chargés en base, puis croisés localement avec les personnes et sociétés d'une investigation.

1. Répertoire national des élus (ministère de l'Intérieur, data.gouv.fr) : tous les mandats en cours, avec la date
   de naissance complète. Le rapprochement avec un dirigeant du RNE se fait sur nom + premier prénom + mois de
   naissance : même niveau de certitude que pour les mandats sociaux.
2. Répertoire des représentants d'intérêts (HATVP, open data) : organisations inscrites (SIREN quand il est
   déclaré), leurs dirigeants et collaborateurs. La HATVP ne publie pas de date de naissance : un rapprochement
   sur une personne reste une piste (homonymie possible) ; un rapprochement par SIREN est certain.

Les fichiers sont volumineux (le seul fichier des conseillers municipaux dépasse 60 Mo) : téléchargement en flux
vers un fichier temporaire, lecture ligne à ligne, insertion par lots. Rafraîchissement mensuel."""
from __future__ import annotations

import asyncio
import csv
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Elected, Lobbyist, LobbyistPerson, Referential
from .qualify import normalize

log = logging.getLogger(__name__)

ELUS_DATASET = "https://www.data.gouv.fr/api/1/datasets/repertoire-national-des-elus-1/"
ELUS_PAGE = "https://www.data.gouv.fr/datasets/repertoire-national-des-elus-1"
HATVP_DATASET = "https://www.data.gouv.fr/api/1/datasets/5d13692f634f41364f8929b8/"  # vues fusionnées, publiées par la HATVP
HATVP_PAGE = "https://www.hatvp.fr/open-data-repertoire/"
REFRESH_DAYS = 30
BATCH = 2000

# Fichier du répertoire -> (libellé du mandat, colonne du territoire, colonne secondaire, colonne du code)
ELUS_FILES = [
    ("conseiller-municipal", "Conseiller municipal", "Libellé de la commune", None, "Code de la commune"),
    ("maire", "Maire", "Libellé de la commune", None, "Code de la commune"),
    ("conseiller-communautaire", "Conseiller communautaire", "Libellé de l'EPCI", "Libellé de la commune de rattachement", "N° SIREN"),
    ("conseiller-departemental", "Conseiller départemental", "Libellé du département", "Libellé du canton", "Code du département"),
    ("conseiller-regional", "Conseiller régional", "Libellé de la région", None, "Code de la région"),
    ("conseiller-darrondissement", "Conseiller d'arrondissement", "Libellé de la commune", "Libellé du secteur", "Code de la commune"),
    ("membre-dune-assemblee", "Membre d'une assemblée de collectivité", "Libellé de la collectivité à statut particulier", None,
     "Code de la collectivité à statut particulier"),
    ("parlement-europeen", "Député européen", None, None, None),
    ("senateur", "Sénateur", "Libellé du département", None, "Code du département"),
    ("depute", "Député", "Libellé du département", "Libellé de la circonscription législative", "Code du département"),
    ("francais-de-letranger-cons", "Conseiller des Français de l'étranger", "Libellé de la circonscription consulaire", None, None),
    ("afe", "Membre de l'Assemblée des Français de l'étranger", "Libellé la circ. AFE", None, None),
]


# ------------------------------------------------------------------ clés de rapprochement
def _clean_name(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", normalize(text))).strip()


def first_name(prenoms: str | None) -> str:
    """Premier prénom, sans accents ni tiret (« Jean-Pierre » et « Jean Pierre » donnent « jean »)."""
    parts = _clean_name((prenoms or "").replace(",", " ")).split()
    return parts[0] if parts else ""


def person_match_key(nom: str | None, prenoms: str | None, birth: str | None = None) -> str:
    key = f"{_clean_name(nom)}|{first_name(prenoms)}"
    return f"{key}|{birth[:7]}" if birth and len(birth) >= 7 else key


def org_name_key(name: str | None) -> str:
    from .sanctions import company_core

    return company_core(name)[:200]


# ------------------------------------------------------------------ état des référentiels
def status(db: Session, name: str) -> Referential:
    ref = db.get(Referential, name)
    if ref is None:
        ref = Referential(name=name, status="vide", rows=0, details={})
        db.add(ref)
        db.commit()
    return ref


def is_stale(ref: Referential, days: int = REFRESH_DAYS) -> bool:
    if ref.status == "chargement" and ref.loaded_at and datetime.now(timezone.utc) - _aware(ref.loaded_at) < timedelta(hours=2):
        return False  # chargement en cours
    if (ref.details or {}).get("avertissement"):
        days = 1  # copie de secours chargée : on retente la source à jour dès le lendemain
    return ref.status != "ok" or not ref.loaded_at or datetime.now(timezone.utc) - _aware(ref.loaded_at) > timedelta(days=days)


def _aware(d: datetime) -> datetime:
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def all_status(db: Session) -> list[dict]:
    out = []
    for name, label, page in (("elus", "Répertoire national des élus", ELUS_PAGE),
                              ("hatvp", "Répertoire des représentants d'intérêts (HATVP)", HATVP_PAGE)):
        r = status(db, name)
        out.append({"name": name, "label": label, "page": page, "status": r.status, "rows": r.rows,
                    "loaded_at": r.loaded_at, "error": r.error, "details": r.details or {}, "a_rafraichir": is_stale(r)})
    return out


# ------------------------------------------------------------------ élus
def parse_elus_csv(path: str, mandat: str, terr_col: str | None, terr2_col: str | None, code_col: str | None,
                   only_with_function: bool = False):
    """Lit un fichier du répertoire (séparateur « ; ») et produit les lignes à insérer."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter=";"):
            nom, prenom, naissance = row.get("Nom de l'élu"), row.get("Prénom de l'élu"), (row.get("Date de naissance") or "").strip()
            if not nom or not prenom:
                continue
            fonction = (row.get("Libellé de la fonction") or "").strip() or None
            if mandat == "Maire":
                fonction = "Maire"
            if only_with_function and not fonction:
                continue
            terr = (row.get(terr_col) or "").strip() if terr_col else ""
            terr2 = (row.get(terr2_col) or "").strip() if terr2_col else ""
            yield {
                "match_key": person_match_key(nom, prenom, naissance)[:160], "nom": nom.strip()[:120], "prenom": prenom.strip()[:120],
                "date_naissance": naissance[:10] or None, "mandat": mandat, "fonction": (fonction or "")[:200] or None,
                "territoire": (f"{terr} ({terr2})" if terr and terr2 and terr2 != terr else terr or terr2 or None),
                "code_territoire": ((row.get(code_col) or "").strip() if code_col else "")[:20] or None,
                "debut_mandat": (row.get("Date de début du mandat") or "").strip()[:10] or None,
                "profession": (row.get("Libellé de la catégorie socio-professionnelle") or "").strip()[:120] or None,
            }


def elus_file_spec(filename: str):
    name = filename.lower()
    for marker, *spec in ELUS_FILES:
        if marker in name:
            return spec
    return None


async def refresh_elus(db: Session) -> dict:
    from .http import download_to_file, get_json

    settings = get_settings()
    ref = status(db, "elus")
    ref.status, ref.error, ref.loaded_at = "chargement", None, datetime.now(timezone.utc)
    db.commit()
    _, meta = await get_json(ELUS_DATASET)
    resources = [r for r in meta.get("resources", []) if (r.get("format") or "").lower() == "csv" or r.get("url", "").endswith(".csv")]
    plan = [(r, elus_file_spec(r.get("url", "") + " " + (r.get("title") or ""))) for r in resources]
    plan = [(r, s) for r, s in plan if s]
    if not plan:
        raise RuntimeError("Aucun fichier du Répertoire national des élus reconnu sur data.gouv.fr")
    counts, total = {}, 0
    files: list[tuple[str, tuple]] = []
    try:
        # Tous les fichiers d'abord : le remplacement se fait ensuite en une transaction, sans attente réseau
        for r, spec in plan:
            fd, path = tempfile.mkstemp(suffix=".csv")
            os.close(fd)
            files.append((path, spec))
            await download_to_file(r["url"], path, headers={"Accept": "text/csv"}, max_bytes=200_000_000)
        db.execute(delete(Elected))
        for path, (mandat, terr, terr2, code) in files:
            only_fn = mandat == "Conseiller municipal" and not settings.elus_all_municipal_councillors
            batch, n = [], 0
            for row in parse_elus_csv(path, mandat, terr, terr2, code, only_with_function=only_fn):
                batch.append(row)
                if len(batch) >= BATCH:
                    db.bulk_insert_mappings(Elected, batch)
                    n += len(batch)
                    batch = []
            if batch:
                db.bulk_insert_mappings(Elected, batch)
                n += len(batch)
            counts[mandat] = counts.get(mandat, 0) + n
            total += n
    finally:
        for path, _ in files:
            os.unlink(path)
    ref.status, ref.rows, ref.loaded_at, ref.source_url = "ok", total, datetime.now(timezone.utc), ELUS_PAGE
    ref.details = {"par_mandat": counts, "mise_a_jour_source": meta.get("last_update") or meta.get("last_modified"),
                   "conseillers_municipaux": "tous" if settings.elus_all_municipal_councillors else "avec une fonction (adjoints, délégués)"}
    db.commit()
    return {"rows": total, "par_mandat": counts}


# ------------------------------------------------------------------ représentants d'intérêts (HATVP)
def _siren(ident: str | None, typ: str | None) -> str | None:
    digits = re.sub(r"\D", "", ident or "")
    if (typ or "").upper().startswith("SIREN") and len(digits) == 9:
        return digits
    if (typ or "").upper().startswith("SIRET") and len(digits) == 14:
        return digits[:9]
    return None


def parse_hatvp_rows(rows) -> tuple[list[dict], list[dict]]:
    """Fichier « informations générales » des vues fusionnées de la HATVP : une ligne par combinaison
    (organisation × dirigeant × collaborateur × client). On en tire les organisations inscrites, les sociétés
    clientes déclarées, et les dirigeants et collaborateurs, sans doublon."""
    orgs: dict[tuple, dict] = {}
    people: dict[tuple, dict] = {}
    for row in rows:
        rid = (row.get("representants_id") or "").strip()
        denom = (row.get("denomination") or "").strip()
        if not rid or not denom:
            continue
        siren = _siren(row.get("identifiant_national"), row.get("type_identifiant_national"))
        if ("org", rid) not in orgs:
            orgs[("org", rid)] = {"siren": siren, "name_key": org_name_key(denom) or denom.lower()[:200], "denomination": denom[:300],
                                  "categorie": (row.get("label_categorie_organisation") or "").strip()[:200] or None,
                                  "hatvp_id": rid, "client_de": None}
        client = (row.get("denomination_client") or "").strip()
        if client:
            csiren = _siren(row.get("identifiant_national_client"), row.get("type_identifiant_national_client"))
            k = ("client", rid, csiren or client.lower())
            if k not in orgs:
                orgs[k] = {"siren": csiren, "name_key": org_name_key(client) or client.lower()[:200], "denomination": client[:300],
                           "categorie": "Client déclaré", "hatvp_id": rid, "client_de": denom[:300]}
        for role in ("dirigeant", "collaborateur"):
            nom, prenom = (row.get(f"nom_{role}") or "").strip(), (row.get(f"prenom_{role}") or "").strip()
            if not nom or not prenom:
                continue
            k = (rid, role, nom.lower(), prenom.lower())
            if k not in people:
                people[k] = {"match_key": person_match_key(nom, prenom)[:160], "nom": nom[:120], "prenom": prenom[:120], "role": role,
                             "fonction": (row.get(f"fonction_{role}") or "").strip()[:200] or None, "organisation": denom[:300],
                             "siren": siren, "hatvp_id": rid}
    return list(orgs.values()), list(people.values())


def hatvp_reader(f) -> csv.DictReader:
    """Lecteur du CSV « informations générales ». Le fichier publié sur le site de la HATVP est séparé par « ; »,
    la copie de data.gouv.fr par « , » : le séparateur est lu sur la ligne d'en-tête. Certains champs (adresses,
    listes de clients) dépassent la limite par défaut du module csv."""
    csv.field_size_limit(16 * 1024 * 1024)
    header = f.readline()
    delimiter = ";" if header.count(";") > header.count(",") else ","
    fields = next(csv.reader([header], delimiter=delimiter))
    return csv.DictReader(f, fieldnames=[x.strip() for x in fields], delimiter=delimiter)


def _open_hatvp_csv(path: str):
    """Fichier téléchargé -> flux texte du CSV « informations générales » (zip de la HATVP ou copie gzip de data.gouv.fr)."""
    import gzip
    import io
    import zipfile

    with open(path, "rb") as f:
        magic = f.read(4)
    if magic.startswith(b"PK"):
        z = zipfile.ZipFile(path)
        member = next((n for n in z.namelist() if "informations" in n.lower() and n.lower().endswith(".csv")), None)
        if not member:
            raise RuntimeError("archive de la HATVP sans fichier « informations générales »")
        return io.TextIOWrapper(z.open(member), encoding="utf-8-sig", newline="")
    if magic.startswith(b"\x1f\x8b"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    raise RuntimeError("le site de la HATVP n'a pas renvoyé le fichier attendu (maintenance ?)")


async def refresh_hatvp(db: Session) -> dict:
    from .http import download_to_file, get_json

    ref = status(db, "hatvp")
    ref.status, ref.error, ref.loaded_at = "chargement", None, datetime.now(timezone.utc)
    db.commit()
    _, meta = await get_json(HATVP_DATASET)
    resources = meta.get("resources", [])
    # 1. Vues fusionnées à jour sur le site de la HATVP ; 2. copie publiée sur data.gouv.fr (plus ancienne)
    fresh = next((r for r in resources if "fusionn" in (r.get("title") or "").lower() and r.get("url", "").endswith(".zip")), None)
    copy = next((r for r in resources if "informations g" in (r.get("title") or "").lower() and r.get("url", "").endswith(".gz")), None)
    candidates = [c for c in (fresh, copy) if c]
    if not candidates:
        raise RuntimeError("fichiers du répertoire de la HATVP introuvables sur data.gouv.fr")
    errors, used = [], None
    fd, path = tempfile.mkstemp()
    os.close(fd)
    try:
        for res in candidates:
            try:
                await download_to_file(res["url"], path, headers={"Accept": "*/*"}, max_bytes=500_000_000)
                with _open_hatvp_csv(path) as f:
                    orgs, people = parse_hatvp_rows(hatvp_reader(f))
                if not orgs:
                    raise RuntimeError("aucune organisation reconnue (format modifié ?)")
                used = res
                break
            except Exception as exc:
                errors.append(f"{res['url'].split('/')[2]} : {exc}"[:200])
        if used is None:
            raise RuntimeError(" ; ".join(errors))
    finally:
        os.unlink(path)
    db.execute(delete(LobbyistPerson))
    db.execute(delete(Lobbyist))
    for i in range(0, len(orgs), BATCH):
        db.bulk_insert_mappings(Lobbyist, orgs[i:i + BATCH])
    for i in range(0, len(people), BATCH):
        db.bulk_insert_mappings(LobbyistPerson, people[i:i + BATCH])
    inscrits = sum(1 for o in orgs if not o["client_de"])
    ref.status, ref.rows, ref.loaded_at, ref.source_url = "ok", inscrits, datetime.now(timezone.utc), HATVP_PAGE
    ref.details = {"organisations": inscrits, "clients": len(orgs) - inscrits, "personnes": len(people),
                   "fichier": used["url"], "date_fichier": (used.get("last_modified") or "")[:10] or None,
                   "avertissement": ("fichier du site de la HATVP illisible ou indisponible, copie data.gouv.fr du "
                                     + (used.get("last_modified") or "")[:10] + " utilisée (nouvel essai demain)")
                   if used is copy and fresh else None,
                   "erreur_source_directe": "; ".join(errors)[:300] or None}
    db.commit()
    return {"organisations": inscrits, "personnes": len(people)}


_running: set[str] = set()


async def refresh(name: str, force: bool = False) -> dict:
    """Recharge un référentiel s'il est vide ou ancien (ou si force). Une erreur est enregistrée, jamais levée."""
    from ..db import SessionLocal

    if name in _running:
        return {"name": name, "statut": "déjà en cours"}
    db = SessionLocal()
    try:
        if not force and not is_stale(status(db, name)):
            return {"name": name, "statut": "à jour"}
        _running.add(name)
        try:
            out = await (refresh_elus(db) if name == "elus" else refresh_hatvp(db))
            return {"name": name, "statut": "ok", **out}
        except Exception as exc:
            db.rollback()
            ref = status(db, name)
            ref.status, ref.error = "erreur", f"{type(exc).__name__}: {exc}"[:500]
            db.commit()
            log.warning("Référentiel %s : chargement impossible (%s)", name, exc)
            return {"name": name, "statut": "erreur", "erreur": ref.error}
        finally:
            _running.discard(name)
    finally:
        db.close()


async def refresh_all(force: bool = False) -> list[dict]:
    return [await refresh("elus", force), await refresh("hatvp", force)]


def schedule_refresh_if_stale() -> None:
    """Au démarrage : lance le chargement en tâche de fond si un référentiel est vide ou ancien."""
    from ..db import SessionLocal

    db = SessionLocal()
    try:
        stale = [n for n in ("elus", "hatvp") if is_stale(status(db, n))]
    finally:
        db.close()
    if stale:
        start_background()


_tasks: set = set()


def start_background(force: bool = False) -> None:
    """Lance le rafraîchissement sans attendre (la référence est gardée jusqu'à la fin de la tâche)."""
    task = asyncio.get_event_loop().create_task(refresh_all(force))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ------------------------------------------------------------------ croisements
def elected_mandates(db: Session, nom: str | None, prenoms: str | None, birth: str | None) -> list[dict]:
    """Mandats électifs d'une personne (nom, premier prénom, mois de naissance). Sans mois de naissance : rien
    (trop d'homonymes pour conclure)."""
    if not nom or not prenoms or not birth or len(birth) < 7:
        return []
    rows = db.scalars(select(Elected).where(Elected.match_key == person_match_key(nom, prenoms, birth)[:160])).all()
    return [{"mandat": r.mandat, "fonction": r.fonction, "territoire": r.territoire, "code_territoire": r.code_territoire,
             "debut_mandat": r.debut_mandat, "date_naissance": r.date_naissance, "profession": r.profession,
             "nom": r.nom, "prenom": r.prenom} for r in rows]


def lobbyist_by_siren(db: Session, sirens: list[str]) -> dict[str, dict]:
    sirens = [s for s in sirens if s]
    if not sirens:
        return {}
    out = {}
    for i in range(0, len(sirens), 500):
        for r in db.scalars(select(Lobbyist).where(Lobbyist.siren.in_(sirens[i:i + 500]))):
            item = {"denomination": r.denomination, "categorie": r.categorie, "hatvp_id": r.hatvp_id, "client_de": r.client_de}
            prev = out.get(r.siren)
            if prev is None:
                out[r.siren] = {**item, "clients_de": [r.client_de] if r.client_de else []}
            elif r.client_de:
                prev["clients_de"] = sorted(set(prev["clients_de"]) | {r.client_de})[:10]
            elif prev.get("client_de"):  # inscription propre : prioritaire sur le statut de client
                out[r.siren] = {**item, "clients_de": prev["clients_de"]}
    return out


def lobbyist_people(db: Session, nom: str | None, prenoms: str | None) -> list[dict]:
    if not nom or not prenoms:
        return []
    rows = db.scalars(select(LobbyistPerson).where(LobbyistPerson.match_key == person_match_key(nom, prenoms)[:160]).limit(10)).all()
    return [{"role": r.role, "fonction": r.fonction, "organisation": r.organisation, "siren": r.siren, "hatvp_id": r.hatvp_id} for r in rows]
