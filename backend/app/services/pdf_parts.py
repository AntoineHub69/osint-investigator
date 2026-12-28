"""Mise en page du rapport PDF par parties.

WeasyPrint garde en mémoire la mise en page de tout le document : ~300 Mo pour un dossier de 250 entités, sur un serveur
de 512 Mo. Le rapport est donc mis en page partie par partie (repères PART du modèle), chaque partie étant écrite sur le
disque puis libérée. Les numéros de page, qui supposent de connaître le total, sont ajoutés à l'assemblage.

Ce module n'importe ni la base ni les modèles : il s'exécute dans un processus aussi léger que possible."""
from __future__ import annotations

import io
import sys
import tempfile
from pathlib import Path

from .memory import release

PART = "<!-- partie -->"  # repère du modèle, posé là où commence une nouvelle page
LEFT = "OSINT Investigator – Confidentiel"


def split_html(html: str) -> list[str]:
    """Documents HTML autonomes, un par partie, avec le même en-tête (styles) et sans pied de page."""
    head, body = html.split("<body>", 1)
    body = body.rsplit("</body>", 1)[0]
    head = head.replace("</head>", "<style>@page { @bottom-left { content: none } @bottom-right { content: none } }"
                                   "@page carto { @bottom-left { content: none } @bottom-right { content: none } }</style></head>")
    return [f"{head}<body>{part}</body></html>" for part in body.split(PART) if part.strip()]


def _footers(sizes: list[tuple[float, float]]) -> bytes:
    """Un pied de page par page du rapport, sur fond transparent. La couverture n'en porte pas."""
    from weasyprint import HTML

    rules, pages = [], []
    for w, h in sorted(set(sizes)):
        rules.append(f"@page f{round(w)}x{round(h)} {{ size: {w}pt {h}pt; margin: 0 }}")
    for i, (w, h) in enumerate(sizes, start=1):
        text = "" if i == 1 else f"<span>{LEFT}</span><span class='n'>Page {i} / {len(sizes)}</span>"
        pages.append(f"<div style='page: f{round(w)}x{round(h)}; height: {h - 1}pt'>{text}</div>")
    css = ("div { position: relative; break-after: page } div:last-child { break-after: auto } body { margin: 0 }"
           "span { position: absolute; bottom: 22pt; left: 45pt; font: 8pt 'DejaVu Sans', sans-serif; color: #64748b }"
           ".n { left: auto; right: 45pt }")
    return HTML(string=f"<style>{''.join(rules)}{css}</style>{''.join(pages)}").write_pdf()


def render(html: str, out: str, base_url: str | None = None) -> int:
    """Écrit le rapport complet dans `out` et retourne son nombre de pages."""
    from pypdf import PdfReader, PdfWriter
    from weasyprint import HTML

    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for i, part in enumerate(split_html(html)):
            files.append(str(Path(tmp) / f"{i}.pdf"))
            HTML(string=part, base_url=base_url).write_pdf(files[-1])
            release()
        writer = PdfWriter()
        for f in files:
            writer.append(f)
        footers = PdfReader(io.BytesIO(_footers([(float(p.mediabox.width), float(p.mediabox.height)) for p in writer.pages])))
        for page, footer in zip(writer.pages, footers.pages, strict=True):
            page.merge_page(footer)
        writer.compress_identical_objects(remove_duplicates=True, remove_unreferenced=True)
        for page in writer.pages:
            page.compress_content_streams()
        writer.add_metadata({"/Title": _title(html)})
        writer.write(out)
        return len(writer.pages)


def _title(html: str) -> str:
    from html import unescape

    return unescape(html.split("<title>", 1)[1].split("</title>", 1)[0]) if "<title>" in html else "Rapport d'investigation"


if __name__ == "__main__":
    render(Path(sys.argv[1]).read_text(encoding="utf-8"), sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
