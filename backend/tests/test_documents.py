"""Actes déjà lus (cache par empreinte), images difficiles, rapport par parties et partage de la mémoire."""
import asyncio
import io
import re
import shutil
import threading
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select

from app.connectors import registry
from app.db import SessionLocal
from app.models import DocumentFile, DocumentPages
from app.services import accounts_audit, doc_cache, memory, ocr, page_store, pdf_parts
from app.services.ahead import Ahead
from app.services.doc_cache import deposit, fully_read, purge
from app.services.page_store import SUFFIX, PageStore

SCAN = Path(__file__).parent / "fixtures" / "acte_scanne_manuscrit.pdf"
needs_tesseract = pytest.mark.skipif(not ocr.ocr_available(), reason="Tesseract absent")


@pytest.fixture
def inpi(monkeypatch):
    """INPI simulé : sert un fichier par adresse et compte les téléchargements."""
    files, asked = {}, []

    async def download(url, path, **_):
        asked.append(url)
        Path(path).write_bytes(files[url])
        return len(files[url])

    monkeypatch.setattr(registry.inpi, "download_pdf", download)
    return files, asked


@pytest.fixture
def pages_read(monkeypatch):
    """OCR simulé : une ligne sûre par page, et la liste des pages réellement lues."""
    read = []

    def page(path, index, dpi=220):
        read.append(index + 1)
        words = [(w, 96.0) for w in f"Page {index + 1} cession de 10 parts contre 500 euros".split()]
        return [{"block": 1, "par": 1, "words": words, "conf": 96.0, "statut": "imprime", "boxes": []}], []

    monkeypatch.setattr(ocr, "ocr_page", page)
    return read


def blank_pdf(pages: int, mark: str = "") -> bytes:
    from pypdf import PdfWriter

    w, out = PdfWriter(), io.BytesIO()
    for _ in range(pages):
        w.add_blank_page(595, 842)
    w.add_metadata({"/Title": mark or str(pages)})
    w.write(out)
    return out.getvalue()


def read(url: str, accounts: bool = False, pages: int | None = None) -> dict:
    async def go():
        async with deposit(url, accounts) as dep:
            store = PageStore(dep.path + SUFFIX)
            if accounts:
                accounts_audit.extract_pdf(dep.path, store=store)
            if pages:
                left = iter([False] * pages)
                ocr.read_pages(dep.path, store, pause=lambda: next(left, True))
                out = ocr.analyze_document(store)
            else:
                out = ocr.read_document(dep.path, store=store)
            return {**out, "cached": dep.cached, "sha": dep.sha256, "le": dep.fetched_at}

    return asyncio.run(go())


# ------------------------------------------------------------------ cache des documents
def test_document_is_downloaded_and_read_once(inpi, pages_read):
    files, asked = inpi
    files["https://inpi.test/a"] = blank_pdf(3)
    first, second = read("https://inpi.test/a"), read("https://inpi.test/a")
    assert asked == ["https://inpi.test/a"] and pages_read == [1, 2, 3]
    assert not first["cached"] and second["cached"]
    for k in ("pages_total", "pages_lues", "pages_ocr", "operations", "a_verifier", "faits", "_pages_sures", "sha", "le"):
        assert first[k] == second[k], k
    assert fully_read("https://inpi.test/a") and not fully_read("https://inpi.test/inconnu")


def test_same_content_at_another_address_is_not_read_again(inpi, pages_read):
    files, asked = inpi
    files["https://inpi.test/a"] = files["https://inpi.test/b"] = blank_pdf(2)
    read("https://inpi.test/a")
    read("https://inpi.test/b")
    assert len(asked) == 2 and pages_read == [1, 2]  # téléchargé pour calculer l'empreinte, mais pas relu


def test_partial_reading_is_completed_not_restarted(inpi, pages_read):
    files, asked = inpi
    files["https://inpi.test/a"] = blank_pdf(5)
    # Lecture coupée après deux pages (redémarrage, pause)
    first = read("https://inpi.test/a", pages=2)
    assert first["pages_non_lues"] == 3 and not fully_read("https://inpi.test/a")
    second = read("https://inpi.test/a")
    assert pages_read == [1, 2, 3, 4, 5] and second["pages_lues"] == 5 and second["pages_non_lues"] == 0
    read("https://inpi.test/a")
    assert len(asked) == 2 and len(pages_read) == 5


def test_unreadable_page_is_tried_again(inpi, pages_read, monkeypatch):
    files, _ = inpi
    files["https://inpi.test/a"] = blank_pdf(2)
    good = ocr.ocr_page
    monkeypatch.setattr(ocr, "ocr_page", lambda p, i, d=220: good(p, i, d) if i == 0 else 1 / 0)
    assert read("https://inpi.test/a")["erreurs"] == ["page 2 : ZeroDivisionError"]
    monkeypatch.setattr(ocr, "ocr_page", good)
    assert read("https://inpi.test/a")["erreurs"] == [] and pages_read == [1, 2]


def test_accounts_need_the_pages_and_the_signature(inpi, pages_read):
    files, asked = inpi
    files["https://inpi.test/c"] = blank_pdf(2)
    read("https://inpi.test/c")
    assert fully_read("https://inpi.test/c") and not fully_read("https://inpi.test/c", accounts=True)
    read("https://inpi.test/c", accounts=True)
    assert len(asked) == 2 and fully_read("https://inpi.test/c", accounts=True)
    read("https://inpi.test/c", accounts=True)
    assert len(asked) == 2 and pages_read == [1, 2]


def test_pages_read_before_a_failure_are_kept(inpi, pages_read):
    files, _ = inpi
    files["https://inpi.test/a"] = blank_pdf(2)

    async def cut():
        async with deposit("https://inpi.test/a") as dep:
            ocr.read_document(dep.path, store=PageStore(dep.path + SUFFIX))
            raise RuntimeError("coupure")

    with pytest.raises(RuntimeError):
        asyncio.run(cut())
    assert fully_read("https://inpi.test/a")


def test_new_reading_engine_reads_again(inpi, pages_read, monkeypatch):
    files, _ = inpi
    files["https://inpi.test/a"] = blank_pdf(1)
    read("https://inpi.test/a")
    for module in (page_store, doc_cache):
        monkeypatch.setattr(module, "ENGINE", "ocr-futur")
    read("https://inpi.test/a")
    assert pages_read == [1, 1]
    purge()
    with SessionLocal() as db:
        assert db.scalars(select(DocumentPages.engine)).all() == ["ocr-futur"]


def test_unavailable_cache_does_not_prevent_reading(inpi, pages_read, monkeypatch):
    files, _ = inpi
    files["https://inpi.test/a"] = blank_pdf(1)

    def down():
        raise RuntimeError("base injoignable")

    monkeypatch.setattr(doc_cache, "SessionLocal", down)
    assert read("https://inpi.test/a")["pages_lues"] == 1


def test_purge_removes_the_least_recently_used(inpi, pages_read):
    files, _ = inpi
    for name in "abc":
        files[f"https://inpi.test/{name}"] = blank_pdf(1, name)
        read(f"https://inpi.test/{name}")
    read("https://inpi.test/a")  # le plus ancien redevient le plus récent
    with SessionLocal() as db:
        sizes = db.scalars(select(DocumentPages.size)).all()
    assert purge(max_mb=(sum(sizes) - 1) / 1_000_000) == 1
    assert fully_read("https://inpi.test/a") and not fully_read("https://inpi.test/b") and fully_read("https://inpi.test/c")
    with SessionLocal() as db:
        assert len(db.scalars(select(DocumentFile.url)).all()) == 2


@needs_tesseract
def test_isolated_reading_is_the_same_from_the_cache(tmp_path):
    pdf = tmp_path / "acte.pdf"
    shutil.copy(SCAN, pdf)
    first = asyncio.run(ocr.read_document_isolated(str(pdf), "820648632"))
    pdf.unlink()  # les pages connues suffisent
    assert asyncio.run(ocr.read_document_isolated(str(pdf), "820648632")) == first and first["operations"]


# ------------------------------------------------------------------ images difficiles
TEXT = ["PROCES-VERBAL DE L'ASSEMBLEE GENERALE DU 12 MARS 2024", "Monsieur Jean DURAND cede a la societe HOLDING DURAND, qui accepte,",
        "250 actions de la societe MATIALGO moyennant le prix de 75 000 euros.", "Madame Claire MARTIN est nommee en qualite de president.",
        "Le president rappelle que les documents prevus par la loi ont ete tenus", "a la disposition des associes dans les delais legaux."] * 5


def scan(skew=0.0, shade=False, speckles=0.0):
    import numpy as np

    img = Image.new("L", (1819, 2573), 255)
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=32)
    for i, line in enumerate(TEXT):
        draw.text((170, 200 + 62 * i), line, font=font, fill=20)
    if skew:
        img = img.rotate(skew, fillcolor=255, resample=Image.Resampling.BICUBIC)
    a = np.array(img).astype(np.float32)
    if shade:
        a *= np.linspace(0.35, 1, a.shape[1])[None, :]
    if speckles:
        r = np.random.default_rng(2).random(a.shape)
        a[r < speckles], a[r > 1 - speckles] = 0, 255
    return Image.fromarray(a.astype(np.uint8))


@pytest.mark.parametrize("angle", [-7, -2, 3, 8])
def test_skew_is_measured(angle):
    assert abs(ocr.skew_angle(scan(skew=angle)) + angle) <= 0.4


def test_straight_or_blank_page_is_left_alone():
    assert ocr.skew_angle(scan()) == 0
    blank = ocr.clean_scan(Image.new("L", (1819, 2573), 250))
    assert blank.getextrema()[0] > 200


@needs_tesseract
@pytest.mark.parametrize("defects", [{"skew": 5}, {"shade": True}, {"speckles": 0.03}, {"skew": -3, "shade": True, "speckles": 0.02}])
def test_poor_scan_is_read_entirely(tmp_path, defects):
    pdf = str(tmp_path / "scan.pdf")
    scan(**defects).save(pdf, resolution=220)
    lines, _ = ocr.ocr_page(pdf, 0)
    text = re.sub(r"\s+", " ", " ".join(w for ln in lines if ln["statut"] == "imprime" for w, _ in ln["words"]))
    assert text.count("75 000 euros") == 5 and text.count("Claire MARTIN") == 5


def test_large_plan_is_rendered_within_the_pixel_limit(tmp_path):
    from pypdf import PdfWriter

    w = PdfWriter()
    w.add_blank_page(2384, 3370)  # A0
    w.write(str(tmp_path / "plan.pdf"))
    ocr.render_page_png(str(tmp_path / "plan.pdf"), 0, str(tmp_path / "p.png"))
    with Image.open(tmp_path / "p.png") as img:
        assert img.width * img.height <= ocr.MAX_PIXELS * 1.01


# ------------------------------------------------------------------ rapport par parties
def test_report_parts_are_numbered_as_one_document(tmp_path):
    from pypdf import PdfReader

    style = "<style>@page { size: A4; margin: 18mm } @page carto { size: A4 landscape } .carto { page: carto }</style>"
    html = (f"<html><head><title>L&#39;essai</title>{style}</head><body><h2>Un</h2>{pdf_parts.PART}<section class='carto'><h2>Carte</h2></section>"
            f"{pdf_parts.PART}<h2>Trois</h2><p style='page-break-before: always'>fin</p></body></html>")
    out = str(tmp_path / "r.pdf")
    assert pdf_parts.render(html, out) == 4
    r = PdfReader(out)
    texts = [p.extract_text() for p in r.pages]
    assert "Page" not in texts[0] and "Confidentiel" not in texts[0]  # couverture
    for i in (2, 3, 4):
        assert texts[i - 1].count(f"Page {i} / 4") == 1 and "Page 1 /" not in texts[i - 1]
    assert r.pages[1].mediabox.width > r.pages[1].mediabox.height and r.metadata.title == "L'essai"
    assert [o.title for o in r.outline] == ["Un", "Carte", "Trois"]


def test_template_has_the_expected_parts():
    template = (Path(pdf_parts.__file__).parents[1] / "templates" / "report.html").read_text()
    assert template.count(pdf_parts.PART) == 3


# ------------------------------------------------------------------ mémoire
def test_only_one_heavy_task_at_a_time():
    done = []

    def work():
        with memory.heavy():
            time.sleep(0.4)
            done.append("lecture")

    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.1)
    with pytest.raises(memory.Busy, match="Réessayez"):
        with memory.heavy(timeout=0.1):
            pass
    with memory.heavy(timeout=5):
        assert done == ["lecture"]
    t.join()


def test_report_waits_for_memory_then_says_why(monkeypatch):
    monkeypatch.setattr(memory.time, "sleep", lambda s: None)
    levels = iter([450, 450, 200])
    monkeypatch.setattr(memory, "used_mb", lambda: next(levels))
    memory.wait_for_room(160, timeout=30)
    monkeypatch.setattr(memory, "used_mb", lambda: 450)
    with pytest.raises(memory.Busy, match="investigation"):
        memory.wait_for_room(160, timeout=0)


def test_memory_counts_child_processes():
    import subprocess
    import sys

    before = memory.used_mb()
    if before is None:
        pytest.skip("mesure propre à Linux")
    child = subprocess.Popen([sys.executable, "-c", "x = bytearray(60_000_000); print(1, flush=True); input()"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        child.stdout.readline()
        assert memory.used_mb() - before >= 50
    finally:
        child.communicate(b"\n")


# ------------------------------------------------------------------ requêtes lancées en avance
def test_ahead_shares_result_and_error_and_cancels_the_rest():
    async def go():
        calls, ahead = [], Ahead()

        async def ok():
            calls.append("ok")
            return 1

        async def fail():
            raise ValueError("panne")

        async def never():
            try:
                await asyncio.sleep(60)
            finally:
                calls.append("annulé")

        ahead.start("a", ok)
        ahead.start("b", fail)
        ahead.start("c", never)
        await asyncio.sleep(0)
        assert await ahead.take("a", ok) == 1 and calls == ["ok"]
        with pytest.raises(ValueError):
            await ahead.take("b", ok)
        assert await ahead.take("a", ok) == 1 and calls == ["ok", "ok"]  # déjà consommée : nouvelle requête
        await ahead.close()
        assert calls[-1] == "annulé"

    asyncio.run(go())
