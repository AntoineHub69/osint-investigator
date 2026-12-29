"""Lecture des actes et comptes déposés au RNE (INPI), y compris les documents numérisés (images).

1. Texte natif du PDF (pypdf) quand il existe ; sinon reconnaissance de caractères (Tesseract, français)
   page par page, après rendu de la page en image (pypdfium2).
2. Chaque ligne reconnue reçoit un niveau de confiance (moyenne des confiances par mot de Tesseract).
   Tesseract est entraîné sur des caractères imprimés : une écriture manuscrite produit des mots de faible
   confiance ou incohérents. Une ligne peu sûre est classée « manuscrit ou lecture incertaine ».
3. Repérage des opérations sur le capital : cessions de parts ou d'actions, apports, augmentations
   et réductions de capital, souscriptions, avec les montants et le nombre de titres de la même phrase
   (« 50 000 € contre 10 parts »).

Règle de prudence : une mention dont les chiffres proviennent d'une ligne manuscrite ou mal reconnue
n'est JAMAIS présentée comme une donnée confirmée. Elle est rangée « à vérifier à la main », avec
l'extrait reconnu, le numéro de page et le lien vers le PDF d'origine. Rien de ce qui en provient ne
crée de lien dans le graphe ni de signal d'alerte."""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
import tempfile
import time
import unicodedata

from .memory import release
from .page_store import NATIVE_TEXT_MIN_CHARS, SUFFIX, PageStore

# Seuils de classement d'une ligne OCR (confiance Tesseract, 0-100)
LINE_MIN_CONF = 72        # moyenne des mots de la ligne
WORD_LOW_CONF = 60        # un mot sous ce seuil est « douteux »
LINE_MAX_DOUBTFUL = 0.3   # part maximale de mots douteux dans une ligne sûre
MAX_PIXELS = 12_000_000   # page rendue : A4 à 220 ppp = 4,7 millions ; un plan A0 en ferait 75 (75 Mo par copie en mémoire)
NUMBER_MIN_CONF = 85      # chiffres d'un montant ou d'un nombre de titres
# Aucune limite sur la durée d'un document. Seule une page qui n'avance plus est abandonnée, pour ne pas bloquer les suivantes.
# Une page dense demande une à deux minutes sur l'hébergement gratuit (un dixième de processeur).
TESSERACT_TIMEOUT = 300   # une reconnaissance (jusqu'à trois par page : essai, orientation, page redressée)
PAGE_STALL = 1200         # une page, rendu compris
ANALYSIS_TIMEOUT = 1800   # analyse du texte d'un document entièrement lu


# ------------------------------------------------------------------ OCR
def render_page_png(pdf_path: str, index: int, out_path: str, dpi: int = 220) -> None:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(pdf_path)
    try:
        page = pdf[index]
        width, height = page.get_size()
        scale = min(dpi / 72, (MAX_PIXELS / max(width * height, 1)) ** 0.5)
        clean_scan(page.render(scale=scale, grayscale=True).to_pil().convert("L")).save(out_path, compress_level=1)
        page.close()
    finally:
        pdf.close()


def clean_scan(img):
    """Prépare une page numérisée : points parasites retirés, fond éclairci (ombre, papier gris, encre pâle), page redressée.
    Sans cela, Tesseract saute des lignes entières d'une page penchée ou ombrée, sans que sa confiance baisse."""
    import numpy as np
    from PIL import Image, ImageFilter

    median = img.filter(ImageFilter.MedianFilter(3))
    speckles = (np.abs(np.asarray(img)[::2, ::2].astype(np.int16) - np.asarray(median)[::2, ::2]) > 90).mean()
    if speckles > 0.015:  # au-dessous, le filtre n'apporterait rien et effacerait les plus petits caractères
        img = median
    small = img.resize((max(1, img.width // 8), max(1, img.height // 8)))
    paper = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6)).resize(img.size)
    ink, white = np.asarray(img), np.maximum(np.asarray(paper), 1)
    dark, light = np.percentile(ink[::4, ::4] / white[::4, ::4], (1, 60))
    if light - dark <= 0.1:  # page blanche : rien à renforcer
        dark, light = 0.0, 1.0
    out = np.empty_like(ink)
    for y in range(0, len(ink), 256):  # par bandes : les calculs intermédiaires pèsent quatre fois l'image
        band = (ink[y:y + 256].astype(np.float32) / white[y:y + 256] - dark) / (light - dark)
        out[y:y + 256] = np.clip(band, 0, 1) * 255
    img = Image.fromarray(out)
    angle = skew_angle(img)
    return img.rotate(angle, resample=Image.Resampling.BICUBIC, fillcolor=255) if angle else img


def skew_angle(img, limit: float = 10) -> float:
    """Rotation (degrés) qui rend les lignes de texte horizontales : celle où l'encre alterne le plus nettement d'une rangée
    de points à l'autre. 0 si la page est droite ou si aucune direction ne se détache."""
    import numpy as np

    small = img.resize((max(1, img.width // 4), max(1, img.height // 4)))

    def contrast(angle: float) -> float:
        rows = (np.asarray(small.rotate(angle, fillcolor=255)) < 128).sum(axis=1).astype(np.float32)
        return float((np.diff(rows) ** 2).sum())

    best = max(np.arange(-limit, limit + 1), key=contrast)
    best = float(max(np.arange(best - 0.8, best + 0.81, 0.2), key=contrast))
    return best if abs(best) > 0.4 and contrast(best) > 1.15 * contrast(0) else 0.0


def _unlimit():
    # Tesseract réserve ~700 Mo d'espace d'adressage (mémoire réellement utilisée : ~50 Mo) :
    # le plafond d'espace d'adressage du processus de lecture ne lui est pas appliqué.
    import resource

    _, hard = resource.getrlimit(resource.RLIMIT_AS)
    resource.setrlimit(resource.RLIMIT_AS, (hard, hard))


def tesseract_tsv(image_path: str, timeout: int = TESSERACT_TIMEOUT) -> str:
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    proc = subprocess.run(["tesseract", image_path, "stdout", "-l", "fra", "--psm", "3", "tsv"],
                          capture_output=True, timeout=timeout, env=env, preexec_fn=_unlimit)
    if proc.returncode != 0:
        raise RuntimeError(f"tesseract : {proc.stderr.decode(errors='replace')[-200:]}")
    return proc.stdout.decode("utf-8", errors="replace")


def _doubtful(word: str, conf: float) -> bool:
    if conf < WORD_LOW_CONF:
        return True
    alnum = sum(c.isalnum() for c in word)
    return len(word) >= 3 and alnum / len(word) < 0.5


def parse_tsv(tsv: str) -> list[dict]:
    """Regroupe les mots reconnus en lignes : texte, confiance moyenne, mots douteux, classement."""
    lines: dict[tuple, dict] = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5":
            continue
        text = (row.get("text") or "").strip()
        try:
            conf = float(row.get("conf") or -1)
        except ValueError:
            conf = -1
        if not text or conf < 0:
            continue
        key = (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
        ln = lines.setdefault(key, {"words": [], "boxes": []})
        ln["words"].append((text, conf))
        ln["boxes"].append(tuple(int(row[k]) for k in ("left", "top", "width", "height")))
    out = []
    for key in sorted(lines, key=lambda k: (k[0], k[1], k[2])):
        words = lines[key]["words"]
        mean = sum(c for _, c in words) / len(words)
        doubtful = sum(_doubtful(w, c) for w, c in words)
        sure = mean >= LINE_MIN_CONF and doubtful / len(words) <= LINE_MAX_DOUBTFUL
        out.append({"block": key[0], "par": key[1], "words": words, "conf": round(mean, 1),
                    "statut": "imprime" if sure else "incertain", "boxes": lines[key]["boxes"]})
    return out


def unread_zones(png_path: str, lines: list[dict], cell: int = 24, min_cells: int = 6) -> list[dict]:
    """Zones encrées où Tesseract n'a reconnu aucun mot : écriture manuscrite qu'il n'a pas su lire,
    signature, paraphe, tampon, logo. Elles sont signalées (position sur la page), jamais interprétées."""
    import numpy as np
    from PIL import Image

    img = np.asarray(Image.open(png_path).convert("L"))
    ink = img < 140
    h, w = ink.shape
    for ln in lines:  # efface ce qui a été reconnu (avec une marge)
        for (x, y, bw, bh) in ln["boxes"]:
            m = max(4, bh // 3)
            ink[max(0, y - m):y + bh + m, max(0, x - m):x + bw + m] = False
    gh, gw = h // cell, w // cell
    grid = ink[:gh * cell, :gw * cell].reshape(gh, cell, gw, cell).mean(axis=(1, 3)) > 0.04
    seen = np.zeros_like(grid)
    zones = []
    for i in range(gh):
        for j in range(gw):
            if not grid[i, j] or seen[i, j]:
                continue
            stack, cells = [(i, j)], []
            seen[i, j] = True
            while stack:
                a, b = stack.pop()
                cells.append((a, b))
                for da in (-1, 0, 1):
                    for db in (-1, 0, 1):
                        x, y = a + da, b + db
                        if 0 <= x < gh and 0 <= y < gw and grid[x, y] and not seen[x, y]:
                            seen[x, y] = True
                            stack.append((x, y))
            rows = [c[0] for c in cells]
            cols = [c[1] for c in cells]
            zh, zw = max(rows) - min(rows) + 1, max(cols) - min(cols) + 1
            if len(cells) < min_cells or zh == 1 or zw == 1:  # bruit, filet ou trait de tableau
                continue
            top = min(rows) / gh
            zones.append({"position": "haut" if top < 0.33 else "milieu" if top < 0.66 else "bas",
                          "boite": [round(min(cols) / gw, 3), round(top, 3), round(zw / gw, 3), round(zh / gh, 3)]})
    return zones[:12]


def sure_ratio(lines: list[dict]) -> float:
    """Part des mots situés sur une ligne sûre."""
    total = sum(len(ln["words"]) for ln in lines)
    return sum(len(ln["words"]) for ln in lines if ln["statut"] == "imprime") / total if total else 0.0


def page_rotation(image_path: str) -> int:
    """Rotation (90, 180, 270) à appliquer pour remettre la page à l'endroit, 0 si elle l'est déjà ou si l'on ne sait pas."""
    try:
        proc = subprocess.run(["tesseract", image_path, "stdout", "--psm", "0"], capture_output=True, timeout=TESSERACT_TIMEOUT,
                              env={**os.environ, "OMP_THREAD_LIMIT": "1"}, preexec_fn=_unlimit)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    m = re.search(rb"Rotate:\s*(\d+)", proc.stdout)
    return int(m.group(1)) if proc.returncode == 0 and m else 0


def ocr_page(pdf_path: str, index: int, dpi: int = 220) -> tuple[list[dict], list[dict]]:
    """Lignes reconnues et zones encrées non reconnues d'une page. Une page mal lue est peut-être numérisée de
    travers ou à l'envers (tableaux d'annexe) : elle est alors redressée et relue."""
    fd, png = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        render_page_png(pdf_path, index, png, dpi)
        release()  # Tesseract prend à son tour ~90 Mo
        lines = parse_tsv(tesseract_tsv(png))
        ratio = sure_ratio(lines)
        angle = page_rotation(png) if ratio < 0.5 else 0
        if angle:
            from PIL import Image

            with Image.open(png) as img:
                img.load()
                turned = img.rotate(-angle, expand=True, fillcolor=255)
            turned.save(png)
            straight = parse_tsv(tesseract_tsv(png))
            if sure_ratio(straight) > ratio:
                lines = straight
            else:
                turned.rotate(angle, expand=True).save(png)
        try:
            zones = unread_zones(png, lines)
        except Exception:
            zones = []
        return lines, zones
    finally:
        os.unlink(png)


# ------------------------------------------------------------------ page = texte + confiance par caractère
class Page:
    """Texte d'une page et confiance de chaque caractère (100 pour un texte natif)."""

    def __init__(self, number: int, origine: str):
        self.number, self.origine = number, origine
        self.parts: list[str] = []
        self.conf: list[float] = []
        self.status: list[str] = []  # « imprime » / « incertain » par caractère
        self.lines: list[dict] = []
        self.zones: list[dict] = []

    def add(self, text: str, conf: float, statut: str):
        self.parts.append(text)
        self.conf.extend([conf] * len(text))
        self.status.extend([statut] * len(text))

    @property
    def text(self) -> str:
        return "".join(self.parts)

    @classmethod
    def native(cls, number: int, text: str) -> "Page":
        p = cls(number, "texte")
        # Espaces de fin de ligne et espaces multiples du PDF : sans intérêt, ils gênent la lecture des phrases
        p.add(re.sub(r"[ \t]*\n[ \t]*", "\n", re.sub(r"[ \t]{2,}", " ", text)), 100.0, "imprime")
        return p

    @classmethod
    def from_ocr(cls, number: int, lines: list[dict], zones: list[dict] | None = None) -> "Page":
        p = cls(number, "ocr")
        p.lines = lines
        p.zones = zones or []
        prev = None
        for ln in lines:
            if prev is not None:
                p.add("\n\n" if (ln["block"], ln["par"]) != prev else "\n", 100.0, "imprime")
            prev = (ln["block"], ln["par"])
            for i, (w, c) in enumerate(ln["words"]):
                if i:
                    p.add(" ", ln["conf"], ln["statut"])
                p.add(w, c, ln["statut"])
        return p

    def sure_text(self) -> str:
        """Texte des seules lignes sûres (les lignes incertaines sont remplacées par un saut de ligne)."""
        if self.origine == "texte":
            return self.text
        return "\n".join(" ".join(w for w, _ in ln["words"]) if ln["statut"] == "imprime" else "" for ln in self.lines)


# ------------------------------------------------------------------ opérations sur le capital
def fold(s: str) -> str:
    """Minuscules sans accents, longueur conservée (les positions restent alignées sur le texte d'origine)."""
    out = []
    for ch in s:
        base = unicodedata.normalize("NFKD", ch)
        base = "".join(c for c in base if not unicodedata.combining(c)) or ch
        out.append(base[0].lower() if len(base) >= 1 else ch)
    return "".join(out)


NUM = r"\d{1,3}(?:[ .\u00a0\u202f]\d{3})+(?:,\d{1,2})?|\d+(?:,\d{1,2})?"
AMOUNT_RE = re.compile(rf"(?<![\d,.])({NUM})\s*(?:€|euros?\b|eur\b)")
SHARES_RE = re.compile(rf"(?<![\d,.])({NUM})\s+(parts?(?:\s+sociales?)?|actions?(?:\s+(?:ordinaires|nouvelles|de preference))?|titres?|obligations?)\b")
UNIT_AFTER = re.compile(r"^\s*(?:\(?[^)]{0,40}\)?\s*)?(?:chacune?|l'une|par (?:part|action|titre))")
NOMINAL_BEFORE = re.compile(r"(?:valeur nominale|nominal(?:e)?|d'une valeur de|de valeur)\s*(?:de|unitaire de)?\s*$")
CAPITAL_CHANGE_RE = re.compile(rf"capital(?: social)?.{{0,120}}?port(?:e|ee|er|ant)\s+de\s+({NUM})\s*(?:€|euros?)\s+a\s+({NUM})\s*(?:€|euros?)", re.S)
NOMINAL_AFTER = re.compile(r"^\s*(?:de\s+)?(?:valeur\s+)?nominal")
OPERATIONS = [
    ("cession", re.compile(r"\bcession|\bced(?:e|er|ons|ent|ant|ait)\b|\bcedant|\bcessionnaire|\bacquiert|\bacquereur|\btransfert de propriete")),
    ("apport", re.compile(r"\bapport|\bapporteur|\bapporte\b")),
    ("augmentation_capital", re.compile(r"augmentation (?:du|de) capital|augmenter le capital|capital (?:social )?(?:est |a ete )?porte")),
    ("reduction_capital", re.compile(r"reduction (?:du|de) capital|reduire le capital")),
    ("souscription", re.compile(r"\bsouscri|\bemission\b|\bemettre\b|creation de \d")),
    ("prix", re.compile(r"\bprix\b|\bmoyennant\b|\bcontre\b|en remuneration|en echange|\bpour un montant")),
]
OP_LABEL = {"cession": "Cession de titres", "apport": "Apport", "augmentation_capital": "Augmentation de capital",
            "reduction_capital": "Réduction de capital", "souscription": "Souscription / émission",
            "prix": "Montant contre titres", "capital": "Modification du capital"}
COMPANY_RE = re.compile(r"(?:de|dans|par) la (?:societe|ste)\s+(?:denommee\s+)?[\"«“ ]*([A-Z0-9][A-Z0-9&'’\- ]{2,60}?)[\"»” ]*(?=[,.;(]|\s+(?:sas|sarl|sa|sci|snc|eurl|sasu|au capital|dont|societe|immatricul|ayant)\b|$)",
                        re.IGNORECASE)
SIREN_RE = re.compile(r"(?<!\d)(\d{3}[ .]?\d{3}[ .]?\d{3})(?!\d)")


def to_number(s: str) -> float | None:
    s = re.sub(r"[ .\u00a0\u202f]", "", s).replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def luhn_ok(num: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(num)):
        d = int(ch) * (2 if i % 2 else 1)
        total += d - 9 if d > 9 else d
    return total % 10 == 0


# Un interligne large est rendu comme un changement de paragraphe. Après un de ces mots ou une virgule, la phrase continue :
# la couper ferait lire « 10 000 euros à 60 000 euros, par 5 000 actions » sans le « capital porté de » qui précède.
UNFINISHED = re.compile(r"(?:,|\b(?:de|du|des|d'|a|au|aux|la|le|les|l'|un|une|et|ou|par|pour|en|sur|dans|que|qui|dont|avec|sous|sa|son|ses|"
                        r"est|sont|societe|numero|somme|prix|monsieur|madame|m\.|mme))\s*$")


def sentence_ends(folded: str, pattern: str):
    """Fins de phrase repérées par `pattern`, sauf un saut de paragraphe placé au milieu d'une phrase."""
    for m in re.finditer(pattern, folded):
        if m.group(0).startswith("\n") and UNFINISHED.search(folded[max(0, m.start() - 20):m.start()]):
            continue
        yield m


def _sentences(folded: str):
    """Découpe en phrases (point suivi d'un espace et d'une majuscule, point-virgule, paragraphe).
    Les nombres « 50.000 » ne sont pas coupés."""
    start = 0
    for m in sentence_ends(folded, r"(?<!\d)\.(?=\s)|;|\n\s*\n"):
        yield start, m.end()
        start = m.end()
    if start < len(folded):
        yield start, len(folded)


def _span_quality(page: Page, a: int, b: int) -> tuple[float, bool]:
    """Confiance minimale des caractères non blancs de [a, b) et présence d'une ligne incertaine."""
    confs = [page.conf[i] for i in range(a, b) if not page.text[i].isspace()]
    incertain = any(page.status[i] == "incertain" for i in range(a, b))
    return (min(confs) if confs else 0.0), incertain


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def find_capital_operations(pages: list[Page], owner_siren: str | None = None) -> list[dict]:
    ops = []
    for page in pages:
        text = page.text
        folded = fold(text)
        for a, b in _sentences(folded):
            sent = folded[a:b]
            if len(sent) > 900:  # phrase anormalement longue (OCR sans ponctuation) : fenêtres glissantes
                windows = [(a + i, min(b, a + i + 600)) for i in range(0, len(sent), 450)]
            else:
                windows = [(a, b)]
            for wa, wb in windows:
                op = _analyze_window(page, text, folded, wa, wb, owner_siren)
                if op:
                    ops.append(op)
    # dédoublonnage (fenêtres qui se chevauchent)
    seen, out = set(), []
    for op in ops:
        key = (op["page"], op["resume"])
        if key not in seen:
            seen.add(key)
            out.append(op)
    return out


def _analyze_window(page: Page, text: str, folded: str, a: int, b: int, owner_siren: str | None) -> dict | None:
    sent = folded[a:b]
    amounts = [m for m in AMOUNT_RE.finditer(sent)]
    shares = [m for m in SHARES_RE.finditer(sent)]
    cap = CAPITAL_CHANGE_RE.search(sent)
    kinds = [k for k, r in OPERATIONS if r.search(sent)]
    if not ((amounts and shares and kinds) or cap):
        return None
    montants, titres, spans = [], [], []
    for m in amounts:
        val = to_number(m.group(1))
        if val is None or val == 0:
            continue
        after, before = sent[m.end():m.end() + 50], sent[max(0, m.start() - 40):m.start()]
        role = "nominal" if NOMINAL_BEFORE.search(before) or NOMINAL_AFTER.search(after) else "unitaire" if UNIT_AFTER.search(after) else "total"
        montants.append({"valeur": val, "texte": _clean(text[a + m.start():a + m.end()]), "role": role, "_pos": m.start()})
        spans.append((a + m.start(), a + m.end()))
    for m in shares:
        val = to_number(m.group(1))
        if val is None or val == 0 or val != int(val):
            continue
        before = sent[max(0, m.start() - 25):m.start()]
        if re.search(r"numerot\w*\s+(?:de\s+)?(?:\d+\s+)?a?\s*$|\bn[°o]s?\s*$", before):
            continue  # « parts numérotées de 1 à 100 » : numérotation, pas une quantité
        titres.append({"nombre": int(val), "nature": m.group(2).split()[0].rstrip("s"),
                       "texte": _clean(text[a + m.start():a + m.end()]), "_pos": m.start()})
        spans.append((a + m.start(), a + m.end()))
    if cap:
        for g in (1, 2):
            spans.append((a + cap.start(g), a + cap.end(g)))
    if not ((montants and titres) or cap):
        return None
    if cap and not titres:
        typ = "capital"
    else:
        typ = next((k for k in ("cession", "apport", "reduction_capital", "augmentation_capital", "souscription") if k in kinds), "prix")
    # Couple principal : montant total le plus proche d'un nombre de titres
    paires = []
    cap_pos = {cap.start(1), cap.start(2)} if cap else set()
    for m in montants:
        if m["_pos"] in cap_pos:
            m["role"] = "capital_avant" if m["_pos"] == min(cap_pos) else "capital_apres"
    for t in titres:
        cands = [m for m in montants if m["role"] == "total"] or [m for m in montants if m["role"] != "nominal"] or montants
        if cands:
            best = min(cands, key=lambda m: abs(m["_pos"] - t["_pos"]))
            titres_txt = f"{_fmt(t['nombre'])} {t['nature']}{'s' if t['nombre'] > 1 else ''}"
            if best["role"] == "unitaire":
                paires.append(f"{titres_txt} à {_fmt(best['valeur'])} € l'unité (soit {_fmt(best['valeur'] * t['nombre'])} €)")
            else:
                paires.append(f"{_fmt(best['valeur'])} € contre {titres_txt}")
    resume = " ; ".join(dict.fromkeys(paires))
    if cap:
        resume = "; ".join(x for x in (resume, f"capital porté de {_fmt(to_number(cap.group(1)))} € à {_fmt(to_number(cap.group(2)))} €") if x)
        resume = resume[0].upper() + resume[1:]
    # Qualité de lecture : chiffres et phrase
    num_conf = min((_span_quality(page, s, e)[0] for s, e in spans), default=0.0)
    any_uncertain_number = any(_span_quality(page, s, e)[1] for s, e in spans)
    sent_conf, sent_uncertain = _span_quality(page, a, b)
    confs = [page.conf[i] for i in range(a, b) if not text[i].isspace()]
    mean_conf = sum(confs) / len(confs) if confs else 0.0
    raisons = []
    if page.origine == "ocr":
        if any_uncertain_number:
            raisons.append("chiffres situés sur une ligne manuscrite ou mal reconnue")
        elif num_conf < NUMBER_MIN_CONF:
            raisons.append(f"chiffres reconnus avec une confiance de {num_conf:.0f} %")
        if mean_conf < LINE_MIN_CONF:
            raisons.append(f"phrase reconnue avec une confiance moyenne de {mean_conf:.0f} %")
        elif sent_uncertain and not raisons:
            raisons.append("une partie de la phrase est manuscrite ou mal reconnue")
    # Société visée (si l'acte porte sur les titres d'une autre société)
    original = text[a:b]
    societes = []
    for m in COMPANY_RE.finditer(sent):
        name = _clean(original[m.start(1):m.end(1)]).strip(" -'’")
        if len(name) >= 3 and name.upper() == name and name not in societes:
            societes.append(name)
    sirens = []
    for m in SIREN_RE.finditer(original):
        num = re.sub(r"\D", "", m.group(1))
        if luhn_ok(num) and not num.startswith("000") and num not in sirens:
            sirens.append(num)
    return {
        "type": typ, "type_libelle": OP_LABEL[typ], "resume": resume or OP_LABEL[typ],
        "montants": [{k: v for k, v in m.items() if not k.startswith("_")} for m in montants],
        "titres": [{k: v for k, v in t.items() if not k.startswith("_")} for t in titres],
        "societes_citees": societes[:3], "sirens_cites": sirens[:3],
        "autre_societe": bool(sirens and owner_siren and any(s != owner_siren for s in sirens)),
        "page": page.number, "lecture": page.origine,
        "confiance_chiffres": round(num_conf), "confiance_phrase": round(mean_conf),
        "statut": "a_verifier" if raisons else "lu",
        "raisons": raisons,
        "extrait": _clean(original)[:700],
    }


def _fmt(v: float | None) -> str:
    if v is None:
        return "?"
    s = f"{v:,.2f}".replace(",", " ").replace(".", ",")
    return s[:-3] if s.endswith(",00") else s


# ------------------------------------------------------------------ passages manuscrits
KEYWORDS = re.compile(r"cession|cede|apport|capital|parts?|actions?|euros?|€|prix|signe|souscri|associe|gerant|president")


def uncertain_passages(pages: list[Page], limit: int = 25) -> list[dict]:
    """Regroupe, par page, les lignes manuscrites ou mal reconnues qui contiennent des chiffres ou un mot utile.
    Elles ne sont exploitées nulle part : elles sont seulement listées pour vérification à la main."""
    out = []
    for page in pages:
        if page.origine != "ocr":
            continue
        n_unc = sum(1 for ln in page.lines if ln["statut"] == "incertain")
        if not n_unc and not page.zones:
            continue
        snippets, current, context = [], [], None
        for ln in page.lines + [None]:
            if ln is not None and ln["statut"] == "incertain":
                current.append(ln)
                continue
            if current:
                txt = _clean(" / ".join(" ".join(w for w, _ in l["words"]) for l in current))
                if re.search(r"\d", txt) or KEYWORDS.search(fold(txt)):
                    snippets.append({"texte": txt[:400], "confiance": round(sum(l["conf"] for l in current) / len(current)),
                                     # ligne imprimée qui précède : souvent l'amorce (« moyennant le prix de : »)
                                     "contexte": context})
                current = []
            if ln is not None:
                context = _clean(" ".join(w for w, _ in ln["words"]))[:200]
        out.append({"page": page.number, "lignes_incertaines": n_unc, "lignes": len(page.lines),
                    "part_incertaine": round(n_unc / max(len(page.lines), 1), 2), "passages": snippets[:6],
                    "zones_non_lues": page.zones})
        if len(out) >= limit:
            break
    return out


# ------------------------------------------------------------------ document complet
STEP = ".encours"  # à côté du PDF : page en cours, écrite par le processus de lecture et suivie par celui qui l'a lancé


def _native_text(reader, n: int) -> str:
    try:
        return reader.pages[n - 1].extract_text() or ""
    except Exception:  # page illisible : elle passera à l'OCR
        return ""


def read_pages(path: str, store: PageStore, skip: set[int] = frozenset(), no_text: set[int] = frozenset(), dpi: int = 220,
               step=lambda kind, page: None, pause=lambda: False) -> list[str]:
    """Lit toutes les pages encore inconnues et les range dans `store`, enregistré après chaque page : une coupure ne perd
    que la page en cours. skip : pages abandonnées ; no_text : pages dont le texte natif bloque l'extraction.
    pause() vrai entre deux pages : la lecture s'arrête là et reprendra. Retourne les pages illisibles."""
    errors = []
    if store.total is None or any(store.text(n) is None for n in range(1, store.total + 1)):
        from pypdf import PdfReader

        step("texte", 0)
        with open(path, "rb") as f:  # lu au fil de l'eau : le fichier (jusqu'à 100 Mo) n'est pas chargé en mémoire
            reader = PdfReader(f)
            store.total = len(reader.pages)
            for n in range(1, store.total + 1):
                if store.text(n) is None:
                    step("texte", n)
                    store.set_text(n, "" if n in no_text else _native_text(reader, n))
                    if n % 20 == 0:
                        store.save()
        store.save()
    for n in range(1, store.total + 1):
        if n in skip or not store.to_read(n):
            continue
        if pause():
            break
        step("image", n)
        try:
            store.set_ocr(n, *ocr_page(path, n - 1, dpi))
        except Exception as exc:  # page illisible : on continue
            errors.append(f"page {n} : {type(exc).__name__}")
            continue
        store.save()
    return errors


def analyze_document(store: PageStore, owner_siren: str | None = None, errors: list[str] = ()) -> dict:
    """Opérations sur le capital, faits et passages à vérifier, d'après les pages connues. Le résultat ne contient que des
    extraits, jamais l'image ni le texte complet."""
    from .act_facts import extract_facts

    pages: list[Page] = []
    for n in range(1, store.total + 1):
        native = store.text(n) or ""
        if len(native.strip()) >= NATIVE_TEXT_MIN_CHARS:
            pages.append(Page.native(n, native))
        elif (known := store.ocr(n)) is not None:
            pages.append(Page.from_ocr(n, *known))
    ops = find_capital_operations(pages, owner_siren)
    passages = uncertain_passages(pages)
    ocr_lines = [ln for p in pages for ln in p.lines]
    return {
        "pages_total": store.total, "pages_lues": len(pages),
        "pages_texte": sum(p.origine == "texte" for p in pages), "pages_ocr": sum(p.origine == "ocr" for p in pages),
        "pages_non_lues": store.total - len(pages),
        "lignes_ocr": len(ocr_lines), "lignes_incertaines": sum(ln["statut"] == "incertain" for ln in ocr_lines),
        "operations": [o for o in ops if o["statut"] == "lu"],
        "a_verifier": [o for o in ops if o["statut"] == "a_verifier"],
        "passages_a_verifier": passages,
        "faits": extract_facts(pages, owner_siren),
        "erreurs": list(errors)[:5],
        # Texte exploitable (lignes sûres seulement) pour les analyses existantes (CAC, participations…)
        "_pages_sures": [p.sure_text() for p in pages],
    }


def read_document(path: str, owner_siren: str | None = None, store: PageStore | None = None) -> dict:
    """Lecture complète dans ce processus : toutes les pages, puis l'analyse. Les pages déjà dans `store` ne sont pas relues."""
    store = store or PageStore()
    return analyze_document(store, owner_siren, read_pages(path, store))


def _spawn_args(mode: str, path: str, params: dict, mem_limit_mb: int) -> tuple[list[str], dict]:
    """Commande et options d'un processus de lecture : plafonné en mémoire, dans son propre groupe (Tesseract compris),
    et tué par le système si le processus qui l'a lancé disparaît."""
    import ctypes
    import json
    import signal
    import sys

    try:
        libc = ctypes.CDLL("libc.so.6")
    except OSError:
        libc = None

    def prepare():
        import resource

        _, hard = resource.getrlimit(resource.RLIMIT_AS)
        # plafond « souple » : levé pour Tesseract seul
        resource.setrlimit(resource.RLIMIT_AS, (mem_limit_mb * 1024 * 1024, hard))
        if libc is not None:
            libc.prctl(1, signal.SIGKILL)  # PR_SET_PDEATHSIG

    return ([sys.executable, "-m", "app.services.ocr", mode, path, json.dumps(params)],
            {"preexec_fn": prepare, "start_new_session": True, "cwd": __file__.rsplit("/app/", 1)[0],
             # Un seul fil de calcul : sinon numpy (OpenBLAS) réserve assez d'espace d'adressage pour que le rendu
             # des pages suivantes échoue en silence sous le plafond mémoire.
             "env": {**os.environ, "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "OMP_THREAD_LIMIT": "1"}})


async def _run_isolated(mode: str, path: str, params: dict, watch, poll: float, mem_limit_mb: int) -> tuple[int | None, str]:
    """Lance un processus de lecture et attend sa fin. watch() est appelé régulièrement ; il retourne vrai pour abandonner.
    Code de sortie (None si abandonné) et fin du journal d'erreurs. Une annulation tue le processus et ce qu'il a lancé."""
    import asyncio
    import signal

    from .memory import heavy_async

    args, options = _spawn_args(mode, path, params, mem_limit_mb)
    async with heavy_async():
        with tempfile.TemporaryFile() as err:
            proc = await asyncio.create_subprocess_exec(*args, stdout=subprocess.DEVNULL, stderr=err, **options)
            waiting = asyncio.ensure_future(proc.wait())
            abandoned = False
            try:
                while not (await asyncio.wait([waiting], timeout=poll))[0]:
                    if await watch():
                        abandoned = True
                        break
            finally:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    await asyncio.shield(waiting)
            err.seek(0)
            return None if abandoned else proc.returncode, err.read()[-2000:].decode(errors="replace")[-200:]


async def read_document_isolated(path: str, owner_siren: str | None = None, on_progress=None, poll: float = 5,
                                 mem_limit_mb: int = 300) -> dict:
    """Lit un document en entier, aussi longtemps qu'il le faut, dans des processus séparés plafonnés en mémoire.

    Les pages lues sont écrites au fur et à mesure dans path + SUFFIX. on_progress(lues, total) est appelé à chaque
    nouvelle page et au moins toutes les `poll` secondes ; une exception qu'il lève arrête la lecture. Une page qui bloque
    ou fait tomber le processus deux fois est abandonnée, et les suivantes sont lues."""
    import json
    from collections import Counter

    pages_file, step_file = path + SUFFIX, path + STEP
    failures, skip, no_text, errors = Counter(), set(), set(), {}

    def load(file: str) -> dict:
        try:
            with open(file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    while (store := PageStore(pages_file)).total is None or any(n not in skip and store.to_read(n) for n in range(1, store.total + 1)):
        for old in (step_file, path + ".erreurs"):
            if os.path.exists(old):
                os.unlink(old)
        seen, since = None, time.monotonic()

        async def watch() -> bool:
            nonlocal seen, since
            now = load(step_file)
            if now and now != seen:
                seen, since = now, time.monotonic()
            if on_progress:
                await on_progress(now.get("lues") or 0, now.get("total"))
            return time.monotonic() - since > PAGE_STALL

        code, message = await _run_isolated("pages", path, {"skip": sorted(skip), "no_text": sorted(no_text)}, watch, poll, mem_limit_mb)
        for text in load(path + ".erreurs").get("pages") or []:  # pages illisibles : elles ne sont pas retentées aussitôt
            n = int(re.search(r"\d+", text).group())
            skip.add(n)
            errors[n] = text
        if code == 0:
            continue
        at = load(step_file)
        kind, page = at.get("etape"), at.get("page") or 0
        failures[(kind, page)] += 2 if code is None else 1
        if failures[(kind, page)] < 2:
            continue
        if not page:
            raise RuntimeError(f"lecture du PDF impossible ({'aucune réponse' if code is None else f'code {code}'}) : {message}")
        if kind == "texte":
            no_text.add(page)
        else:
            skip.add(page)
            errors[page] = f"page {page} : {'délai dépassé' if code is None else 'lecture interrompue'}"
    return await analyze_isolated(path, owner_siren, [errors[n] for n in sorted(errors)], on_progress, poll)


async def analyze_isolated(path: str, owner_siren: str | None = None, errors: list[str] = (), on_progress=None, poll: float = 5,
                           mem_limit_mb: int = 400) -> dict:
    """Analyse des pages connues, sans OCR. Le texte natif manquant est extrait."""
    import json

    started, total = time.monotonic(), PageStore(path + SUFFIX).total or 0

    async def watch() -> bool:
        if on_progress:
            await on_progress(total, total)
        return time.monotonic() - started > ANALYSIS_TIMEOUT

    code, message = await _run_isolated("analyse", path, {"siren": owner_siren, "erreurs": list(errors)}, watch, poll, mem_limit_mb)
    if code != 0:
        raise RuntimeError(f"analyse du PDF impossible ({'délai dépassé' if code is None else f'code {code}'}) : {message}")
    with open(path + ".resultat", encoding="utf-8") as f:
        return json.load(f)


def ocr_available() -> bool:
    import shutil

    return bool(shutil.which("tesseract"))


def _main(mode: str, path: str, params: dict) -> None:
    import json

    from .memory import someone_waits

    def write(file: str, value: dict) -> None:
        with open(file + ".tmp", "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False)
        os.replace(file + ".tmp", file)

    store = PageStore(path + SUFFIX)

    def step(kind: str, page: int) -> None:
        known = sum(not store.to_read(n) for n in range(1, store.total + 1)) if store.total else 0
        write(path + STEP, {"etape": kind, "page": page, "lues": known, "total": store.total})

    if mode == "pages":
        write(path + ".erreurs", {"pages": read_pages(path, store, set(params["skip"]), set(params["no_text"]), step=step, pause=someone_waits)})
        return
    read_pages(path, store, no_text=set(params.get("no_text") or []), pause=lambda: True)  # texte natif encore inconnu, jamais d'OCR
    write(path + ".resultat", analyze_document(store, params.get("siren"), params.get("erreurs") or []))


if __name__ == "__main__":
    import json
    import sys

    _main(sys.argv[1], sys.argv[2], json.loads(sys.argv[3]))
