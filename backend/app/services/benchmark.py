"""Comparaison sectorielle : positionne l'entreprise parmi des sociétés comparables.

Échantillon : sociétés actives de même code NAF et de taille voisine (tranche d'effectif ± 1) trouvées
par l'API Recherche d'entreprises, puis leurs derniers comptes publics (ratios INPI/BCE). Si le chiffre
d'affaires de la cible est connu, seules les sociétés dont le CA est compris entre 1/5 et 5 fois le sien
sont retenues. Pour chaque ratio : médiane, 1er et 3e quartiles, et position (quartile) de la cible.
Tout est calculé sur des comptes réels publiés ; aucun chiffre de référence n'est inventé."""
from __future__ import annotations

from statistics import median

from ..connectors.annuaire import BASE as ANNUAIRE_BASE
from ..connectors.base import ConnectorResult
from ..connectors.ratios import BASE as RATIOS_BASE, FIELDS
from .http import get_json

TRANCHE_ORDER = ["00", "01", "02", "03", "11", "12", "21", "22", "31", "32", "41", "42", "51", "52", "53"]
BENCH_METRICS = ["marge_ebe", "caf_sur_ca", "resultat_courant_avant_impots_sur_ca", "autonomie_financiere",
                 "taux_d_endettement", "ratio_de_liquidite", "poids_bfr_exploitation_sur_ca_jours",
                 "credit_clients_jours", "credit_fournisseurs_jours", "marge_nette"]
# Sens de lecture : True = plus haut est mieux, False = plus bas est mieux, None = neutre
BETTER_HIGH = {"marge_ebe": True, "caf_sur_ca": True, "resultat_courant_avant_impots_sur_ca": True,
               "autonomie_financiere": True, "taux_d_endettement": False, "ratio_de_liquidite": True,
               "poids_bfr_exploitation_sur_ca_jours": False, "credit_clients_jours": False,
               "credit_fournisseurs_jours": None, "marge_nette": True}
MIN_PEERS = 8


def neighbour_tranches(code: str | None) -> list[str]:
    if not code or code not in TRANCHE_ORDER:
        return []
    i = TRANCHE_ORDER.index(code)
    return TRANCHE_ORDER[max(0, i - 1): i + 2]


def quantiles(values: list[float]) -> dict:
    v = sorted(values)
    n = len(v)

    def q(p):
        k = (n - 1) * p
        lo, hi = int(k), min(int(k) + 1, n - 1)
        return v[lo] + (v[hi] - v[lo]) * (k - lo)

    return {"q1": round(q(0.25), 2), "mediane": round(median(v), 2), "q3": round(q(0.75), 2), "n": n}


def position(value: float | None, stats: dict, better_high: bool | None) -> str | None:
    if value is None:
        return None
    if value < stats["q1"]:
        quart = "quart inférieur"
    elif value > stats["q3"]:
        quart = "quart supérieur"
    else:
        quart = "dans la moyenne"
    if better_high is None or quart == "dans la moyenne":
        return quart
    good = (quart == "quart supérieur") == better_high
    return f"{quart} ({'favorable' if good else 'défavorable'})"


def _with_net_margin(m: dict) -> dict:
    ca, rn = m.get("chiffre_d_affaires"), m.get("resultat_net")
    return {**m, "marge_nette": round(rn / ca * 100, 2) if ca and rn is not None else None}


def compute(target: dict, peers: list[dict]) -> dict:
    """target / peers : dictionnaires de métriques (derniers comptes)."""
    target = _with_net_margin(target)
    peers = [_with_net_margin(p) for p in peers]
    out = {}
    for k in BENCH_METRICS:
        vals = [p[k] for p in peers if p.get(k) is not None]
        if len(vals) < MIN_PEERS:
            continue
        st = quantiles(vals)
        out[k] = {**st, "valeur": target.get(k), "position": position(target.get(k), st, BETTER_HIGH.get(k)),
                  "libelle": FIELDS.get(k, ("Marge nette",))[0], "unite": FIELDS.get(k, (None, "pct"))[1]}
    return out


async def sector_benchmark(siren: str, naf: str | None, tranche: str | None, target: dict | None,
                           max_pages: int = 3) -> ConnectorResult | None:
    if not naf or not target:
        return None
    params = {"activite_principale": naf, "etat_administratif": "A", "per_page": 25}
    tranches = neighbour_tranches(tranche)
    if tranches:
        params["tranche_effectif_salarie"] = ",".join(tranches)
    sirens, last_res, total = [], None, 0
    for page in range(1, max_pages + 1):
        last_res, payload = await get_json(f"{ANNUAIRE_BASE}/search", params={**params, "page": page})
        total = payload.get("total_results") or 0
        sirens += [r["siren"] for r in payload.get("results", []) if r.get("siren") and r["siren"] != siren]
        if page >= (payload.get("total_pages") or 1):
            break
    peers: dict[str, dict] = {}
    for i in range(0, len(sirens), 25):
        chunk = sirens[i:i + 25]
        where = "siren in (" + ",".join(f'"{s}"' for s in chunk) + ') and type_bilan!="K"'
        _, payload = await get_json(RATIOS_BASE, params={"where": where, "order_by": "date_cloture_exercice desc", "limit": 100})
        for row in payload.get("results", []):
            if row["siren"] not in peers:  # plus récent en premier
                peers[row["siren"]] = {f: row.get(f) for f in FIELDS} | {"_exercice": row.get("date_cloture_exercice")}
    ca = target.get("chiffre_d_affaires")
    sample = [p for p in peers.values() if (p.get("chiffre_d_affaires") or 0) > 0]
    if ca and ca > 0:
        sample = [p for p in sample if ca / 5 <= p["chiffre_d_affaires"] <= ca * 5]
    stats = compute(target, sample)
    data = {
        "naf": naf, "tranches": tranches, "societes_du_secteur": total, "societes_interrogees": len(sirens),
        "comptes_trouves": len(peers), "echantillon": len(sample),
        "filtre_ca": "CA entre 1/5 et 5 fois celui de la cible" if ca and ca > 0 else None,
        "ratios": stats,
        "suffisant": bool(stats),
        "avertissement": None if stats else f"Moins de {MIN_PEERS} sociétés comparables avec des comptes publics : comparaison non significative.",
    }
    from ..connectors import registry
    return ConnectorResult.from_http(registry.ratios, last_res, data, payload={k: v for k, v in data.items() if k != "ratios"},
                                     public_url=f"https://annuaire-entreprises.data.gouv.fr/rechercher?activite_principale={naf}")


async def benchmark_entity(db, ent) -> dict | None:
    """Calcule et enregistre la comparaison sectorielle d'une société (données dans ent.data['benchmark'])."""
    from sqlalchemy import select

    from ..models import Financial, SourceRecord
    from .financial import comparable_rows

    rows, _ = comparable_rows(list(db.scalars(select(Financial).where(Financial.entity_id == ent.id))))
    ident = (ent.data or {}).get("identite") or {}
    if not rows:
        return None
    last = rows[-1]
    db.commit()  # pas de transaction ouverte pendant les appels réseau
    res = await sector_benchmark(ent.siren, ident.get("activite_principale"), ident.get("tranche_effectif_salarie"),
                                 {k: v for k, v in (last.metrics or {}).items() if not k.startswith("_")})
    if not res:
        return None
    sr = SourceRecord(investigation_id=ent.investigation_id, connector=res.connector, source_name="Comparaison sectorielle (Annuaire + ratios INPI/BCE)",
                      url=res.url, public_url=res.public_url, fetched_at=res.fetched_at, status_code=res.status_code,
                      sha256=res.sha256, payload=res.payload)
    db.add(sr)
    db.flush()
    ent.data = {**(ent.data or {}), "benchmark": {**res.data, "exercice_cible": last.fiscal_year_end.isoformat(), "source_id": sr.id}}
    db.commit()
    return ent.data["benchmark"]
