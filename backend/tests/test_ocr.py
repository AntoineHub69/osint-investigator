"""Lecture des actes : montants contre titres, et séparation stricte du manuscrit / incertain."""
import shutil
from pathlib import Path

import pytest

from app.services.ocr import Page, find_capital_operations, parse_tsv, read_document

FIXTURE = Path(__file__).parent / "fixtures" / "acte_scanne_manuscrit.pdf"


def native(text: str) -> list[Page]:
    return [Page.native(1, text)]


def test_montant_contre_parts_texte_natif():
    ops = find_capital_operations(native("Il est convenu que M. Durand cède 50 000 € contre 10 parts sociales de la société MATIALGO, "
                                         "immatriculée sous le numéro 820 648 632."), owner_siren="716580477")
    assert len(ops) == 1
    op = ops[0]
    assert op["type"] == "cession" and op["statut"] == "lu" and op["lecture"] == "texte"
    assert op["resume"] == "50 000 € contre 10 parts"
    assert op["societes_citees"] == ["MATIALGO"]
    assert op["sirens_cites"] == ["820648632"] and op["autre_societe"] is True


def test_prix_unitaire_et_numerotation():
    ops = find_capital_operations(native("Le cédant cède 25 actions numérotées de 1 à 25 au prix de 1 200 euros par action."))
    assert ops[0]["resume"] == "25 actions à 1 200 € l'unité (soit 30 000 €)"
    assert [t["nombre"] for t in ops[0]["titres"]] == [25]


def test_augmentation_de_capital():
    ops = find_capital_operations(native(
        "L'associé unique décide d'augmenter le capital social d'une somme de 50.000 euros, pour le porter de 10.000 euros "
        "à 60.000 euros, par la création de 5.000 actions nouvelles de 10 euros de valeur nominale chacune."))
    assert ops[0]["type"] == "augmentation_capital"
    assert ops[0]["resume"].startswith("50 000 € contre 5 000 actions")
    assert "capital porté de 10 000 € à 60 000 €" in ops[0]["resume"]
    assert {m["role"] for m in ops[0]["montants"]} >= {"nominal", "capital_avant", "capital_apres", "total"}


def test_phrase_sans_operation_ignoree():
    assert find_capital_operations(native("Le capital social est de 10 000 euros, divisé en 1 000 parts.")) == []


def _tsv(rows):
    head = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
    return "\n".join([head] + ["\t".join(["5", "1", "1", "1", str(ln), str(i), "0", "0", "10", "10", str(c), w])
                               for i, (ln, w, c) in enumerate(rows)])


def test_chiffres_mal_reconnus_a_verifier():
    """Une ligne OCR de faible confiance (écriture manuscrite) ne donne jamais une opération « lue »."""
    lines = parse_tsv(_tsv([(1, "Cession", 95), (1, "de", 96), (1, "10", 41), (1, "parts", 52), (1, "contre", 90),
                            (1, "50", 38), (1, "000", 45), (1, "euros", 60)]))
    assert lines[0]["statut"] == "incertain"
    ops = find_capital_operations([Page.from_ocr(2, lines)])
    assert len(ops) == 1 and ops[0]["statut"] == "a_verifier"
    assert ops[0]["page"] == 2 and ops[0]["raisons"]


def test_ocr_bien_reconnu_reste_lu():
    lines = parse_tsv(_tsv([(1, "Cession", 95), (1, "de", 96), (1, "10", 96), (1, "parts", 95), (1, "contre", 96),
                            (1, "50", 96), (1, "000", 95), (1, "euros", 96)]))
    ops = find_capital_operations([Page.from_ocr(1, lines)])
    assert ops[0]["statut"] == "lu" and ops[0]["lecture"] == "ocr"


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract non installé")
def test_document_numerise_avec_manuscrit():
    """Acte de test : page 1 dactylographiée, page 2 remplie à la main, page 3 mélangée."""
    res = read_document(str(FIXTURE), owner_siren="820648632")
    assert res["pages_ocr"] == 3 and res["pages_texte"] == 0
    lus = res["operations"]
    assert any(o["page"] == 1 and o["resume"].startswith("50 000 € contre 5 000 actions") for o in lus)
    # Rien de ce qui est manuscrit n'est présenté comme lu
    assert all(o["page"] != 2 for o in lus)
    assert not any("Gibelin" in o["extrait"] or "Apport de 300" in o["extrait"] for o in lus)
    # Page manuscrite : passages et zones non lues listés pour vérification à la main
    p2 = next(p for p in res["passages_a_verifier"] if p["page"] == 2)
    assert p2["lignes_incertaines"] >= 1 and p2["zones_non_lues"]
    assert any(x["contexte"] for x in p2["passages"])


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Tesseract non installé")
def test_lecture_des_actes_dans_l_investigation(monkeypatch):
    """Un acte INPI numérisé est lu, rattaché à sa société ; le manuscrit est rangé à part avec le lien vers le PDF."""
    import asyncio

    from fastapi.testclient import TestClient

    from app.connectors import registry
    from app.db import SessionLocal, init_db
    from app.main import app
    from app.models import Document, Entity, Investigation
    from app.services.investigation import Investigator

    async def fake_download(url, path, max_bytes=25_000_000):
        shutil.copy(FIXTURE, path)
        return FIXTURE.stat().st_size

    monkeypatch.setattr(registry.inpi, "download_pdf", fake_download)
    monkeypatch.setattr(registry.inpi, "is_configured", lambda: True)
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="820648632", depth=0, root_siren="820648632")
        db.add(inv)
        db.flush()
        ent = Entity(investigation_id=inv.id, kind="company", key="company:820648632", label="MATIALGO",
                     siren="820648632", is_root=True, data={}, source_ids=[])
        db.add(ent)
        db.commit()
        url = "https://registre-national-entreprises.inpi.fr/api/actes/abc/download"
        docs = [{"kind": "acte", "id": "abc", "date": "2021-04-02", "title": "Cession de parts sociales", "types": ["Cession de parts"],
                 "url": url},
                {"kind": "acte", "id": "def", "date": "2022-01-01", "title": "Transfert du siège social", "types": [], "url": url + "2"}]
        engine = Investigator(db, inv)
        asyncio.run(engine.read_acts(ent, docs, None))
        engine.store_lectures(ent)
        db.commit()
        lec = ent.data["lecture_actes"]["societes"][0]
        assert lec["siren"] == "820648632" and lec["actes_capital"] == 1
        assert len(lec["documents"]) == 2 and lec["actes_disponibles"] == 2, "un transfert de siège est lu aussi"
        doc = db.scalar(__import__("sqlalchemy").select(Document).where(Document.investigation_id == inv.id, Document.url == url))
        assert doc.data["lecture"]["pages_ocr"] == 3
        assert all(o["page"] != 2 for o in lec["operations"])
        mine = [p for p in lec["passages_a_verifier"] if p["document_id"] == doc.id]
        assert mine and all(p["pdf"].startswith(f"/api/investigations/{inv.id}/documents/{doc.id}/pdf#page=") for p in mine)
        from app.services.report import render_html

        html = render_html(db, inv)
        assert "À vérifier à la main" in html and "Mentions lues dans les actes" in html
        inv_id, doc_id = inv.id, doc.id
    r = TestClient(app).get(f"/api/investigations/{inv_id}/documents/{doc_id}/pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
