"""Faits lus dans les actes et liens qu'ils créent (noms et sociétés fictifs)."""
import asyncio

import pytest
from sqlalchemy import select

from app.connectors import registry
from app.connectors.base import ConnectorResult
from app.db import SessionLocal, init_db
from app.models import Entity, Event, Investigation, Relation
from app.services.act_facts import extract_facts
from app.services.act_links import same_holder, summarize
from app.services.investigation import Investigator
from app.services.ocr import Page

STATUTS = """STATUTS MIS A JOUR
Article 7 - Capital social
Le capital social est fixé à la somme de 1 000 euros. Il est divisé en 100 parts sociales, attribuées aux associés comme suit :
- Monsieur Paul MARTINON, à concurrence de 60 parts
- Madame Claire MARTINON, à concurrence de 40 parts
Total égal au nombre de parts composant le capital social : 100 parts
"""


def facts(*texts, siren="111111118"):
    return extract_facts([Page.native(i + 1, t) for i, t in enumerate(texts)], siren)


def person(nom, prenoms, statut="lu", **k):
    return {"type": "personne", "nom": nom, "prenoms": prenoms, "label": f"{prenoms} {nom}", "statut": statut, **k}


def company(label, siren=None, statut="lu", **k):
    return {"type": "societe", "label": label, "siren": siren, "statut": statut, **k}


def table(*associes, total=100, complet=True, moment=None):
    return {"associes": [{**a, "nature": "part", "nombre": n, "pourcentage": n, "page": 1} for a, n in associes],
            "total": total, "complet": complet, "moment": moment, "page": 1}


def sale(a, b, prix=100.0, when="2017-05-12", statut="lu"):
    return {"cedant": a, "cessionnaire": b, "nombre": 10, "nature": "part", "prix": prix, "prix_unitaire": None, "date": when,
            "origine": "acte", "statut": statut, "page": 2, "extrait": "extrait"}


def reading(when, **faits):
    empty = {k: [] for k in ("repartitions", "associes_presents", "cessions", "mandats", "autres_mandats", "societes_citees", "filiales", "mentions")}
    return {"document": f"Acte {when}", "date_document": when, "pdf": "/pdf", "source_id": None, "document_id": when, "faits": {**empty, **faits}}


def test_repartition_du_capital_lue_et_recoupee():
    t = facts(STATUTS)["repartitions"][0]
    assert t["complet"] and t["total"] == 100
    assert {(a["nom"].upper(), a["nombre"]) for a in t["associes"]} == {("MARTINON", 60), ("MARTINON", 40)}
    assert all(a["statut"] == "lu" for a in t["associes"])


@pytest.mark.parametrize("ligne", ["- Monsieur Paul MARTINON : 60 parts sociales, numérotées de 1 à 60",
                                   "- Monsieur Paul MARTINON, propriétaire de 60 parts sociales",
                                   "Monsieur Paul MARTINON détient 60 parts sociales"])
def test_redactions_courantes_des_statuts(ligne):
    t = facts(STATUTS.replace("- Monsieur Paul MARTINON, à concurrence de 60 parts", ligne))["repartitions"]
    assert any(a["nom"] == "MARTINON" and a["nombre"] == 60 for x in t for a in x["associes"])


def test_texte_sans_fait_ne_produit_rien():
    f = facts("La société a pour objet le conseil aux entreprises. Son siège est transféré à compter de ce jour.")
    assert not any(f[k] for k in ("repartitions", "cessions", "mandats", "filiales", "associes_presents"))


def test_meme_associe_malgre_une_lettre_d_ecart():
    assert same_holder(person("RAVAILLARD-DUFOSSE", "Benoit"), person("RAVAILARD DUFOSSE", "Benoit Marie"))
    assert not same_holder(person("MARTINON", "Paul"), person("MARTINON", "Claire"))
    assert not same_holder(person("MARTINON", "Paul", naissance="1960-01"), person("MARTINON", "Paul", naissance="1990-01"))


def test_synthese_aller_retour_et_ancien_associe():
    paul, claire, holding = person("MARTINON", "Paul"), person("MARTINON", "Claire"), company("HOLDING DU LAC", "222222226")
    syn = summarize([
        reading("2020-11-01", repartitions=[table((paul, 60), (claire, 40))], cessions=[sale(holding, paul, when="2020-10-15")]),
        reading("2017-06-01", repartitions=[table((paul, 50), (claire, 40), (holding, 10))], cessions=[sale(paul, holding)])])
    assert syn["capital"]["date_document"] == "2020-11-01"
    assert [a["label"] for a in syn["anciens"]] == ["HOLDING DU LAC"]
    assert [c["date"] for c in syn["cessions"]] == ["2017-05-12", "2020-10-15"]
    assert any(x["texte"].startswith("Aller-retour") for x in syn["a_creuser"])


@pytest.fixture
def engine(monkeypatch):
    async def search(q, page=1, per_page=10):
        rows = {"FILIALE BLEUE": [{"siren": "333333334", "nom_raison_sociale": "FILIALE BLEUE", "nom_complet": "FILIALE BLEUE"}],
                "NOM COURANT": [{"siren": s, "nom_raison_sociale": "NOM COURANT"} for s in ("444444442", "555555556")]}
        return ConnectorResult(connector="annuaire", source_name="Annuaire", url="https://exemple.invalid", public_url=None, status_code=200,
                               sha256="", data=rows.get(q, []), payload={})

    monkeypatch.setattr(registry.annuaire, "search", search)
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="111111118", depth=1, root_siren="111111118")
        db.add(inv)
        db.flush()
        yield Investigator(db, inv)


def run_links(eng, *readings):
    ent, _ = eng.upsert_entity("company", "company:111111118", "SOCIETE TEST", 0, None, siren="111111118")
    b = eng.lecture_bucket(ent)
    b["documents"] = list(readings)
    asyncio.run(eng.link_acts(ent))
    eng.db.commit()
    names = {e.id: e.label for e in eng.db.scalars(select(Entity).where(Entity.investigation_id == eng.inv.id))}
    return {(r.kind, names[r.source_id], names[r.target_id]) for r in
            eng.db.scalars(select(Relation).where(Relation.investigation_id == eng.inv.id))}


def test_liens_crees_seulement_pour_les_lectures_sures(engine):
    paul = person("MARTINON", "Paul")
    rels = run_links(engine, reading(
        "2017-06-01", repartitions=[table((paul, 90), (person("FLOUTIN", "Jean", "a_verifier"), 10), complet=False)],
        cessions=[sale(paul, company("HOLDING DU LAC", "222222226"))],
        filiales=[{"forme": "SCI", "nom": "FILIALE BLEUE", "pourcentage": 72.5, "statut": "lu", "page": 3},
                  {"forme": "SCI", "nom": "NOM COURANT", "pourcentage": 50, "statut": "lu", "page": 3},
                  {"forme": "SCI", "nom": "FILIALE BLEUE", "pourcentage": 12, "statut": "a_verifier", "page": 3}]))
    assert ("actionnaire", "Paul MARTINON", "SOCIETE TEST") in rels
    assert ("ancien_actionnaire", "HOLDING DU LAC", "SOCIETE TEST") in rels
    assert ("participation", "SOCIETE TEST", "FILIALE BLEUE") in rels
    assert not any("FLOUTIN" in s or "NOM COURANT" in t for _, s, t in rels)  # incertain, ou plusieurs homonymes
    assert {s for s, _ in engine.queue} == {"222222226", "333333334"}  # suivies par la cascade
    ev = engine.db.scalars(select(Event).where(Event.investigation_id == engine.inv.id)).all()
    assert [str(e.date) for e in ev] == ["2017-05-12"]


def test_relecture_remplace_les_liens_precedents(engine):
    paul, claire = person("MARTINON", "Paul"), person("DURANDEAU", "Claire")
    first = reading("2015-01-01", repartitions=[table((paul, 100))])
    assert run_links(engine, first) == {("actionnaire", "Paul MARTINON", "SOCIETE TEST")}
    rels = run_links(engine, first, reading("2020-01-01", repartitions=[table((claire, 100))]))
    assert rels == {("ancien_actionnaire", "Paul MARTINON", "SOCIETE TEST"), ("actionnaire", "Claire DURANDEAU", "SOCIETE TEST")}


def test_lectures_enregistrees_apres_modification_sur_place(engine):
    ent, _ = engine.upsert_entity("company", "company:111111118", "SOCIETE TEST", 0, None, siren="111111118")
    engine.lecture_bucket(ent)
    engine.store_lectures(ent)
    engine.db.commit()
    engine.lectures = {"111111118": ent.data["lecture_actes"]["societes"][0]}
    engine.lectures["111111118"]["documents"].append({"document_id": "a"})
    engine.store_lectures(ent)
    engine.db.commit()
    engine.db.expire_all()
    assert ent.data["lecture_actes"]["societes"][0]["documents"] == [{"document_id": "a"}]


def test_actes_des_associes_lus_a_leur_tour(engine, monkeypatch):
    """L'associé trouvé dans un acte de la cible voit ses propres actes lus ; les sociétés ainsi découvertes sont développées."""
    holding = company("HOLDING DU LAC", "222222226")
    run_links(engine, reading("2017-06-01", repartitions=[table((holding, 100))]))
    engine.lectures["111111118"] = engine.lecture_bucket(engine.entities["company:111111118"])
    developed = []

    async def attachments(siren):
        return ConnectorResult(connector="inpi_rne", source_name="INPI", url=f"https://exemple.invalid/{siren}", status_code=200, data={
            "documents": [{"kind": "acte", "title": "Statuts mis à jour", "date": "2021-01-01", "url": f"https://exemple.invalid/{siren}.pdf"}]})

    async def read_pdf_url(ent, doc):
        f = {**reading("x")["faits"], "repartitions": [table((company("TETE DE GROUPE", "666666664"), 100))]}
        return {"pages_total": 1, "pages_ocr": 0, "operations": [], "a_verifier": [], "passages_a_verifier": [], "faits": f}, None

    async def process_company(siren, depth, prefetched=None):
        developed.append(siren)

    monkeypatch.setattr(registry.inpi, "is_configured", lambda: True)
    monkeypatch.setattr(registry.inpi, "attachments", attachments)
    monkeypatch.setattr(engine, "read_pdf_url", read_pdf_url)
    monkeypatch.setattr(engine, "process_company", process_company)
    monkeypatch.setattr(engine, "memory_tight", lambda: False)
    root = engine.entities["company:111111118"]
    assert asyncio.run(engine.read_linked_acts(root))
    root.is_root = True
    asyncio.run(engine.develop_found())
    rels = {(r.kind, r.source_id, r.target_id) for r in engine.db.scalars(select(Relation).where(Relation.investigation_id == engine.inv.id))}
    ids = {e.siren: e.id for e in engine.entities.values()}
    assert ("actionnaire", ids["666666664"], ids["222222226"]) in rels
    assert developed == ["222222226", "666666664"]
    assert {s["siren"] for s in root.data["lecture_actes"]["societes"]} == {"111111118", "222222226"}
