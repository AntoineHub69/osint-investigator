"""Investigation sur une personne, à partir de réponses RÉELLES enregistrées le 20/12/2026
(API Recherche d'entreprises et BODACC), rejouées via respx."""
import asyncio
import json
from pathlib import Path

import httpx
import respx
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.connectors.bodacc import find_person_in_text
from app.db import SessionLocal, init_db
from app.models import Entity, Investigation, Relation
from app.services.investigation import run_investigation
from app.services.person import birth_label, identities

FIX = Path(__file__).parent / "fixtures"
PERSON = json.loads((FIX / "annuaire_person_chabassol.json").read_text())
MENTIONS = json.loads((FIX / "bodacc_mentions_chabassol.json").read_text())


def test_find_person_in_text():
    f = lambda t: [(h["fonction"], h["statut"]) for h in find_person_in_text(t, "Chabassol", "Christophe")]
    assert f("Président : Chabassol, Christophe.") == [("Président", "mention")]
    assert f("Membre du directoire : CHABASSOL Christophe en fonction le 11 Octobre 2012") == [("Membre du directoire", "nomination")]
    assert f("Gérant partant : Chabassol, Christophe, nomination du Gérant : X, Y") == [("Gérant", "depart")]
    assert f("Gérant partant : X, Y, nomination du Gérant : Chabassol, Christophe") == [("Gérant", "nomination")]
    assert f("modification du Liquidateur Chabassol, Christophe ; X") == [("Liquidateur", "mention")]
    # Autre prénom, nom de naissance d'une autre personne, prénom d'un autre associé : écartés
    assert f("Administrateur partant : Chabassol, Benoit Olivier") == []
    assert f("Gérant associé : CAZALIS Simone, Mathilde né(e) CHABASSOL Gérant") == []
    assert f("CHABASSOL (Gil), MARCHAL (Christophe)") == []


def test_identities_grouped_by_birth_month():
    groups = identities(PERSON["results"], "Chabassol", "Christophe")
    assert len(groups) == 1
    g = groups[0]
    assert g["date_de_naissance"] == "1959-07" and g["naissance"] == "juillet 1959"
    assert g["nb_societes"] == 3 and g["nb_actives"] == 2
    assert birth_label("1959-07") == "juillet 1959"
    # Un homonyme fictif né à une autre date forme un groupe distinct
    other = json.loads(json.dumps(PERSON["results"][0]))
    other["siren"] = "123456789"
    for dg in other["dirigeants"]:
        if dg.get("nom") == "CHABASSOL":
            dg["date_de_naissance"] = "1985-03"
    assert len(identities([*PERSON["results"], other], "Chabassol", "Christophe")) == 2


def _mock(router):
    by_siren = {r["siren"]: r for r in PERSON["results"]}

    def annuaire(request: httpx.Request):
        params = dict(request.url.params)
        if "nom_personne" in params:
            return httpx.Response(200, json=PERSON)
        hit = by_siren.get(params.get("q", ""))
        return httpx.Response(200, json={"results": [hit] if hit else [], "total_results": 1 if hit else 0})

    def bodacc(request: httpx.Request):
        where = request.url.params.get("where", "")
        if "listepersonnes" in where:
            return httpx.Response(200, json=MENTIONS)
        return httpx.Response(200, json={"total_count": 0, "results": []})

    router.get(url__regex=r"https://recherche-entreprises\.api\.gouv\.fr/search.*").mock(side_effect=annuaire)
    router.get(url__regex=r"https://bodacc-datadila\.opendatasoft\.com/.*").mock(side_effect=bodacc)
    router.get(url__regex=r"https://data\.economie\.gouv\.fr/.*").mock(
        return_value=httpx.Response(200, json={"total_count": 0, "results": []}))


def _run(options):
    init_db()
    with SessionLocal() as db:
        inv = Investigation(title="t", query="Christophe CHABASSOL", depth=1, options=options)
        db.add(inv)
        db.commit()
        inv_id = inv.id
    with respx.mock(assert_all_called=False) as router:
        _mock(router)
        asyncio.run(run_investigation(inv_id))
    return inv_id


def test_person_investigation_with_birth():
    inv_id = _run({"mode": "person", "press": False,
                   "person": {"nom": "Chabassol", "prenoms": "Christophe", "date_naissance": "1959-07"}})
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done", inv.error
        assert "juillet 1959" in inv.title
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        assert root.kind == "person"
        prof = root.data["profil_personne"]
        sirens = {m["siren"]: m for m in prof["mandats"]}
        # Les 3 mandats du registre, confirmés par la date de naissance
        for s in ("812885879", "716580477", "803586585"):
            assert sirens[s]["identite_confirmee"], s
        assert sirens["812885879"]["etat_administratif"] == "C"
        assert sirens["812885879"]["statut_mandat"] == "passé"
        assert prof["stats"]["confirmes"] == 3 and prof["stats"]["societes_fermees"] >= 1
        # Les mentions BODACC complètent la période des mandats confirmés
        assert sirens["716580477"]["periode"]["premiere_mention"].startswith("2012")
        assert prof["homonymie"]["niveau"] == "faible"
        rels = db.scalars(select(Relation).where(Relation.investigation_id == inv_id, Relation.source_id == root.id)).all()
        assert all(r.source_ids for r in rels)
        assert "mandat" in inv.summary

    client = TestClient(__import__("app.main", fromlist=["app"]).app)
    pistes = client.get(f"/api/investigations/{inv_id}/hypotheses").json()
    if "pistes" in pistes:
        assert pistes["pistes"][0]["id"] == "dirigeants"


def test_person_investigation_without_birth_flags_homonymy():
    inv_id = _run({"mode": "person", "press": False, "person": {"nom": "Chabassol", "prenoms": "Christophe"}})
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done", inv.error
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        prof = root.data["profil_personne"]
        assert prof["homonymie"]["niveau"] == "eleve"
        assert all(not m["identite_confirmee"] for m in prof["mandats"])
        assert any("homonymie" in (l["msg"] or "").lower() for l in inv.log)


def test_person_search_endpoint():
    from app.main import app

    with respx.mock(assert_all_called=False) as router:
        _mock(router)
        client = TestClient(app)
        r = client.get("/api/persons/search", params={"nom": "Chabassol", "prenom": "Christophe"})
    if r.status_code == 401:  # API protégée par mot de passe : vérifié dans test_auth
        return
    assert r.status_code == 200, r.text
    ids = r.json()["identites"]
    assert ids[0]["naissance"] == "juillet 1959" and ids[0]["nb_societes"] == 3


def test_parse_birth_natural_inputs():
    import pytest

    from app.services.person import parse_birth

    for txt in ("Juillet 1959", "juillet 1959", "juil. 1959", "07/1959", "7/1959", "1959-07", "12/07/1959", "07-1959", "1er juillet 1959"):
        assert parse_birth(txt) == "1959-07", txt
    assert parse_birth("1959") == "1959"
    assert parse_birth("") is None and parse_birth(None) is None
    for bad in ("hier", "13/1959", "juillet", "59"):
        with pytest.raises(ValueError):
            parse_birth(bad)


def test_person_search_accepts_french_month():
    from app.main import app

    with respx.mock(assert_all_called=False) as router:
        _mock(router)
        client = TestClient(app)
        ok = client.get("/api/persons/search", params={"nom": "Chabassol", "prenom": "Christophe", "date_naissance": "Juillet 1959"})
        bad = client.get("/api/persons/search", params={"nom": "Chabassol", "date_naissance": "n'importe quoi"})
    if ok.status_code == 401:
        return
    assert ok.status_code == 200, ok.text
    assert ok.json()["identites"][0]["naissance"] == "juillet 1959"
    assert bad.status_code == 422 and "juillet 1959" in bad.json()["detail"]


def test_participations_from_filed_accounts(monkeypatch):
    """Comptes déposés d'une société de la personne citant une participation (SIREN) : lien « participation »."""
    from app.connectors import registry
    from app.connectors.base import ConnectorResult
    from app.services import accounts_audit

    assert accounts_audit.find_participations(
        ["Tableau des filiales et participations\nSCI MATIALGO 820 648 632 10 %\nTotal 12 345 678"])["sirens"] == ["820648632"]

    async def attachments(siren):
        return ConnectorResult(connector="inpi_rne", source_name="INPI", url=f"https://x/{siren}", status_code=200, data={
            "documents": [{"kind": "comptes", "date_cloture": "2023-12-31", "confidentiel": siren != "716580477",
                           "url": f"https://x/{siren}.pdf"}], "bilans_saisis": []})

    async def download_pdf(url, path, max_bytes=0):
        open(path, "wb").write(b"%PDF")
        return 4

    monkeypatch.setattr(registry.inpi, "is_configured", lambda: True)
    monkeypatch.setattr(registry.inpi, "attachments", attachments)
    monkeypatch.setattr(registry.inpi, "download_pdf", download_pdf)
    monkeypatch.setattr(accounts_audit, "extract_pdf_isolated", lambda path: {
        "texte_exploitable": True, "participations": {"pages": [{"page": 9, "extrait": "filiales et participations"}],
                                                      "sirens": ["812885879"], "noms": []}})
    inv_id = _run({"mode": "person", "press": False,
                   "person": {"nom": "Chabassol", "prenoms": "Christophe", "date_naissance": "1959-07"}})
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.status == "done", inv.error
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        parts = {p["siren"]: p for p in root.data["profil_personne"]["participations"]}
        assert parts["716580477"]["statut"] == "lu"
        assert parts["716580477"]["participations"][0]["siren"] == "812885879"
        assert parts["803586585"]["statut"] == "confidentiels"
        rel = db.scalars(select(Relation).where(Relation.investigation_id == inv_id, Relation.kind == "participation")).all()
        assert len(rel) == 1 and rel[0].source_ids
