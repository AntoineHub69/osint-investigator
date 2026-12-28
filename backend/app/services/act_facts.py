"""Faits tirés du texte des actes déposés : ce qu'un enquêteur relève en ouvrant les PDF d'un registre.

- associés et répartition du capital (préambule d'une cession, statuts, liste des souscripteurs, feuille de présence) ;
- cessions de titres : cédant, cessionnaire, nombre, prix, même quand ils sont dans des articles différents ;
- nominations, renouvellements, démissions et fins de mandat, avec la fonction et la durée ;
- apports en nature, valeur retenue et intervention d'un commissaire aux apports ;
- autres mandats déclarés par les dirigeants dans les rapports annuels ;
- sociétés citées (SIREN), filiales avec la quote-part détenue ;
- mentions d'alerte (capitaux propres négatifs, prorogation de délai, clause de rachat, caution…).

Tout est déterministe (expressions régulières), rattaché à une page et à un extrait. Même règle que pour les
opérations sur le capital : un fait dont les mots clés viennent d'une ligne manuscrite ou mal reconnue est
« à vérifier » et ne crée jamais de lien. Les adresses personnelles ne sont pas relevées ; de la date de naissance,
seuls le mois et l'année sont conservés, comme au registre."""
from __future__ import annotations

import re
from bisect import bisect_right

from .ocr import LINE_MIN_CONF, NUM, SIREN_RE, Page, fold, luhn_ok, sentence_ends, to_number

UP = "A-ZÀ-ÖØ-Þ"
LOW = "a-zà-öø-ÿ"
WORD = rf"[{UP}][{UP}{LOW}'’\-]*"
CIV = r"(?:Monsieur|Madame|Mademoiselle|Mme|Mlle|M\.|MM\.)"
PARTICLE = r"(?:de|du|des|la|le|d['’]|van|von|el|ben)"
SP = r"(?:[ \t]+\n?|\n)[ \t]*"  # espace ou simple retour à la ligne, jamais un changement de paragraphe
PERSON = rf"(?P<civ>{CIV}){SP}(?P<nom>{WORD}(?:,?{SP}(?:{PARTICLE}{SP})*{WORD}){{1,14}})"
PERSON_RE = re.compile(PERSON)
FORMS = r"(?:SASU|SAS|SARL|EURL|SCI|SNC|SCA|SCP|SELARL|SELAS|SA|GIE)"
FORMS_DOT = r"(?:S\.A\.S\.?|S\.A\.R\.L\.?|S\.C\.I\.?|S\.A\.)"
COMPANY = rf"(?:(?:{FORMS}|{FORMS_DOT}|[Ss]ociété)\s+(?:DE\s+|dénommée\s+)?[«\"]?\s*(?P<soc>{WORD}(?:{SP}(?:(?:de|du|des|la|le|les|aux|et|&){SP})*(?:d['’])?{WORD}){{0,7}}))"
COMPANY_RE = re.compile(COMPANY)
CAPS_COMPANY_RE = re.compile(rf"(?P<soc>[{UP}][{UP}0-9&'’\-]+(?:\s+[{UP}0-9&'’\-]+){{0,6}})\s+{FORMS}\b")
LEGAL_FORM_LINE = re.compile(r"\n\s*(?:Société (?:par actions|à responsabilité|anonyme|civile|en nom)|S\.?A\.?S\.?\b|S\.?A\.?R\.?L)", re.I)
# Mots en capitales qui suivent un nom sans en faire partie (« DUPONT, Président… », « MARTIN, Français »)
NOT_NAME = {"francais", "francaise", "president", "presidente", "vice-president", "membre", "directeur", "directrice", "gerant", "gerante",
            "monsieur", "madame", "mademoiselle", "mme", "mlle", "capital", "ensemble", "ne", "nee", "demeurant", "associe", "associee",
            "liquidateur", "commissaire", "en", "pour", "cette", "article", "resolution", "premiere", "deuxieme", "le", "ci", "total",
            "assoqcie", "representant", "sas", "sarl", "sci", "sa", "conseil", "directoire", "prise", "election", "nomination", "pdg"}
MONTHS = {m: i for i, m in enumerate(("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre",
                                      "octobre", "novembre", "decembre"), 1)}
DATE = r"(\d{1,2})\s*(?:er|°)?\s*[ /.\-]\s*(janvier|fevrier|mars|avril|mai|juin|juillet|aout|septembre|octobre|novembre|decembre|\d{1,2})\s*[ /.\-]\s*(\d{4}|\d{2})(?!\d)"
DATE_RE = re.compile(DATE)
WORD_NUM = {w: i for i, w in enumerate(("un", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix", "onze", "douze",
                                        "treize", "quatorze", "quinze", "seize"), 1)} | {"vingt": 20, "trente": 30, "quarante": 40,
                                                                                         "cinquante": 50, "cent": 100, "mille": 1000}
COUNT = rf"(?:{NUM}|{'|'.join(WORD_NUM)})"
TITRES = r"(parts?|actions?|titres?)"
FUNCTIONS = (r"(?:president|vice[- ]president|membre)(?: et membre)? du (?:conseil de surveillance|conseil d.administration|directoire|comite de direction)|"
             r"commissaires? aux comptes(?: (?:titulaire|suppleant))?|directeurs? general(?:e)?(?: delegue(?:e)?)?|administrateurs?|"
             r"administratrice|co-?gerante?|gerante?|liquidateur|president(?:e)?|membres? du directoire|representant permanent")
FUNC_RE = re.compile(rf"\b({FUNCTIONS})\b")

ALERTS = [
    ("capitaux_propres_negatifs", "Capitaux propres négatifs", r"capitaux propres[^.]{0,60}(?:solde negatif|negatifs?)[^.]{0,80}"),
    ("moitie_capital", "Capitaux propres inférieurs à la moitié du capital", r"(?:actif net|capitaux propres)[^.]{0,60}inferieurs? a la moitie du capital"),
    ("prorogation", "Délai d'approbation des comptes prorogé par le tribunal", r"ordonnance (?:en|de) prorogation de delai|prorogeons jusqu"),
    ("dissolution", "Dissolution décidée", r"(?:assemblee generale|associe unique|les associes)[^.]{0,160}\bdecide(?:nt)?\b[^.]{0,60}dissolution(?: anticipee)? de la societe"),
    ("clause_rachat", "Clause de revente ou de rachat des titres", r"s.engage a (?:re)?vendre ses (?:parts|actions)[^.]{0,120}"),
    ("compte_courant", "Sommes versées en compte courant d'associé",
     r"(?:rembours\w+|versees?)[^.]{0,120}(?:sommes[^.]{0,60}compte courant|(?:au|en) compte courant)[^.]{0,30}"),
    ("limitation_pouvoirs", "Pouvoirs du dirigeant limités par les statuts",
     r"(?:gerante?s?|president|directeur general)[^.;]{0,120}\bne (?:peut|peuvent|pourra|pourront)\b[^.;]{0,120}(?:sans|qu.avec|qu.apres)[^.;]{0,60}(?:autorisation|accord|decision)[^.;]{0,120}"),
    ("caution", "Caution ou garantie donnée", r"cautions? donnee[^.]{0,160}"),
    ("loyer", "Loyer ou bail cité", r"[^.;]{0,120}\b(?:loyers?|bail commercial|location[- ]gerance|sous[- ]location)\b[^.;]{0,220}"),
    ("convention", "Convention ou prestations avec une société liée",
     r"[^.;]{0,120}\b(?:convention (?:de (?:tresorerie|prestations?|management|gestion|compte courant)|d.(?:animation|assistance))|management fees)\b[^.;]{0,220}"),
    ("demission_deces", "Décès d'un dirigeant mentionné", r"\bdecede(?:e)? le " + DATE),
]
ALERTS = [(k, label, re.compile(r)) for k, label, r in ALERTS]
PROPERTY_RE = re.compile(r"proprietaire d.un (?:bien|ensemble) immobilier[^.;]{0,60}(?:acquis|achete)[^;]{0,40}?" + DATE + r"[\s,]*(?:et )?(?:sis|situe)e? a ([^.;]{5,120}?)(?=\n\n|ceci|[.;]|$)")


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip(" -_+*.,;:«»\"")


def _count(s: str) -> int | None:
    s = s.strip().lower()
    if s in WORD_NUM:
        return WORD_NUM[s]
    v = to_number(s)
    return int(v) if v is not None and v == int(v) and v > 0 else None


def parse_date(folded: str) -> str | None:
    m = DATE_RE.search(folded)
    if not m:
        return None
    day, mon, year = int(m.group(1)), m.group(2), int(m.group(3))
    month = MONTHS.get(mon) or (int(mon) if mon.isdigit() else 0)
    if year < 100:
        year += 2000 if year < 50 else 1900
    if not (1 <= day <= 31 and 1 <= month <= 12 and 1850 <= year <= 2100):
        return None
    return f"{year:04d}-{month:02d}-{day:02d}"


class ActText:
    """Pages mises bout à bout (un tableau d'associés est souvent coupé par un saut de page), avec pour chaque
    position la page et la qualité de lecture."""

    def __init__(self, pages: list[Page]):
        self.pages, self.starts, parts, pos = pages, [], [], 0
        for p in pages:
            self.starts.append(pos)
            parts.append(p.text + "\n\n")
            pos += len(p.text) + 2
        self.text = "".join(parts)
        folded = fold(self.text).replace("’", "'")
        self.folded = re.sub(r"(?<!\n)\n(?!\n)", " ", folded)  # même longueur ; les paragraphes restent séparés

    def locate(self, pos: int) -> tuple[Page, int]:
        i = max(0, bisect_right(self.starts, pos) - 1)
        return self.pages[i], pos - self.starts[i]

    def ref(self, a: int, b: int, *spans: tuple[int, int]) -> dict:
        """Page, extrait et statut de lecture ; `spans` : passages (noms, nombres) dont dépend le fait."""
        page, _ = self.locate(a)
        confs, uncertain = [], False
        for s, e in spans or ((a, b),):
            for i in range(s, min(e, len(self.text))):
                pg, off = self.locate(i)
                if off < len(pg.conf) and not self.text[i].isspace():
                    confs.append(pg.conf[off])
                    uncertain |= pg.status[off] == "incertain"
        mean = sum(confs) / len(confs) if confs else 0.0
        ok = not uncertain and mean >= LINE_MIN_CONF
        return {"page": page.number, "lecture": page.origine, "confiance": round(mean), "statut": "lu" if ok else "a_verifier",
                "extrait": _clean(self.text[max(0, a - 20):b + 60])[:500]}


# ------------------------------------------------------------------ personnes et sociétés
def split_name(raw: str) -> tuple[str, str]:
    """« Jean Paul Michel MARTIN » -> (MARTIN, « Jean Paul Michel »). Sans capitales : dernier mot = nom."""
    toks = _clean(raw).replace(",", " ").split()
    cut = next((i for i, t in enumerate(toks) if i >= 2 and (fold(t) in NOT_NAME and toks[i - 1].lower() not in ("de", "du") or re.match(r"(?i)l['’]", t))), None)
    toks = toks[:cut]
    upper = [i for i, t in enumerate(toks) if len(t) > 1 and t.upper() == t]
    if upper and upper[0] > 0:
        k = upper[0]
        while k > 1 and toks[k - 1].lower() in ("de", "du", "des", "la", "le"):
            k -= 1
        return " ".join(toks[k:]).upper(), " ".join(toks[:k])
    return toks[-1].upper(), " ".join(toks[:-1])


def person(raw: str) -> dict:
    nom, prenoms = split_name(raw)
    return {"type": "personne", "nom": nom, "prenoms": prenoms, "label": f"{prenoms} {nom}".strip()}


def _company(name: str, siren: str | None = None) -> dict:
    return {"type": "societe", "label": _clean(name), "siren": siren}


def _siren_in(s: str, owner: str | None = None) -> str | None:
    for m in SIREN_RE.finditer(s):
        num = re.sub(r"\D", "", m.group(1))
        if num != owner and not num.startswith("000") and luhn_ok(num):
            return num
    return None


def first_party(s: str, owner: str | None = None) -> dict | None:
    """Première partie (personne ou société) décrite dans un bloc de texte."""
    form = LEGAL_FORM_LINE.search(s)
    p = PERSON_RE.search(s)
    if form and (not p or form.start() < p.start()):
        lines = [x for x in s[:form.start()].splitlines() if len(_clean(x)) >= 3]
        if lines:
            return _company(lines[-1], _siren_in(s, owner))
    c = COMPANY_RE.search(s)
    if c and (not p or c.start() < p.start()):
        return _company(c.group("soc"), _siren_in(s, owner))
    return person(p.group("nom")) if p else None


def civil_status(act: ActText) -> list[dict]:
    """Mois de naissance et nom d'épouse : servent au rapprochement avec le registre et entre actes."""
    out = {}
    for m in re.finditer(r"\bnee? (?:a [^.;]{2,60}? )?le " + DATE, act.folded):
        fem = act.folded[m.start():m.start() + 3] == "nee"
        back = max(0, m.start() - 600)
        cands = [p for p in PERSON_RE.finditer(act.text, back, m.start())
                 if p.group("civ").startswith(("Madame", "Mademoiselle", "Mme", "Mlle")) == fem
                 and not re.search(r"(?:epouse|epoux)(?: de)?\s*$", act.folded[max(0, p.start() - 14):p.start()])]
        if not cands:
            continue
        p = cands[-1]
        who = person(p.group("nom"))
        between = act.text[p.end():m.start()]
        sp = re.search(rf"épouse\s+de\s+{PERSON}", between) if fem else None
        born = parse_date(act.folded[m.start():m.end()])
        out.setdefault((who["nom"], who["prenoms"].split()[0] if who["prenoms"] else ""), {
            **who, "naissance": born[:7] if born else None, "conjoint_nom": split_name(sp.group("nom"))[0] if sp else None,
            **act.ref(p.start(), m.end(), (p.start("nom"), p.end("nom")), (m.start(), m.end()))})
    return list(out.values())


def _same(a: dict, b: dict) -> bool:
    return key_of(a) == key_of(b) or bool(a.get("siren") and a.get("siren") == b.get("siren"))


def key_of(p: dict) -> str:
    if p["type"] == "societe":
        k = re.sub(rf"\b({FORMS.lower()[3:-1]}|societe)\b", " ", fold(p["label"]))
        return "s:" + re.sub(r"[^a-z0-9]+", " ", k).strip()
    first = fold(p.get("prenoms") or "").split()
    return f"p:{re.sub(r'[^a-z]', '', fold(p['nom']))}|{first[0] if first else ''}"


# ------------------------------------------------------------------ capital
HOLDER = rf"(?:{PERSON}|{COMPANY}|(?P<nu>{WORD}(?:[ ]+{WORD}){{1,3}}))"
DETIENT_RE = re.compile(rf"{HOLDER}\s+(?:détient|détiennent|possède|est propriétaire de)\s+(?P<n>{NUM})\s*(?P<t>parts?|actions?)")
NUMEROTE_RE = re.compile(rf"(?m)^[\W_]*{HOLDER}\W+(?P<n>{NUM})\s+(?P<t>parts?|actions?)\s+numérotées?\s+de\s+(?P<a>\d[\d ]*)\s+à\s+(?P<b>\d[\d ]*\d|\d)(?:\W+ci\s+(?P<ci>\d+))?")
# Rédaction courante des statuts : « - Monsieur X, à concurrence de 60 parts »
CONCURRENCE_RE = re.compile(rf"(?m)^[\W_]*(?:à\s+)?(?:{PERSON}|{COMPANY})\s*[,:]?\s*(?:à concurrence de|à hauteur de|titulaire de|propriétaire de|détenteur de|:|\.{{3,}})\s*"
                            rf"(?P<n>{NUM})\s*(?P<t>parts?|actions?)\b(?:\s+sociales?)?(?:\W+numérotées?\s+de\s+(?P<a>\d[\d ]*)\s+à\s+(?P<b>\d[\d ]*\d|\d))?")
SUBSCRIBER_RE = re.compile(rf"(?m)^[^\n]{{0,8}}?{PERSON}\s+(?P<n>\d[\d.]*)\s+\d[\d.,]*(?:\s+\d[\d.,]*)?\s*$")
SOLE_RE = re.compile(rf"{PERSON}(?P<mid>[\s\S]{{0,160}}?)[Pp]ropriétaire de la totalité des (?P<n>{NUM}) (?P<t>parts|actions)")
PRESENT_RE = re.compile(rf"(?m)^[\W_]*(?:{PERSON}|(?P<soc>[{UP}][{UP}0-9&'’\- ]{{2,50}}?)(?:\s+{FORMS})?)\s*,\s*(?:associée?|actionnaire)\b")
TOTAL_RE = re.compile(rf"(?:divise|constitue|compose|reparti)e?\s+(?:en|de)\s+({NUM})\s+(?:parts|actions)|les ({NUM}) (?:parts|actions) formant le capital"
                      rf"|({NUM}) actions formant le capital")
ROLE_WORDS = ("cedant", "cessionnaire", "soussigne", "associe", "president", "gerant", "ensemble", "total")


def _holder(m: re.Match) -> dict | None:
    g = m.groupdict()
    if g.get("civ"):
        return person(g["nom"])
    if g.get("soc"):
        return _company(g["soc"])
    nu = g.get("nu")
    if not nu or any(w in fold(nu) for w in ROLE_WORDS):
        return None
    return person(nu)


def _quantity(m: re.Match) -> int | None:
    """Nombre de titres, recoupé avec la numérotation et la colonne « ci » (l'OCR confond parfois 10 et 40)."""
    g = m.groupdict()
    n = _count(g["n"])
    votes = [n]
    if g.get("a") and g.get("b"):
        a, b = int(g["a"].replace(" ", "")), int(g["b"].replace(" ", ""))
        votes.append(b - a + 1 if b >= a else None)
    if g.get("ci"):
        votes.append(int(g["ci"]))
    good = [v for v in votes if v]
    return max(set(good), key=lambda v: (good.count(v), v == n)) if good else None


def cap_tables(act: ActText) -> list[dict]:
    """Répartitions du capital dans l'ordre du document. Une même personne citée à nouveau ouvre un nouveau tableau."""
    hits = []
    for method, rx in (("detention", DETIENT_RE), ("statuts", NUMEROTE_RE), ("associe_unique", SOLE_RE)):
        hits += [(m.start(), m.end(), method, m) for m in rx.finditer(act.text)]
    hits += [(m.start(), m.end(), "statuts", m) for m in CONCURRENCE_RE.finditer(act.text)
             if not any(a < m.end() and m.start() < b for a, b, _, _ in hits)]
    for s in re.finditer(r"liste des (?:souscripteurs|actionnaires|associes)", act.folded):
        hits += [(m.start(), m.end(), "souscripteurs", m) for m in SUBSCRIBER_RE.finditer(act.text, s.end(), s.end() + 1500)]
        total = re.search(r"total des actions souscrites\s*:?\s*(\d[\d. ]*)", act.folded[s.end():s.end() + 1500])
        people = list(PERSON_RE.finditer(act.text, s.end(), s.end() + (total.start() if total else 0)))
        if total and len({key_of(person(p.group("nom"))) for p in people}) == 1 and not any(h[2] == "souscripteurs" for h in hits):
            sole = re.compile(rf"{PERSON}[\s\S]*?[Tt]otal des actions souscrites\s*:?\s*(?P<n>\d[\d.]*)")
            hits += [(m.start(), m.end(), "souscripteurs", m) for m in [sole.match(act.text, people[0].start())] if m]
    hits.sort(key=lambda h: h[0])
    tables, cur = [], None
    for a, b, method, m in hits:
        who, n = _holder(m), _quantity(m)
        if not who or not n:
            continue
        nature = (m.groupdict().get("t") or "action").rstrip("s")
        row = {**who, "nombre": n, "nature": nature, **act.ref(a, b, (m.start("n"), m.end("n")))}
        # Le nom compte aussi : une ligne dont le nom est mal reconnu reste à vérifier
        for grp in ("nom", "soc", "nu"):
            if m.groupdict().get(grp):
                if act.ref(a, b, (m.start(grp), m.end(grp)))["statut"] != "lu":
                    row["statut"] = "a_verifier"
                break
        dup = cur and any(_same(row, x) for x in cur["associes"])
        if cur is None or method != cur["methode"] or a - cur["_end"] > 900 or dup:
            cur = {"methode": method, "associes": [], "_start": a, "page": row["page"]}
            tables.append(cur)
        cur["associes"].append(row)
        cur["_end"] = b
        if m.groupdict().get("b"):
            cur["_dernier"] = max(cur.get("_dernier", 0), int(m.group("b").replace(" ", "")))
    totals = [(m.start(), _count(next(g for g in m.groups() if g))) for m in TOTAL_RE.finditer(act.folded)]
    for t in tables:
        near = min(((abs(p - t["_start"]), n) for p, n in totals if n), default=(None, None))
        t["total"] = near[1]
    return tables


def close_table(t: dict, cedant: dict | None) -> None:
    """Pourcentages, et contrôle : la somme des titres doit retomber sur le total annoncé."""
    s = sum(x["nombre"] for x in t["associes"])
    if not t["total"] and t.get("_dernier") == s:  # numérotation continue jusqu'au dernier titre
        t["total"] = s
    if t["methode"] in ("associe_unique", "souscripteurs") and not t["total"]:
        t["total"] = s
    t["somme"], t["complet"] = s, bool(t["total"] and s == t["total"])
    for x in t["associes"]:
        x["pourcentage"] = round(x["nombre"] / t["total"] * 100, 2) if t["total"] and x["nombre"] <= t["total"] else None


# ------------------------------------------------------------------ cessions
CEDE_RE = re.compile(rf"\bcede\b(?P<mid>.{{0,220}}?)\b(?P<n>{COUNT})\s+(?P<t>parts?|actions?)\b", re.S)
PRICE_RE = re.compile(rf"moyennant (?:le|un) prix(?: global| total| forfaitaire| principal)?(?: et forfaitaire)? de\s*:?\s*(?P<p>{NUM})\s*(?:€|euros?)"
                      rf"(?:.{{0,40}}?(?P<u>{NUM})\s*(?:€|euros?)\s*(?:par|la|l')\s*(?:part|action))?", re.S)
NARRATIVE_RE = re.compile(rf"(?:{PERSON}|{COMPANY})\s+a\s+cédé\s+(?:ses\s+|les\s+)?(?P<n>\w+|{NUM})\s+(?P<t>parts?|actions?)(?:\s+sociales?)?\s+"
                          rf"(?:au\s+profit\s+de|à)\s+(?P<to>[^.;]{{4,120}})")


def _definition(act: ActText, word: str) -> re.Match | None:
    return re.search(rf"ci-apres (?:denommee?s?|designee?s?)\s*[«\"']?\s*(?:le |la |l')?{word}", act.folded)


def find_transfers(act: ActText, owner: str | None) -> tuple[list[dict], dict | None]:
    out, ced = [], None
    dc, da = _definition(act, "cedant"), _definition(act, "cessionnaire")
    if dc and da and dc.start() < da.start() and da.start() - dc.start() < 3000:
        head = act.folded.rfind("soussigne", 0, dc.start())
        head = act.text.find("\n", head) if head >= 0 and dc.start() - head < 3000 else max(0, dc.start() - 700)
        ced = first_party(act.text[head:dc.start()], owner)
        ces = first_party(act.text[dc.end():da.start()], owner)
        cede = CEDE_RE.search(act.folded, da.end())
        if ced and ces and cede and cede.start() - da.end() < 6000:
            price = PRICE_RE.search(act.folded, cede.end(), cede.end() + 1500)
            n = _count(cede.group("n"))
            pval = to_number(price.group("p")) if price else None
            signed = re.search(r"fait a [^.;]{2,60}? le " + DATE, act.folded[cede.end():cede.end() + 6000])
            spans = [(cede.start("n"), cede.end("n"))] + ([(price.start("p"), price.end("p"))] if price else [])
            ref = act.ref(cede.start(), price.end() if price else cede.end(), *spans)
            for party_span in ((head, dc.start()), (dc.end(), da.start())):
                if act.ref(*party_span)["confiance"] < LINE_MIN_CONF:
                    ref["statut"] = "a_verifier"
            out.append({"cedant": ced, "cessionnaire": ces, "nombre": n, "nature": cede.group("t").rstrip("s"), "prix": pval,
                        "prix_unitaire": (to_number(price.group("u")) if price and price.group("u") else
                                          round(pval / n, 2) if pval and n else None),
                        "date": parse_date(signed.group(0)) if signed else None, "origine": "acte", "_pos": cede.start(), **ref})
    for m in NARRATIVE_RE.finditer(act.text):
        a = person(m.group("nom")) if m.group("civ") else _company(m.group("soc"))
        to = first_party(m.group("to"), owner)
        n = _count(m.group("n"))
        if not to or not n:
            continue
        before = act.folded[max(0, m.start() - 320):m.start()]
        dates = list(re.finditer(r"(?:en date[^.;]{0,40}?|acte[^.;]{0,60}?) du " + DATE, before))
        date = parse_date(before[dates[-1].start():]) if dates else None
        dup = next((x for x in out if _same(x["cedant"], a) and _same(x["cessionnaire"], to) and x["nombre"] == n
                    and (not x["date"] or not date or x["date"] == date)), None)
        if dup:
            dup["date"] = dup["date"] or date
            continue
        out.append({"cedant": a, "cessionnaire": to, "nombre": n, "nature": m.group("t").rstrip("s"), "prix": None, "prix_unitaire": None,
                    "date": date, "origine": "rappel", "_pos": m.start(), **act.ref(m.start(), m.end())})
    return out, ced


# ------------------------------------------------------------------ mandats
RENEWAL_RE = re.compile(r"\brenouvel(?:er|le|lent|lement|ee?s?)\b(?=[^.;]{0,80}(?:mandat|fonctions?|qualite))")
DECISION_RE = re.compile(r"\b(?:nommer|nomme|designer?|renouvel(?:er|le|lement))\b|\b\w+ resolution\b")
TERM_RE = re.compile(rf"\b(?:duree|periode)(?: \w+){{0,3}}? (?:de |est fixee a |fixee a |est de )(?P<n>{COUNT})\s*(?:\(\s*\w+\s*\)\s*)?(?P<u>ans?|annees?|exercices?)\b")
NO_TERM_RE = re.compile(r"\bduree (?:indeterminee|illimitee|non limitee|non determinee)|\bsans (?:limitation|limite) de duree|\bpour la duree de la societe")
TERM_YEAR_RE = re.compile(rf"(?:issue|jusqu|expir|prendr|fin\b)[^;]{{0,160}}?comptes[^;]{{0,40}}?exercice[^;]{{0,40}}?(?:{DATE}|\b(?P<y>20\d\d)\b)")
ROLE_RE = re.compile(r"\b(?:presidente?|gerante?s?|directeurs? generaux|directeur general|administrateurs|membres du (?:conseil de surveillance|directoire))\b")


def role_family(role: str | None) -> str | None:
    r = fold(role or "")
    for family, words in (("commissaire aux comptes", ("commissaire",)), ("gérant", ("gerant",)), ("directeur général", ("directeur",)),
                          ("administrateur", ("administrat", "conseil", "directoire", "membre")), ("président", ("president",))):
        if any(w in r for w in words):
            return family
    return None


def term(folded: str) -> dict | None:
    """Durée d'un mandat : nombre d'années ou d'exercices, dernier exercice à approuver, ou durée indéterminée."""
    out = {}
    n = TERM_RE.search(folded)
    count = _count(n.group("n")) if n else None
    if count and count <= 20:
        out = {"nombre": count, "unite": "exercices" if n.group("u").startswith("exercice") else "ans"}
    y = TERM_YEAR_RE.search(folded)
    if y:
        out["dernier_exercice"] = f"{y.group('y')}-12-31" if y.group("y") else parse_date(y.group(0)[-40:]) or parse_date(y.group(0))
        if not out["dernier_exercice"]:
            out.pop("dernier_exercice")
    if not out and NO_TERM_RE.search(folded):
        out = {"indeterminee": True}
    return out or None


def find_mandates(act: ActText, owner: str | None) -> list[dict]:
    out, seen = [], set()

    def add(action, who, fonction, a, b, name_span, date=None, duree=None):
        k = (action, key_of(who), fold(fonction or ""))
        if k in seen:
            return
        seen.add(k)
        out.append({"action": action, "qui": who, "fonction": fonction, "date": date, **({"duree": duree} if duree else {}),
                    **act.ref(a, b, name_span)})

    for m in re.finditer(r"\b(?:nommer|nomme|designer?)\b", act.folded):
        if re.search(r"\b(?:a|ete|est|sont|convient de|ainsi)\s+$", act.folded[max(0, m.start() - 14):m.start()]):
            continue  # rappel ou exposé (« a nommé », « il convient de désigner »), pas la décision elle-même
        end = min(len(act.text), m.start() + 700)
        stop = re.search(r"\bcette resolution\b|\bresolution\b|en remplacement de ", act.folded[m.end():end])
        blk_end = m.end() + stop.start() if stop else end
        p = PERSON_RE.search(act.text, m.end(), blk_end)
        c = COMPANY_RE.search(act.text, m.end(), blk_end)
        if not p and not c and stop and stop.group(0).startswith("en rempl"):
            # « nommer en qualité de F, en remplacement de M. A, démissionnaire, M. B »
            old = PERSON_RE.match(act.text, m.end() + stop.end())
            p = PERSON_RE.search(act.text, old.end(), min(len(act.text), old.end() + 130)) if old else None
        f = FUNC_RE.search(act.folded, m.end(), end)
        if not f:
            continue
        if c and (not p or c.start() < p.start()):
            who, span = _company(c.group("soc"), _siren_in(act.text[c.end():c.end() + 400], owner)), c.span("soc")
        elif p:
            who, span = person(p.group("nom")), p.span("nom")
        else:
            continue
        # La durée peut suivre le nom de la personne remplacée ; elle ne doit pas venir de la décision suivante
        following = DECISION_RE.search(act.folded, span[1], end)
        add("nomination", who, f.group(1), m.start(), blk_end, span, duree=term(act.folded[m.end():following.start() if following else end]))
    # « Madame A est nommée [en qualité de] présidente », ou « est nommé gérant M. B »
    for m in re.finditer(r"\b(?:est|sont) (?:nomme|designe|elu)e?s?\b", act.folded):
        a, b = _sentence(act.folded, m.start())
        f = FUNC_RE.search(act.folded, m.end(), min(b, m.end() + 120))
        if not f:
            continue
        before = list(PERSON_RE.finditer(act.text, a, m.start()))
        p = before[-1] if before else PERSON_RE.search(act.text, f.end(), min(b, f.end() + 120))
        if p:
            add("nomination", person(p.group("nom")), f.group(1), min(p.start(), m.start()), max(p.end(), f.end()), p.span("nom"),
                duree=term(act.folded[m.end():b]))
    for m in RENEWAL_RE.finditer(act.folded):
        if re.search(r"\bne (?:pas|point)\s+$|\bnon[- ]$", act.folded[max(0, m.start() - 14):m.start()]):
            continue
        following = DECISION_RE.search(act.folded, m.end(), m.end() + 600)
        end = following.start() if following else min(len(act.text), m.end() + 600)
        p, c = PERSON_RE.search(act.text, m.end(), end), COMPANY_RE.search(act.text, m.end(), end)
        f = FUNC_RE.search(act.folded, m.end(), end)
        if not f or not (p or c):
            continue
        if c and (not p or c.start() < p.start()):
            who, span = _company(c.group("soc"), _siren_in(act.text[c.end():min(end, c.end() + 400)], owner)), c.span("soc")
        else:
            who, span = person(p.group("nom")), p.span("nom")
        add("renouvellement", who, f.group(1), m.start(), max(span[1], f.end()), span, duree=term(act.folded[m.end():end]))
    for m in re.finditer(r"fin d(?:es|e ses) fonctions de (" + FUNCTIONS + r")(?P<mid>[^.;]{0,60}?) de ", act.folded):
        p = PERSON_RE.match(act.text, m.end()) or PERSON_RE.search(act.text, m.end(), m.end() + 15)
        if p:
            add("fin de mandat", person(p.group("nom")), m.group(1), m.start(), p.end(), p.span("nom"),
                parse_date(act.folded[m.start():p.end() + 40]))
    for m in re.finditer(r"en remplacement de\s+", act.folded):
        p = PERSON_RE.match(act.text, m.end())
        if p:
            tail = act.folded[p.end():p.end() + 60]
            f = FUNC_RE.search(tail) or next(reversed(list(FUNC_RE.finditer(act.folded, max(0, m.start() - 300), m.start()))), None)
            why = "décès" if re.match(r"[\s,]*decede", tail) else "démission" if "demission" in tail else "remplacement"
            add(why, person(p.group("nom")), f.group(1) if f else None, m.start(), p.end() + 60, p.span("nom"),
                parse_date(tail) if why == "décès" else None)
    for m in re.finditer(r"demission de ses fonctions de (" + FUNCTIONS + ")", act.folded):
        cands = list(PERSON_RE.finditer(act.text, max(0, m.start() - 220), m.start()))
        if cands:
            add("démission", person(cands[-1].group("nom")), m.group(1), cands[-1].start(), m.end(), cands[-1].span("nom"))
    named = {key_of(x["qui"]) for x in out if x["fonction"]}
    return [x for x in out if x["fonction"] or (x["action"] != "remplacement" and key_of(x["qui"]) not in named)]


def role_terms(act: ActText) -> list[dict]:
    """Durée des mandats fixée par les statuts, pour une fonction et non pour une personne nommée."""
    out = []
    for m in ROLE_RE.finditer(act.folded):
        a, b = _sentence(act.folded, m.start())
        sent = act.folded[a:b]
        duree = term(sent)
        if not duree or not re.search(r"\bnommee?s?\b|\belue?s?\b|designee?s?\b|fonctions|mandat", sent) or PERSON_RE.search(act.text, a, b):
            continue
        role = role_family(m.group(0))
        if not any(x["fonction"] == role for x in out):
            out.append({"fonction": role, "duree": duree, **act.ref(a, b, m.span())})
    return out


# ------------------------------------------------------------------ apports en nature
IN_KIND_RE = re.compile(r"\bapports?\s+en\s+nature\b")
IN_KIND_VALUE = re.compile(rf"\b(?:evalue\w*|estime\w*|valorise\w*|valeur|montant|total\w*)\b(?P<gap>[^.;]{{0,90}}?)(?<![\d,.])(?P<n>{NUM})\s*(?:€|euros?\b|eur\b)")
IN_KIND_GOODS = [("fonds de commerce", r"fonds (?:de commerce|artisanal|liberal)"), ("titres", r"\b(?:parts sociales|actions|titres) (?:de la|de l'|d'une|qu)"),
                 ("immeuble", r"\bimmeubles?\b|ensemble immobilier|\bterrains?\b"), ("marque", r"\bmarques?\b"), ("brevet", r"\bbrevets?\b"),
                 ("logiciel", r"\blogiciels?\b|site internet"), ("matériel", r"\bmateriels?\b|\bvehicules?\b|\boutillage\b"), ("clientèle", r"\bclientele\b"),
                 ("créance", r"\bcreances?\b")]
CAA_RE = re.compile(r"\bcommissaires? aux apports\b")
CAA_WAIVED = re.compile(r"\bdispens\w+|pas ete (?:\w+ ){0,3}(?:designe|nomme|fait appel|recouru)|\bsans (?:recourir|recours|designation|l'intervention|intervention)|"
                        r"(?:decide\w*|unanimite)[^.;]{0,60}(?:ne pas|pas obligatoire|pas lieu)|pas ete necessaire")
CAA_ACTING = re.compile(r"(?:rapport|conclusions?) (?:etabli par |de |du |des |d')?[^.;]{0,60}commissaires? aux apports|"
                        r"(?:designe|nomme)\w*[^.;]{0,120}commissaires? aux apports|commissaires? aux apports[^.;]{0,60}(?:a etabli|designe|nomme|a conclu)")
CAA_GENERIC = re.compile(r"\ben cas d|\bpeu(?:t|vent) decider|\bs'il y a lieu|\ble cas echeant|\blorsqu|\bsi la valeur|\btoute? (?:augmentation|apport)|\bsera(?:it|ient)?\b|\bdoi(?:t|vent)\b")
CAA_RESERVE = re.compile(r"\bne (?:suis|sommes) pas en mesure (?:de |d')[^.;]{0,80}(?:conclure|prononcer|apprecier)[^.;]{0,120}|"
                         r"\bvaleur[^.;]{0,80}(?:est|parait|semble|apparait) surevaluee?")


def _sentence(folded: str, pos: int, reach: int = 450) -> tuple[int, int]:
    """Bornes de la phrase qui contient `pos`. Le point d'un nombre ou d'une initiale ne la coupe pas."""
    a, b = max(0, pos - reach), min(len(folded), pos + reach)
    cuts = [a, *(a + m.end() for m in sentence_ends(folded[a:b], r"(?<!\bm)[.;](?=\s)|\n\n")), b]
    i = bisect_right(cuts, pos) - 1
    return cuts[i], cuts[min(i + 1, len(cuts) - 1)]


def in_kind(act: ActText) -> list[dict]:
    """Apports en nature chiffrés. Une clause générale des statuts (sans valeur) n'est pas un apport."""
    out = []
    for m in IN_KIND_RE.finditer(act.folded):
        before, after = act.folded[max(0, m.start() - 30):m.start()], act.folded[m.end():m.end() + 30]
        if re.search(r"\b(?:aucun|sans|ni|pas d'|en cas d'?e?)\s*$", before) or re.match(r"[\s:.\-]*neant", after):
            continue
        cash = re.search(r"apports?\s+en\s+numeraire", act.folded[m.end():m.end() + 500])
        end = m.end() + (cash.start() if cash else 500)
        v = next((x for x in IN_KIND_VALUE.finditer(act.folded, m.end(), min(end, len(act.folded))) if "nominal" not in x.group("gap")
                  and "capital" not in x.group("gap")), None)
        value = to_number(v.group("n")) if v else None
        if not value or any(x["valeur"] == value for x in out):
            continue
        seg = act.folded[_sentence(act.folded, m.start())[0]:_sentence(act.folded, v.start())[1]]
        out.append({"valeur": value, "biens": [k for k, rx in IN_KIND_GOODS if re.search(rx, seg)], **act.ref(m.start(), v.end(), v.span("n"))})
    return out


def contribution_auditor(act: ActText) -> list[dict]:
    """Commissaire aux apports : rapport ou désignation, dispense décidée, ou réserve sur la valeur."""
    out = {}
    for m in CAA_RE.finditer(act.folded):
        a, b = _sentence(act.folded, m.start())
        sent = act.folded[a:b]
        waived = CAA_WAIVED.search(sent)
        if CAA_GENERIC.search(sent[:waived.start()] if waived else sent):
            continue
        kind = "dispense" if waived else "intervention" if CAA_ACTING.search(sent) else None
        if kind:
            out.setdefault(kind, {"constat": kind, **act.ref(a, b, m.span())})
    r = CAA_RESERVE.search(act.folded) if CAA_RE.search(act.folded) else None
    if r:
        out["reserve"] = {"constat": "reserve", **act.ref(r.start(), r.end())}
    return list(out.values())


OTHER_ROLE = re.compile(rf"(?P<r>PDG|[Pp]résident(?:e)?|[Cc]o-?gérante?|[Gg]érante?|[Dd]irecteur général|[Aa]dministrateur)\s+(?:de\s+)?(?:la\s+|l['’])?"
                        rf"(?:(?P<f>{FORMS})\s+)?(?:DE\s+)?(?P<s>[{UP}][{UP}0-9&'’\-]+(?:\s+[{UP}0-9&'’\-]+){{0,6}})")


def declared_mandates(act: ActText) -> list[dict]:
    """« Monsieur X, …, est également PDG de la SA Y, gérant de la SCI Z » (rapport sur le gouvernement d'entreprise)."""
    out, seen = [], set()
    for m in re.finditer(r"est\s+egalement", act.folded):
        who = list(PERSON_RE.finditer(act.text, max(0, m.start() - 200), m.start()))
        if not who:
            continue
        nxt = PERSON_RE.search(act.text, m.end())
        end = min(m.end() + 500, nxt.start() if nxt else len(act.text))
        p = person(who[-1].group("nom"))
        for r in OTHER_ROLE.finditer(act.text, m.end(), end):
            name = _clean(r.group("s"))
            k = (key_of(p), fold(name))
            if len(name) < 3 or k in seen:
                continue
            seen.add(k)
            out.append({"qui": p, "fonction": r.group("r"), "societe": f"{r.group('f') + ' ' if r.group('f') else ''}{name}",
                        **act.ref(r.start(), r.end(), who[-1].span("nom"), r.span("s"))})
    return out


# ------------------------------------------------------------------ sociétés citées, filiales
CITE_ROLES = [("banque", r"banque|bancaire|etablissement de credit|credit industriel"), ("commissaire aux comptes", r"commissaire aux comptes"),
              ("cessionnaire", r"cessionnaire"), ("cédant", r"cedant"), ("membre d'un organe", r"conseil de surveillance|administrateur|directoire"),
              ("associé", r"associee?s?\b|actionnaire|souscript"), ("notaire", r"notaire"), ("filiale", r"filiale|participation")]
REG_HINT = re.compile(r"r\.?\s?c\.?\s?s|siren|immatricul|registre du commerce")


def cited_companies(act: ActText, owner: str | None) -> list[dict]:
    out: dict[str, dict] = {}
    for m in SIREN_RE.finditer(act.text):
        num = re.sub(r"\D", "", m.group(1))
        if num == owner or num.startswith("000") or not luhn_ok(num):
            continue
        near = act.folded[max(0, m.start() - 140):m.end() + 60]
        if not REG_HINT.search(near):
            continue
        ctx = act.folded[max(0, m.start() - 500):m.end() + 250]
        roles = [(abs(x.start() - 500), label) for label, r in CITE_ROLES for x in re.finditer(r, ctx)]
        if any(label == "banque" for _, label in roles):  # « SA à directoire et conseil de surveillance » en pied de page
            roles = [(0, "banque")]
        name = None
        back = act.text[max(0, m.start() - 300):m.start()]
        forms = list(LEGAL_FORM_LINE.finditer(back))
        if forms:
            lines = [x for x in back[:forms[-1].start()].splitlines() if len(_clean(x)) >= 3]
            name = _clean(lines[-1]) if lines else None
        if not name:
            cs = list(COMPANY_RE.finditer(back)) or list(CAPS_COMPANY_RE.finditer(back))
            name = _clean(cs[-1].group("soc")) if cs else None
        ref = act.ref(m.start(), m.end())
        if num in out:
            if ref["page"] not in out[num]["pages"]:
                out[num]["pages"].append(ref["page"])
            if ref["statut"] == "lu":
                out[num]["statut"] = "lu"
            continue
        ref["extrait"] = _clean(act.text[max(0, m.start() - 220):m.end() + 60])[:400]
        out[num] = {"siren": num, "nom": name, "role": min(roles)[1] if roles else None, "pages": [ref["page"]], **ref}
    return list(out.values())


SUBSIDIARY_RE = re.compile(rf"(?m)^\W*(?P<f>{FORMS})\s*(?:DE\s+)?(?P<s>[{UP}][{UP}'’&\-]*(?:\s+[{UP}'’&\-]+){{0,6}})(?P<rest>[ |][^\n]*)$")


def subsidiaries(act: ActText) -> list[dict]:
    """Tableau des filiales et participations de l'annexe : dénomination et quote-part du capital détenue."""
    out, seen = [], set()
    for page_i, page in enumerate(act.pages):
        a = act.starts[page_i]
        b = a + len(page.text)
        f = act.folded[a:b]
        if not (re.search(r"filiales", f) and re.search(r"quote-?\s?part|participations|detenu", f)):
            continue
        for m in SUBSIDIARY_RE.finditer(act.text, a, b):
            pct = next((x for x in re.finditer(r"(?<![\d.,])(\d{1,3}[.,]\d{2})(?!\d)", m.group("rest")) if 0 < float(x.group(1).replace(",", ".")) <= 100), None)
            name = _clean(m.group("s"))
            if not pct or len(name) < 3 or name in seen or name.split()[-1] in ("DE", "DU", "DES", "LA", "ET", "AUX"):
                continue
            seen.add(name)
            off = m.start("rest")
            ref = act.ref(m.start(), m.end(), m.span("s"), (off + pct.start(), off + pct.end()))
            out.append({"nom": name, "forme": m.group("f"), "pourcentage": float(pct.group(1).replace(",", ".")), **ref})
    return out


# ------------------------------------------------------------------ dépôt, alertes
def filing(act: ActText) -> list[dict]:
    """Pièces annoncées par le greffe (un même dépôt en réunit souvent plusieurs)."""
    out = []
    for m in re.finditer(r"(?m)^\W*Pièce\s*:\s*([^\n]{4,140})(?:\n\s*(du \d[^\n]{4,30}))?", act.text):
        s = _clean(" ".join(x for x in m.groups() if x))
        out.append({"piece": s, "date": parse_date(fold(s)), "page": act.locate(m.start())[0].number})
    for m in re.finditer(r"DATE D'ACTE\s*:\s*(\S+)\s*\n+\s*TYPE D'ACTE\s*:\s*([^\n]+)\n+\s*NATURE D'ACTE\s*:\s*([^\n]+)", act.text):
        out.append({"piece": _clean(f"{m.group(2)} – {m.group(3)}"), "date": parse_date(m.group(1)), "page": act.locate(m.start())[0].number})
    return out


def alerts(act: ActText) -> list[dict]:
    out = []
    for code, label, rx in ALERTS:
        m = rx.search(act.folded)
        if m:
            out.append({"code": code, "libelle": label, **act.ref(m.start(), m.end())})
    m = PROPERTY_RE.search(act.folded)
    if m:
        out.append({"code": "immobilier", "libelle": "Bien immobilier détenu", **act.ref(m.start(), m.end())})
    return out


def extract_facts(pages: list[Page], owner_siren: str | None = None) -> dict:
    act = ActText(pages)
    transfers, ced = find_transfers(act, owner_siren)
    tables = cap_tables(act)
    # « le cédant détient 20 parts » : le nom vient de la définition du cédant
    if ced:
        for t in tables:
            m = re.search(rf"le cedant detient ({NUM}) (?:parts|actions)", act.folded[max(0, t["_start"] - 900):t["_end"]])
            if t["methode"] == "detention" and m and not any(_same(ced, x) for x in t["associes"]):
                first = t["associes"][0]
                t["associes"].insert(0, {**ced, "nombre": _count(m.group(1)), "nature": first["nature"], **{
                    k: first[k] for k in ("page", "lecture", "confiance", "statut")}, "extrait": _clean(m.group(0))})
    states = civil_status(act)
    for t in tables:
        close_table(t, ced)
        later = [x for x in transfers if x["origine"] == "acte" and x["_pos"] > t["_end"]]
        t["moment"] = "avant la cession" if t["methode"] == "detention" and later else "après l'acte"
        for x in t["associes"]:
            _enrich(x, states)
    for prev, nxt in zip(tables, tables[1:]):  # statuts mis à jour : la répartition d'origine précède l'actuelle
        if prev["methode"] == nxt["methode"] == "statuts":
            prev["moment"] = "à l'origine"
    pieces = filing(act)
    for tr in transfers:
        if tr["origine"] == "acte" and not tr["date"]:
            tr["date"] = next((x["date"] for x in pieces if x["date"] and "seing prive" in fold(x["piece"])), None)
    for tr in transfers:
        _enrich(tr["cedant"], states)
        _enrich(tr["cessionnaire"], states)
    present = []
    for m in PRESENT_RE.finditer(act.text):
        who = person(m.group("nom")) if m.group("civ") else _company(m.group("soc"))
        if any(_same(who, x) for x in present) or (who["type"] == "societe" and len(who["label"]) < 4):
            continue
        rep = re.match(rf"\W*Représentée? par\s+{PERSON}", act.text[m.end():m.end() + 120])
        grp = "nom" if m.group("civ") else "soc"
        present.append({**who, "represente_par": person(rep.group("nom")) if rep else None, **act.ref(m.start(), m.end(), m.span(grp))})
    mandates = find_mandates(act, owner_siren)
    for x in mandates:
        _enrich(x["qui"], states)
    for t in tables:
        for k in ("_start", "_end", "_dernier"):
            t.pop(k, None)
    for x in transfers:
        x.pop("_pos")
    return {"pieces": pieces, "repartitions": tables, "associes_presents": present, "cessions": transfers, "mandats": mandates,
            "autres_mandats": declared_mandates(act), "societes_citees": cited_companies(act, owner_siren),
            "filiales": subsidiaries(act), "mentions": alerts(act), "durees_mandats": role_terms(act),
            "apports_nature": in_kind(act), "commissaire_apports": contribution_auditor(act),
            "etat_civil": [{k: s[k] for k in ("nom", "prenoms", "naissance", "conjoint_nom", "page")} for s in states if s["statut"] == "lu"]}


def _enrich(p: dict, states: list[dict]) -> None:
    """Complète une personne avec son mois de naissance ; un nom d'épouse est ramené au nom de naissance."""
    if p.get("type") != "personne":
        return
    first = fold(p["prenoms"]).split()[:1]
    for s in states:
        if s["statut"] != "lu" or fold(s["prenoms"]).split()[:1] != first:
            continue
        if fold(s["nom"]) == fold(p["nom"]):
            p["naissance"] = s["naissance"]
            return
        if s.get("conjoint_nom") and fold(s["conjoint_nom"]) == fold(p["nom"]):
            p.update(naissance=s["naissance"], nom_usage=p["nom"], nom=s["nom"], label=f"{p['prenoms']} {s['nom']}")
            return
