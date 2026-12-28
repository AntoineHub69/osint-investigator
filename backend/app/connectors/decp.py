"""Données essentielles de la commande publique (DECP) : marchés publics attribués.

Source libre et gratuite (ministère de l'Économie, data.economie.gouv.fr), sans compte. Deux jeux successifs :

- « decp-2022-marches-valides » : format de l'arrêté du 22 décembre 2022, obligatoire depuis le 1er janvier 2024 et
  mis à jour en continu. Il ne publie pas le nom de l'acheteur, seulement son SIRET (résolu ensuite par l'Annuaire).
- « decp-v3-marches-valides » : format antérieur, arrêté début 2024, avec le nom de l'acheteur.

Pour ne pas compter deux fois un même marché, le premier jeu est lu à partir du 1er janvier 2024 et le second avant.
La société est cherchée comme titulaire et comme co-titulaire (groupements, trois titulaires publiés au plus). Le
montant publié est celui du marché à sa notification ; pour un accord-cadre, c'est le plus souvent le maximum prévu,
pas la somme réellement payée."""
from __future__ import annotations

import logging

from ..services.http import get_json
from .base import Connector, ConnectorResult

log = logging.getLogger(__name__)

API = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/{ds}/records"
PAGE = "https://data.economie.gouv.fr/explore/dataset/{ds}/table/?q={siren}"
CURRENT, LEGACY = "decp-2022-marches-valides", "decp-v3-marches-valides"
CUTOVER = "2024-01-01"
COMMON = "id,datenotification,montant,objet,acheteur_id,procedure,nature,dureemois,lieuexecution_code,lieuexecution_typecode"
FIELDS = {CURRENT: COMMON + ",titulaire_id_1,titulaire_id_2,titulaire_id_3,offresrecues,typegroupementoperateurs",
          LEGACY: COMMON + ",acheteur_nom,titulaire_id_1,titulaire_id_2,titulaire_id_3,offresrecues"}


SUB_FIELDS = "id,objet,acheteur_id,titulaire_id_1,idsoustraitant,montantactesoustraitance,datenotificationactesoustraitance"


def titulaire_clause(ds: str, siren: str) -> str:
    """Titulaire ou co-titulaire : SIRET publié commençant par le SIREN. Dans l'ancien jeu, les identifiants 1 et 3
    sont numériques (intervalle de SIRET), le 2 textuel ; dans le nouveau, tous sont textuels."""
    lo, hi = int(siren) * 100000, (int(siren) + 1) * 100000
    if ds == LEGACY:
        return (f'((titulaire_id_1 >= {lo} and titulaire_id_1 < {hi}) or startswith(titulaire_id_2, "{siren}") '
                f"or (titulaire_id_3 >= {lo} and titulaire_id_3 < {hi}))")
    return " or ".join(f'startswith(titulaire_id_{i}, "{siren}")' for i in (1, 2, 3)).join("()")


def where(ds: str, siren: str) -> str:
    period = f'datenotification >= "{CUTOVER}"' if ds == CURRENT else f'datenotification < "{CUTOVER}"'
    return f"{titulaire_clause(ds, siren)} and {period}"


def normalize_marche(ds: str, siren: str, r: dict) -> dict:
    ids = [str(r.get(f"titulaire_id_{i}") or "") for i in (1, 2, 3)]
    first = ids[0].startswith(siren)
    co = [x for x in ids if x and x != "CDL" and x.isdigit() and not x.startswith(siren)]
    lieu = r.get("lieuexecution_code")
    return {
        "id": r.get("id"), "datenotification": (r.get("datenotification") or "")[:10] or None, "montant": r.get("montant"),
        "objet": (r.get("objet") or "")[:400], "acheteur_id": r.get("acheteur_id"),
        "acheteur_siren": (str(r.get("acheteur_id") or "")[:9] or None), "acheteur_nom": r.get("acheteur_nom"),
        "procedure": r.get("procedure"), "nature": NATURES.get(_fold(r.get("nature")), r.get("nature")), "dureemois": r.get("dureemois"),
        "offres_recues": _int(r.get("offresrecues")),
        "role": "titulaire" if first else "co-titulaire", "cotitulaires": co[:2],
        "lieu": f"{r.get('lieuexecution_typecode')} {lieu}" if lieu and lieu != "CDL" else None,
        "jeu": "2024 et après" if ds == CURRENT else "avant 2024",
    }


NATURES = {"marche": "Marché", "accord-cadre": "Accord-cadre", "marche subsequent": "Marché subséquent",
           "marche de partenariat": "Marché de partenariat", "marche de defense ou de securite": "Marché de défense ou de sécurité"}


def _fold(text: str | None) -> str:
    import unicodedata

    return "".join(c for c in unicodedata.normalize("NFD", (text or "").lower()) if unicodedata.category(c) != "Mn").strip()


def _float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


class DecpConnector(Connector):
    id = "decp"
    name = "DECP – marchés publics (data.economie.gouv.fr)"
    description = ("Marchés publics attribués à l'entreprise (titulaire ou co-titulaire) : acheteur, objet, montant, date, procédure. "
                   "Format 2024 mis à jour en continu et historique antérieur.")
    homepage = "https://data.economie.gouv.fr/explore/dataset/decp-2022-marches-valides/"
    access = "libre"
    limits = ("API Opendatasoft publique ; couverture selon les publications des acheteurs (obligatoire au-delà de 40 000 € HT). "
              "Montant à la notification : pour un accord-cadre, souvent le maximum prévu.")
    categories = ("marches_publics",)

    async def _dataset(self, ds: str, siren: str, limit: int):
        w = where(ds, siren)
        res, listing = await get_json(API.format(ds=ds), params={"where": w, "order_by": "datenotification desc",
                                                                  "limit": min(limit, 100), "select": FIELDS[ds]})
        _, stats = await get_json(API.format(ds=ds), params={
            "where": w, "group_by": "nature", "limit": 20,
            "select": "nature, count(*) as n, sum(montant) as total, min(datenotification) as debut, max(datenotification) as fin"})
        total = listing.get("total_count", 0)
        buyers = None
        if total > len(listing.get("results", [])):  # liste tronquée : répartition par acheteur calculée par l'API
            _, agg = await get_json(API.format(ds=ds), params={"where": w, "group_by": "acheteur_id", "order_by": "total desc",
                                                               "limit": 40, "select": "acheteur_id, count(*) as n, sum(montant) as total"})
            buyers = agg.get("results", [])
        return res, total, [normalize_marche(ds, siren, r) for r in listing.get("results", [])], stats.get("results", []), buyers

    async def _subcontracts(self, siren: str) -> list[dict] | None:
        """Actes de sous-traitance déclarés depuis 2024 où la société est sous-traitante, ou donneuse d'ordre. None si la
        recherche a échoué : complément des marchés, elle ne doit pas les faire perdre."""
        w = (f'idsoustraitant is not null and idsoustraitant != "CDL" and (startswith(idsoustraitant, "{siren}") '
             f"or {titulaire_clause(CURRENT, siren)})")
        try:
            _, listing = await get_json(API.format(ds=CURRENT), params={"where": w, "limit": 50, "select": SUB_FIELDS,
                                                                       "order_by": "datenotificationactesoustraitance desc"})
        except Exception as exc:
            log.warning("Sous-traitance (DECP) %s : %s", siren, exc)
            return None
        out, seen = [], set()
        for r in listing.get("results") or []:
            sub, holder = str(r.get("idsoustraitant") or "")[:9], str(r.get("titulaire_id_1") or "")[:9]
            if not sub:
                continue
            received = sub == siren
            other = holder if received else sub
            row = {"id": r.get("id"), "role": "sous-traitante" if received else "donneuse d'ordre",
                   "autre_siren": other if other.isdigit() and len(other) == 9 else None, "acheteur_siren": str(r.get("acheteur_id") or "")[:9] or None,
                   "objet": (r.get("objet") or "")[:200], "montant": _float(r.get("montantactesoustraitance")),
                   "date": (r.get("datenotificationactesoustraitance") or "")[:10] or None}
            k = tuple(row.values())
            if k not in seen:
                seen.add(k)
                out.append(row)
        return out

    async def marches(self, siren: str, limit: int = 100) -> ConnectorResult:
        res, n_cur, items_cur, stats_cur, buyers_cur = await self._dataset(CURRENT, siren, limit)
        _, n_old, items_old, stats_old, buyers_old = await self._dataset(LEGACY, siren, limit)
        seen, items = set(), []
        for m in [*items_cur, *items_old]:
            k = (m["id"], m["acheteur_siren"], m["montant"])
            if k in seen:
                continue
            seen.add(k)
            items.append(m)
        items.sort(key=lambda m: m["datenotification"] or "", reverse=True)

        par_nature: dict[str, dict] = {}
        debut = fin = None
        for s in [*stats_cur, *stats_old]:
            label = NATURES.get(_fold(s.get("nature")), s.get("nature") or "Non précisée")
            agg = par_nature.setdefault(label, {"nature": label, "n": 0, "total": 0.0})
            agg["n"] += s.get("n") or 0
            agg["total"] = round(agg["total"] + (s.get("total") or 0), 2)
            for d in (s.get("debut"), s.get("fin")):
                d = (d or "")[:10] or None
                if d:
                    debut = min(debut or d, d)
                    fin = max(fin or d, d)

        acheteurs: dict[str, dict] = {}
        if buyers_cur is None and buyers_old is None:
            for m in items:
                _add_buyer(acheteurs, m["acheteur_siren"], 1, m["montant"] or 0, m.get("acheteur_nom"))
        else:  # au moins un jeu tronqué : agrégats de l'API pour celui-ci, liste complète pour l'autre
            for ds_items, agg in ((items_cur, buyers_cur), (items_old, buyers_old)):
                if agg is None:
                    for m in ds_items:
                        _add_buyer(acheteurs, m["acheteur_siren"], 1, m["montant"] or 0, m.get("acheteur_nom"))
                else:
                    for b in agg:
                        _add_buyer(acheteurs, str(b.get("acheteur_id") or "")[:9], b.get("n") or 0, b.get("total") or 0)
            names = {m["acheteur_siren"]: m.get("acheteur_nom") for m in items if m.get("acheteur_nom")}
            for k, b in acheteurs.items():
                b["nom"] = b.get("nom") or names.get(k)
        subs = await self._subcontracts(siren)
        total = n_cur + n_old
        data = {
            "total": total, "montant_total": round(sum(v["total"] for v in par_nature.values()), 2),
            "periode": {"debut": debut, "fin": fin}, "par_nature": sorted(par_nature.values(), key=lambda v: -v["total"]),
            "principaux_acheteurs": sorted(acheteurs.values(), key=lambda b: -b["total"])[:30],
            "co_titulaire": sum(1 for m in items if m["role"] == "co-titulaire"),
            "marches": items[:limit], "tronque": total > len(items),
            "jeux": {CURRENT: n_cur, LEGACY: n_old}, "coupure": CUTOVER, "sous_traitances": subs,
        }
        return ConnectorResult.from_http(
            self, res, data, payload={"siren": siren, "total": total, "jeux": data["jeux"]},
            public_url=PAGE.format(ds=CURRENT, siren=siren),
        )


def _add_buyer(acc: dict, siren: str | None, n: int, total: float, nom: str | None = None):
    if not siren:
        return
    b = acc.setdefault(siren, {"siren": siren, "n": 0, "total": 0.0, "nom": None})
    b["n"] += n
    b["total"] = round(b["total"] + (total or 0), 2)
    b["nom"] = b["nom"] or nom
