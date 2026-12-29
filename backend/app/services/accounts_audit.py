"""Audit des comptes annuels et actes déposés au RNE (INPI).

Deux niveaux d'analyse, tous deux déterministes et sourcés :
1. Comptes « saisis » (données structurées de la liasse fiscale, API INPI /bilans-saisis) :
   charges et produits exceptionnels, capitaux propres, confidentialité, durée d'exercice.
2. Texte des PDF déposés (comptes, rapports) : présence du rapport du commissaire aux comptes,
   opinion (certification, réserves, refus), mentions de dons / mécénat / libéralités, alerte.

Limites assumées : un PDF numérisé (image) n'a pas de texte exploitable sans OCR ; l'absence
d'une mention dans le texte n'est donc jamais présentée comme une certitude. Une signature
manuscrite ne peut pas être vérifiée automatiquement : seule la présence d'un bloc de signature
(« Fait à … », nom du signataire, signature électronique) est recherchée."""
from __future__ import annotations

import re
import unicodedata

from .page_store import MAX_AUDIT, SUFFIX, PageStore

# Seuils de désignation obligatoire d'un CAC (art. D. 221-5 C. com.) : 2 des 3 critères dépassés à la clôture.
# Relevés par le décret n° 2024-152 du 28 février 2024 pour les exercices ouverts à compter du 1er janvier 2024.
CAC_SEUILS = {"total_bilan": 5_000_000, "chiffre_affaires": 10_000_000, "effectif": 50}
CAC_SEUILS_AVANT_2024 = {"total_bilan": 4_000_000, "chiffre_affaires": 8_000_000, "effectif": 50}

# Codes de la liasse (pages 2050-2053 normal, 2033 simplifié) retenus
CODES_NORMAL = {
    "FJ": "chiffre_affaires", "HA": "produits_exc_gestion", "HB": "produits_exc_capital", "HD": "produits_exceptionnels",
    "HE": "charges_exc_gestion", "HF": "charges_exc_capital", "HH": "charges_exceptionnelles",
    "HI": "resultat_exceptionnel", "HN": "resultat_net", "DA": "capital_social", "DL": "capitaux_propres",
    "EE": "total_bilan", "GW": "resultat_courant",
    # Besoin en fonds de roulement et dettes (bilan 2050-2051)
    "BL": "stock_matieres", "BN": "stock_encours_biens", "BP": "stock_encours_services", "BR": "stock_produits",
    "BT": "stock_marchandises", "BX": "creances_clients", "BZ": "autres_creances", "CF": "disponibilites",
    "DU": "emprunts_bancaires", "DX": "dettes_fournisseurs", "DY": "dettes_fiscales_sociales", "EA": "autres_dettes",
    # Argent public, distributions et financements d'associés
    "FO": "subventions_exploitation", "DJ": "subventions_investissement", "DK": "provisions_reglementees",
    # Cohérence entre exercices et charges
    "DD": "reserve_legale", "DE": "reserves_statutaires", "DF": "reserves_reglementees", "DG": "autres_reserves",
    "DH": "report_a_nouveau", "DI": "resultat_bilan", "FW": "charges_externes", "FY": "salaires",
    # Équilibre et échéances du bilan (lecture guidée, services/balance_reading.py)
    "BJ": "actif_immobilise", "CJ": "actif_circulant", "CO": "total_actif", "CD": "valeurs_mobilieres", "DO": "autres_fonds_propres",
    "DR": "provisions", "DS": "emprunts_obligataires_convertibles", "DT": "autres_emprunts_obligataires", "EC": "total_dettes",
    "EG": "dettes_moins_un_an", "EH": "concours_bancaires",
    "DB": "primes_emission", "DV": "dettes_financieres_diverses", "GJ": "produits_participations",
}
CODES_SIMPLIFIE = {"232": "total_produits_exploitation", "226": "subventions_exploitation", "290": "produits_exceptionnels",
                   "300": "charges_exceptionnelles", "310": "resultat_net", "120": "capital_social",
                   "142": "capitaux_propres", "180": "total_bilan"}
# Colonne de l'exercice N selon la page (doc. INPI API comptes annuels v4)
COLONNE_N = {"01": "m3", "02": "m1", "03": "m3", "04": "m1"}

CONFIDENTIALITE = {
    "0": None, "1": "Comptes déclarés confidentiels (seule l'identité est publiée)",
    "2": "Compte de résultat non publié (confidentialité partielle)",
    "3": "Publication simplifiée", "4": "Rapport du commissaire aux comptes déclaré confidentiel",
}


def _num(v):
    if v in (None, ""):
        return None
    try:
        return float(str(v).replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def reduce_bilan_saisi(item: dict) -> dict:
    """Réduit un bilan saisi INPI (plusieurs centaines de postes) aux postes utiles."""
    bs = item.get("bilanSaisi") or {}
    bilan = bs.get("bilan") or {}
    ident = bilan.get("identite") or {}
    type_bilan = bs.get("typeBilan") or ident.get("codeTypeBilan")
    codes = CODES_SIMPLIFIE if type_bilan in ("S", "AS") else CODES_NORMAL
    postes = {}
    for page in (bilan.get("detail") or {}).get("pages") or []:
        col = COLONNE_N.get(str(page.get("numero", "")).zfill(2), "m1")
        for l in page.get("liasses") or []:
            name = codes.get(str(l.get("code")))
            if name and name not in postes:
                val = _num(l.get(col))
                if val is None and col != "m1":
                    val = _num(l.get("m1"))
                    if val is not None and col == "m3" and codes is CODES_NORMAL and str(page.get("numero", "")).zfill(2) == "01":
                        val -= _num(l.get("m2")) or 0  # actif : net absent, brut moins amortissements
                if val is not None:
                    postes[name] = val
    conf = str(ident.get("codeConfidentialite") if ident.get("codeConfidentialite") is not None else "")
    return {
        "id": item.get("id"),
        "date_cloture": bs.get("dateCloture") or ident.get("dateClotureExercice"),
        "date_depot": item.get("dateDepot") or ident.get("dateDepot"),
        "type_bilan": type_bilan,
        "duree_mois": _num(ident.get("dureeExerciceN")),
        "code_confidentialite": conf or None,
        "confidentialite": CONFIDENTIALITE.get(conf),
        "code_saisie": ident.get("codeSaisie"),
        "postes": postes,
    }


# ------------------------------------------------------------------ analyse du texte des PDF
def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return re.sub(r"\s+", " ", s)


PATTERNS = {
    "rapport_cac": [r"rapport (general )?du commissaire aux comptes", r"rapport des commissaires aux comptes",
                    r"rapport du commissaire aux comptes sur les comptes annuels",
                    r"commissaire aux comptes.{0,60}certifions", r"nous certifions que les comptes annuels"],
    "certification_sans_reserve": [r"nous certifions que les comptes annuels sont,? au regard"],
    "reserve": [r"sous la reserve", r"certifions,? sous reserve", r"a l'exception (des incidences|du point)",
                r"fondement de l'opinion avec reserve", r"opinion avec reserve"],
    "refus": [r"refus de certifier", r"refusons de certifier", r"impossibilite de certifier",
              r"nous ne sommes pas en mesure de certifier", r"impossibilite d'exprimer une opinion",
              r"opinion defavorable", r"ne sont pas, au regard des regles"],
    "continuite": [r"incertitude significative liee a (des evenements ou a des circonstances susceptibles de mettre en cause )?la continuite",
                   r"procedure d'alerte", r"continuite d'exploitation.{0,80}(incertitude|doute)"],
    "dons": [r"\bdons?\b(?! de soi)", r"mecenat", r"liberalites?", r"abandons? de creances?", r"\bdonations?\b",
             r"subventions? accordees?"],
    "signature": [r"\bfait a [a-z\- ]{2,40},? le", r"\bsigne(e)? (electroniquement|par)\b", r"signature electronique",
                  r"le commissaire aux comptes\s*:?\s*[a-z]", r"\bsigne le\b"],
    "conventions": [r"conventions? reglementees?"],
    "comptes_courants": [r"comptes? courants? d'associes?"],
    "compte_courant_debiteur": [
        r"comptes? courants?(?: d['’]associes?)? debiteurs?",
        r"(?:avances?|prets?)(?: et (?:avances?|credits?))? (?:consentie?s?|accordee?s?|allouee?s?) (?:a|au|aux) "
        r"(?:dirigeants?|gerante?s?|presidente?|associes?|administrateurs?|membres des organes)"],
}
# Mentions d'une rubrique vide ou d'un rappel de la loi : elles ne constatent rien
NEGATED = re.compile(r"\bneant\b|\baucune?s?\b|sans objet|non applicable|\bpas de\b|interdi|\bn['’](?:a|ont) ")
_COMPILED = {k: [re.compile(p) for p in v] for k, v in PATTERNS.items()}


def _excerpt(text: str, m: re.Match, width: int = 160) -> str:
    a, b = max(0, m.start() - width), min(len(text), m.end() + width)
    return ("…" if a else "") + text[a:b].strip() + ("…" if b < len(text) else "")


PARTICIPATION_HEAD = re.compile(r"filiales et participations|liste des filiales|titres de participation|participations? detenues?|"
                                r"inventaire des titres|societes? (?:liees|apparentees)|entreprises liees")
SIREN_RE = re.compile(r"(?<![\d])(\d{3}[ .]?\d{3}[ .]?\d{3})(?![\d])")
LEGAL_FORM = re.compile(r"\b(SAS|SASU|SARL|EURL|SCI|SNC|SCA|SC|SA|SCP|SELARL|SELAS|GIE|HOLDING|FINANCIERE|SOCIETE|STE)\b")


def luhn_ok(num: str) -> bool:
    """Un SIREN valide respecte la clé de Luhn : écarte la plupart des montants à 9 chiffres."""
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


def find_participations(pages: list[str]) -> dict:
    """Pages évoquant les filiales et participations : SIREN cités et lignes ressemblant à des dénominations.
    Ce sont des candidats : le rapprochement avec le registre se fait ensuite (SIREN ou nom exact)."""
    hits, sirens, names = [], [], []
    for i, raw in enumerate(pages):
        t = _norm(raw or "")
        m = PARTICIPATION_HEAD.search(t)
        if not m:
            continue
        hits.append({"page": i + 1, "extrait": _excerpt(t, m, 220)})
        block = (raw or "") + "\n" + (pages[i + 1] if i + 1 < len(pages) else "")
        for sm in SIREN_RE.finditer(block):
            num = re.sub(r"\D", "", sm.group(1))
            if num not in sirens and not num.startswith("000") and luhn_ok(num):
                sirens.append(num)
        for line in block.splitlines():
            line = re.sub(r"\s+", " ", line).strip(" .:;-")
            if not 3 <= len(line) <= 80:
                continue
            words = [w for w in re.findall(r"[A-Za-zÀ-ÿ&'\-]+", line) if len(w) > 1]
            upper = [w for w in words if w.isupper()]
            if len(upper) >= 1 and LEGAL_FORM.search(line.upper()) and len(upper) >= len(words) / 2:
                name = re.split(r"\s{2,}|\s\d", line)[0].strip(" .:;-")
                if len(name) >= 3 and name not in names:
                    names.append(name)
        if len(hits) >= 6:
            break
    return {"pages": hits, "sirens": sirens[:30], "noms": names[:30]}


def analyze_pdf_text(pages: list[str]) -> dict:
    """Recherche les marqueurs dans le texte extrait (page par page)."""
    found: dict[str, list] = {k: [] for k in PATTERNS}
    chars = 0
    for i, raw in enumerate(pages, start=1):
        t = _norm(raw or "")
        chars += len(t)
        for key, regs in _COMPILED.items():
            if len(found[key]) >= 6:
                continue
            for r in regs:
                for m in r.finditer(t):
                    if key == "compte_courant_debiteur" and NEGATED.search(t[max(0, m.start() - 80):m.end() + 80]):
                        continue
                    found[key].append({"page": i, "extrait": _excerpt(t, m)})
                    if len(found[key]) >= 6:
                        break
                if len(found[key]) >= 6:
                    break
    return {
        "pages": len(pages),
        "caracteres": chars,
        "texte_exploitable": chars >= 300 and chars / max(len(pages), 1) >= 80,
        "marqueurs": {k: v for k, v in found.items() if v},
        "participations": find_participations(pages),
    }


def extract_pdf(path: str, max_pages: int = MAX_AUDIT, store: PageStore | None = None) -> dict:
    """Extraction texte page par page (pypdf, sans OCR), plus détection d'une signature électronique.
    Les pages présentes dans `store` ne sont pas extraites de nouveau ; si toutes y sont, le PDF n'est pas ouvert."""
    from pypdf import PdfReader

    store = store or PageStore()
    if not store.complete(accounts=True):
        with open(path, "rb") as f:
            reader = PdfReader(f)
            store.total = len(reader.pages)
            for i in range(min(store.total, max_pages)):
                if store.text(i + 1) is None:
                    try:
                        store.set_text(i + 1, reader.pages[i].extract_text() or "")
                    except Exception:  # page illisible : on continue
                        store.set_text(i + 1, "")
            try:
                fields = reader.get_fields() or {}
                store.signature = any((f or {}).get("/FT") == "/Sig" for f in fields.values())
            except Exception:
                store.signature = False
        store.changed = True
        store.save()
    pages = [store.text(n) or "" for n in range(1, min(store.total, max_pages) + 1)]
    out = analyze_pdf_text(pages)
    out["pages_total"] = store.total
    out["pages_analysees"] = len(pages)
    out["signature_numerique"] = bool(store.signature)
    return out


def cac_thresholds_exceeded(total_bilan, ca, effectif, cloture: str | None = None) -> list[str]:
    """Seuils dépassés à la clôture donnée (AAAA-MM-JJ) ; sans date, seuils actuels."""
    seuils = CAC_SEUILS_AVANT_2024 if cloture and str(cloture)[:10] < "2024-12-31" else CAC_SEUILS
    over = []
    if total_bilan and total_bilan > seuils["total_bilan"]:
        over.append(f"total bilan {total_bilan:,.0f} € > {seuils['total_bilan'] // 1_000_000} M€".replace(",", " "))
    if ca and ca > seuils["chiffre_affaires"]:
        over.append(f"chiffre d'affaires {ca:,.0f} € > {seuils['chiffre_affaires'] // 1_000_000} M€".replace(",", " "))
    if effectif and effectif > seuils["effectif"]:
        over.append(f"effectif ≈ {effectif:.0f} > {seuils['effectif']}")
    return over


def extract_pdf_isolated(path: str, max_pages: int = MAX_AUDIT, mem_limit_mb: int = 220, timeout: int = 90) -> dict:
    """Extraction dans un processus séparé, plafonné en mémoire et en temps : un PDF pathologique
    fait échouer cette étape seulement, jamais le serveur. Les pages extraites sont écrites dans path + SUFFIX."""
    import json
    import subprocess
    import sys

    from .memory import heavy

    def limit():
        import resource

        b = mem_limit_mb * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (b, b))

    with heavy():
        proc = subprocess.run(
            [sys.executable, "-m", "app.services.accounts_audit", path, str(max_pages)],
            capture_output=True, timeout=timeout, preexec_fn=limit, cwd=__file__.rsplit("/app/", 1)[0],
        )
    if proc.returncode != 0:
        raise RuntimeError(f"extraction PDF impossible (code {proc.returncode}) : {proc.stderr.decode(errors='replace')[-200:]}")
    return json.loads(proc.stdout)


if __name__ == "__main__":
    import json
    import sys

    print(json.dumps(extract_pdf(sys.argv[1], int(sys.argv[2]), PageStore(sys.argv[1] + SUFFIX)), ensure_ascii=False))


def bfr_series(saisis: list[dict]) -> list[dict]:
    """Série du BFR d'exploitation et des dettes fiscales et sociales à partir des comptes saisis (liasse normale)."""
    out = []
    for b in sorted(filter(None, saisis or []), key=lambda x: x.get("date_cloture") or ""):
        p = b.get("postes") or {}
        if b.get("type_bilan") not in ("C", None) or "dettes_fiscales_sociales" not in p:
            continue
        stocks = sum(p.get(k) or 0 for k in ("stock_matieres", "stock_encours_biens", "stock_encours_services",
                                             "stock_produits", "stock_marchandises"))
        actif = stocks + (p.get("creances_clients") or 0) + (p.get("autres_creances") or 0)
        passif = (p.get("dettes_fournisseurs") or 0) + (p.get("dettes_fiscales_sociales") or 0) + (p.get("autres_dettes") or 0)
        ca = p.get("chiffre_affaires")
        out.append({
            "exercice": b.get("date_cloture"), "bfr": actif - passif, "stocks": stocks,
            "creances_clients": p.get("creances_clients"), "dettes_fournisseurs": p.get("dettes_fournisseurs"),
            "dettes_fiscales_sociales": p.get("dettes_fiscales_sociales"), "chiffre_affaires": ca,
            "bfr_jours_ca": round((actif - passif) / ca * 365) if ca else None,
            "dfs_pct_ca": round(p["dettes_fiscales_sociales"] / ca * 100, 1) if ca else None,
        })
    return out


def _by_year(saisis: list[dict]) -> list[dict]:
    """Un bilan par date de clôture (le dépôt le plus récent l'emporte), dans l'ordre chronologique."""
    best: dict[str, dict] = {}
    for b in filter(None, saisis or []):
        k = b.get("date_cloture")
        if k and (k not in best or (b.get("date_depot") or "") >= (best[k].get("date_depot") or "")):
            best[k] = b
    return [best[k] for k in sorted(best)]


def _cp_hors_subventions(p: dict):
    """Capitaux propres hors subventions d'investissement et provisions réglementées, qui varient sans distribution."""
    if p.get("capitaux_propres") is None:
        return None
    return p["capitaux_propres"] - (p.get("subventions_investissement") or 0) - (p.get("provisions_reglementees") or 0)


def flows_series(saisis: list[dict]) -> list[dict]:
    """Argent public reçu, distributions estimées et financements d'associés, exercice par exercice.

    Distribution estimée de l'exercice N = capitaux propres N-1 + résultat N − capitaux propres N (hors subventions
    d'investissement et provisions réglementées). C'est le montant sorti des capitaux propres sans passer par le
    résultat : dividendes le plus souvent, mais aussi réduction de capital ou imputation de pertes antérieures.
    L'estimation n'est donnée que si les deux exercices se suivent et durent 12 mois ; une variation du capital
    ou des primes la rend indicative (apport ou réduction de capital simultanés)."""
    rows, prev = [], None
    for b in _by_year(saisis):
        p = b.get("postes") or {}
        ca = p.get("chiffre_affaires") or p.get("total_produits_exploitation")
        tb = p.get("total_bilan")
        row = {
            "exercice": b.get("date_cloture"), "type_bilan": b.get("type_bilan"), "chiffre_affaires": ca,
            "resultat_net": p.get("resultat_net"), "capitaux_propres": p.get("capitaux_propres"), "total_bilan": tb,
            "subventions_exploitation": p.get("subventions_exploitation"),
            "subventions_pct_ca": round(p["subventions_exploitation"] / ca * 100, 1) if p.get("subventions_exploitation") and ca else None,
            "subventions_investissement": p.get("subventions_investissement"),
            "dettes_financieres_diverses": p.get("dettes_financieres_diverses"),
            "dfd_pct_bilan": round(p["dettes_financieres_diverses"] / tb * 100, 1) if p.get("dettes_financieres_diverses") and tb else None,
            "produits_participations": p.get("produits_participations"),
            "distribution_estimee": None, "distribution_indicative": False, "resultat_precedent": None,
        }
        if prev is not None:
            pp = prev.get("postes") or {}
            cp0, cp1, rn = _cp_hors_subventions(pp), _cp_hors_subventions(p), p.get("resultat_net")
            consecutive = _years_apart(prev.get("date_cloture"), b.get("date_cloture")) == 1
            normal = (b.get("duree_mois") in (None, 12)) and (prev.get("duree_mois") in (None, 12))
            if None not in (cp0, cp1, rn) and consecutive and normal:
                dist = cp0 + rn - cp1
                row["distribution_estimee"] = round(dist) if dist > 0 else 0
                row["resultat_precedent"] = pp.get("resultat_net")
                moved = any(abs((p.get(k) or 0) - (pp.get(k) or 0)) > 1 for k in ("capital_social", "primes_emission"))
                row["distribution_indicative"] = moved
        rows.append(row)
        prev = b
    return rows


def _years_apart(a: str | None, b: str | None) -> int | None:
    try:
        return int(str(b)[:4]) - int(str(a)[:4])
    except (TypeError, ValueError):
        return None
