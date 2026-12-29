"""Lecture guidée du bilan : ce que l'entreprise possède (actif), ce qu'elle doit (passif), et ce que leur rapport dit
de sa solidité. Calculée sur les comptes déposés saisis par l'INPI ; sans eux, rien n'est estimé.

Les repères (liquidité de 1, solvabilité de 20 %…) sont des usages d'analyse financière, pas des seuils légaux : ils
dépendent du secteur. Une grande surface vit normalement avec un fonds de roulement négatif, parce que ses clients la
paient avant qu'elle ne règle ses fournisseurs. Seul un fonds de roulement ET une trésorerie nette négatifs alertent."""
from __future__ import annotations

from .accounts_audit import _by_year, _years_apart

LIGNES = [
    ("actif_immobilise", "Actif immobilisé (net)", "eur", "Ce qui reste durablement dans l'entreprise : locaux, matériel, brevets, participations."),
    ("actif_circulant", "Actif circulant (net)", "eur", "Ce qui tourne avec l'activité : stocks, factures clients à encaisser, trésorerie."),
    ("capitaux_propres", "Capitaux propres", "eur", "Capital, réserves et résultats accumulés : l'argent qui n'est dû à aucun créancier."),
    ("dettes_financieres", "Dettes financières", "eur", "Emprunts bancaires et obligataires, comptes courants d'associés."),
    ("fonds_de_roulement", "Fonds de roulement", "eur", "Ressources durables moins actif immobilisé. Positif : les investissements sont financés à long terme."),
    ("bfr", "Besoin en fonds de roulement", "eur", "Argent immobilisé par le décalage entre encaissements et paiements (fonds de roulement moins trésorerie nette)."),
    ("tresorerie_nette", "Trésorerie nette", "eur", "Disponibilités et placements, moins les découverts et concours bancaires courants."),
    ("liquidite_generale", "Liquidité générale", "ratio", "Actif circulant / dettes à moins d'un an. Sous 1, l'actif à court terme ne couvre pas les dettes proches."),
    ("liquidite_reduite", "Liquidité réduite (hors stocks)", "ratio", "La même mesure sans les stocks, plus longs à transformer en argent."),
    ("solvabilite", "Solvabilité", "pct", "Capitaux propres / total du bilan. Repère courant : au moins 20 %."),
    ("endettement", "Endettement financier", "pct", "Dettes financières / capitaux propres. Au-delà de 100 %, les prêteurs financent plus que les associés."),
    ("rentabilite_capitaux", "Rentabilité des capitaux propres", "pct", "Résultat net / capitaux propres : ce que rapporte l'argent des associés."),
]
STOCKS = ("stock_matieres", "stock_encours_biens", "stock_encours_services", "stock_produits", "stock_marchandises")
EMPRUNTS = ("emprunts_obligataires_convertibles", "autres_emprunts_obligataires", "emprunts_bancaires", "dettes_financieres_diverses")


def _own(saisis: list[dict] | None) -> list[dict]:
    """Comptes de la société elle-même, un par clôture : les comptes consolidés décrivent le groupe."""
    return _by_year([b for b in saisis or [] if b and b.get("type_bilan") != "K"])


def _total(p: dict, keys) -> float | None:
    vals = [p[k] for k in keys if p.get(k) is not None]
    return sum(vals) if vals else None


def _div(a, b, factor=1, digits=1):
    return round(a / b * factor, digits) if a is not None and b else None


def imbalance(p: dict) -> float | None:
    """Écart entre total de l'actif et total du passif, au-delà des arrondis. None : équilibré ou incalculable."""
    actif, passif = p.get("total_actif"), p.get("total_bilan")
    if actif is None or passif is None:
        return None
    gap = actif - passif
    return gap if abs(gap) > max(100, 0.001 * abs(passif)) else None


def read_year(b: dict) -> dict:
    p = b.get("postes") or {}
    cp, total = p.get("capitaux_propres"), p.get("total_bilan")
    fixed, current, short = p.get("actif_immobilise"), p.get("actif_circulant"), p.get("dettes_moins_un_an")
    debts = _total(p, EMPRUNTS)
    row = {"exercice": b.get("date_cloture"), "type_bilan": b.get("type_bilan"), "total_bilan": total, "actif_immobilise": fixed,
           "actif_circulant": current, "capitaux_propres": cp, "dettes_financieres": debts, "ecart_actif_passif": imbalance(p)}
    # Fonds de roulement : exige l'échéance des dettes (renvoi « à moins d'un an » de la liasse), jamais supposée
    fdr = None
    if None not in (cp, fixed, short, p.get("total_dettes")):
        durable = cp + (p.get("autres_fonds_propres") or 0) + (p.get("provisions") or 0) + max(0, p["total_dettes"] - short)
        fdr = durable - fixed
    cash = _total(p, ("disponibilites", "valeurs_mobilieres"))
    # Sans échéance des dettes publiée, l'absence de découvert n'est pas établie : trésorerie nette non calculée
    overdraft = p.get("concours_bancaires")
    net = cash - (overdraft or 0) if cash is not None and (overdraft is not None or short is not None) else None
    stocks = _total(p, STOCKS) or 0
    return {**row, "fonds_de_roulement": fdr, "tresorerie_nette": net, "bfr": fdr - net if None not in (fdr, net) else None,
            "liquidite_generale": _div(current, short, digits=2),
            "liquidite_reduite": _div(current - stocks if current is not None else None, short, digits=2),
            "solvabilite": _div(cp, total, 100),
            "endettement": _div(debts, cp, 100) if cp and cp > 0 else None,
            "rentabilite_capitaux": _div(p.get("resultat_net"), cp, 100) if cp and cp > 0 else None}


def _eur(v) -> str:
    return f"{v:,.0f} €".replace(",", " ")


def observations(rows: list[dict]) -> list[dict]:
    """Lecture en clair du dernier exercice et de son évolution. niveau : attention | favorable | neutre."""
    r, out = rows[-1], []

    def say(level, text):
        out.append({"niveau": level, "texte": text})

    if r["ecart_actif_passif"]:
        say("attention", f"L'actif et le passif publiés diffèrent de {_eur(abs(r['ecart_actif_passif']))} alors qu'ils doivent être égaux : "
                         "erreur de saisie probable, à contrôler sur le PDF déposé avant d'utiliser les autres chiffres.")
    fdr, net, cp = r["fonds_de_roulement"], r["tresorerie_nette"], r["capitaux_propres"]
    if fdr is not None and net is not None:
        if fdr < 0 and net < 0:
            say("attention", f"Fonds de roulement ({_eur(fdr)}) et trésorerie nette ({_eur(net)}) négatifs : une partie des investissements "
                             "est financée par des dettes à court terme.")
        elif fdr < 0:
            say("neutre", f"Fonds de roulement négatif ({_eur(fdr)}) mais trésorerie nette positive ({_eur(net)}) : habituel quand les clients "
                          "paient avant les fournisseurs (commerce de détail), à surveiller sinon.")
        elif net < 0:
            say("attention", f"Trésorerie nette négative ({_eur(net)}) malgré un fonds de roulement positif : le besoin d'exploitation dépasse "
                             "les ressources stables (clients qui tardent à payer, stocks).")
        else:
            say("favorable", f"Fonds de roulement ({_eur(fdr)}) et trésorerie nette ({_eur(net)}) positifs ou nuls : l'activité est financée "
                             "sans découvert.")
    if r["liquidite_generale"] is not None and r["liquidite_generale"] < 1:
        say("attention" if fdr is None or net is None or net < 0 else "neutre",
            f"Liquidité générale de {r['liquidite_generale']:.2f} : l'actif à court terme ne couvre pas les dettes à moins d'un an.".replace(".", ",", 1))
    if cp is not None and cp < 0:
        say("attention", f"Capitaux propres négatifs ({_eur(cp)}) : les pertes cumulées dépassent les apports des associés.")
    elif r["solvabilite"] is not None:
        if r["solvabilite"] < 20:
            say("attention", f"Capitaux propres limités à {r['solvabilite']:.0f} % du bilan : l'entreprise dépend surtout de ses créanciers.")
        elif r["solvabilite"] >= 40:
            say("favorable", f"Capitaux propres à {r['solvabilite']:.0f} % du bilan : structure peu dépendante des créanciers.")
    if r["endettement"] is not None and r["endettement"] > 100:
        say("attention", f"Dettes financières égales à {r['endettement']:.0f} % des capitaux propres.")
    if len(rows) >= 2 and _years_apart(rows[-2]["exercice"], r["exercice"]) == 1:
        a, b = rows[-2]["actif_immobilise"], r["actif_immobilise"]
        if a and b is not None and abs(b - a) >= max(50_000, 0.3 * a):
            say("neutre", f"Actif immobilisé passé de {_eur(a)} à {_eur(b)} en un an : "
                          + ("investissement, acquisition ou réévaluation" if b > a else "cession, amortissement ou dépréciation")
                          + ", à lire dans l'annexe des comptes.")
    return out


def reading(saisis: list[dict] | None, source_id: str | None = None, years: int = 5) -> dict | None:
    """Tableau de lecture et constats. None si aucun compte détaillé ne permet la lecture."""
    rows = [read_year(b) for b in _own(saisis)][-years:]
    rows = [r for r in rows if r["total_bilan"] is not None and r["capitaux_propres"] is not None]
    if not rows:
        return None
    return {"exercices": rows, "source_id": source_id, "observations": observations(rows),
            "lignes": [{"cle": k, "libelle": lib, "unite": u, "aide": aide} for k, lib, u, aide in LIGNES if any(r[k] is not None for r in rows)],
            "note": "Repères d'usage, variables selon le secteur : ils orientent la lecture et ne prouvent rien à eux seuls."}


# ------------------------------------------------------------------ signaux
# Petite entreprise (art. D. 123-200 C. com.) : seuils relevés pour les exercices ouverts à compter du 1er janvier 2024
SMALL = {"total_bilan": 7_500_000, "effectif": 50}
SMALL_BEFORE_2024 = {"total_bilan": 6_000_000, "effectif": 50}


def balance_flags(fb, ent, saisis: list[dict], headcount: int | None, sid) -> None:
    years = _own(saisis)
    for b in years[-3:]:
        gap = imbalance(b.get("postes") or {})
        if gap:
            p = b["postes"]
            fb.add("BILAN_DESEQUILIBRE", "financier", "low", 0.5,
                   f"{ent.label} : actif et passif différents de {_eur(abs(gap))} ({b['date_cloture'][:4]})",
                   f"Total de l'actif {_eur(p['total_actif'])}, total du passif {_eur(p['total_bilan'])} à la clôture du {b['date_cloture']}. Les deux "
                   "doivent être égaux. Une erreur de saisie de la liasse est l'explication la plus fréquente.",
                   ent, [{"exercice": b["date_cloture"], "total_actif": p["total_actif"], "total_passif": p["total_bilan"], "ecart": gap}], [sid])
    rows = [read_year(b) for b in years][-2:]
    if (len(rows) == 2 and _years_apart(rows[0]["exercice"], rows[1]["exercice"]) == 1
            and all(r["fonds_de_roulement"] is not None and r["tresorerie_nette"] is not None and r["fonds_de_roulement"] < 0
                    and r["tresorerie_nette"] < 0 for r in rows)):
        last = rows[-1]
        fb.add("TRESORERIE_NETTE_NEGATIVE", "financier", "medium", 0.6,
               f"{ent.label} : fonds de roulement et trésorerie nette négatifs deux exercices de suite",
               f"À la clôture du {last['exercice']}, fonds de roulement de {_eur(last['fonds_de_roulement'])} et trésorerie nette de "
               f"{_eur(last['tresorerie_nette'])} : des investissements durables sont financés par du crédit à court terme.",
               ent, [{k: r[k] for k in ("exercice", "fonds_de_roulement", "tresorerie_nette", "liquidite_generale")} for r in rows], [sid])
    # Compte de résultat déclaré confidentiel : option réservée aux petites entreprises. Le chiffre d'affaires étant masqué,
    # les deux critères visibles (bilan, effectif) doivent être dépassés deux exercices de suite.
    hidden = years[-2:]
    if (len(hidden) == 2 and all(b.get("code_confidentialite") == "2" for b in hidden) and headcount and headcount > 50
            and _years_apart(hidden[0]["date_cloture"], hidden[1]["date_cloture"]) == 1
            and all(((b.get("postes") or {}).get("total_bilan") or 0)
                    > (SMALL_BEFORE_2024 if b["date_cloture"] < "2024-12-31" else SMALL)["total_bilan"] for b in hidden)):
        fb.add("CONFIDENTIALITE_HORS_SEUILS", "transparence", "medium", 0.5,
               f"{ent.label} : compte de résultat confidentiel malgré une taille supérieure à celle d'une petite entreprise",
               "Cette option est réservée aux petites entreprises (art. L. 232-25 et D. 123-200 C. com. : deux des trois seuils non dépassés, "
               "bilan 7,5 M€, chiffre d'affaires 15 M€, 50 salariés). Le bilan et l'effectif connu dépassent ces seuils. "
               f"L'effectif vient de la tranche Sirene (au moins {headcount} salariés), souvent ancienne.",
               ent, [{"exercice": b["date_cloture"], "total_bilan": b["postes"]["total_bilan"], "effectif_minimum": headcount} for b in hidden], [sid])
