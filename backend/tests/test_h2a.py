"""Décisions H2A (ex-H3C) : extrait réel de l'API du site h2a-france.org, croisement avec un dossier synthétique."""
import asyncio
import json
from pathlib import Path

from app.connectors.h2a import parse_publications, search_url, visees
from app.db import SessionLocal, init_db
from app.models import Document, Entity, Investigation, Relation
from app.services.ahead import Ahead
from app.services import h2a

FIX = json.loads((Path(__file__).parent / "fixtures" / "h2a_publications.json").read_text())


def _decisions():
    return parse_publications(FIX["publications"], FIX["media"])


def test_parse_decisions():
    decs = {d["id"]: d for d in _decisions()}
    # procédure (publicité des débats) et communiqué de presse écartés
    assert 3907 not in decs and 555 not in decs and len(decs) == 11
    ag = decs[151144]
    assert ag["personnes_visees"] == ["M. Limam Agaouiri"] and ag["date_decision"] == "2026-11-25"
    assert ag["instance"] == "Commission des sanctions de la H2A" and ag["reference"] == "CS 2026-04"
    assert ag["natures"] == ["interdiction d'exercer", "sanction pécuniaire"] and ag["sanction_prononcee"]
    assert ag["montants"] == ["20 000"] and "Conformément" not in ag["resume"]
    assert ag["pdf"].endswith("Decision-CS-2026-04.pdf")
    pwc = decs[144737]
    assert pwc["personnes_visees"] == ["PRICEWATERHOUSECOOPERS AUDIT", "M. Jean-Christophe GEORGHIOU"]
    assert pwc["instance"] == "Formation restreinte du H3C" and pwc["reference"] == "FR 2023-08 S"
    assert decs[151057]["instance"].startswith("Accord de composition") and decs[151057]["sanction_prononcee"]
    # « Léo Jégard et Associés » n'est pas coupé en deux
    assert decs[151006]["personnes_visees"] == ["M. François Jégard", "la société Léo Jégard et Associés"]
    assert decs[150165]["natures"] == ["mise hors de cause", "sursis à statuer"] and not decs[150165]["sanction_prononcee"]
    assert decs[144739]["anonyme"] and decs[147587]["anonyme"] and decs[93129]["anonyme"]
    assert len(decs[145980]["personnes_visees"]) == 10 and not decs[145980]["sanction_prononcee"]


def test_visees_and_search_url():
    assert visees("Décision à l'égard de M. Eric MOTTA") == ["M. Eric MOTTA"]
    assert visees("Décision de la formation restreinte, à l'égard d'un commissaire aux comptes") == []
    assert search_url("Jean DUPONT") == "https://h2a-france.org/?s=Jean+DUPONT"


class FakeEngine:
    def __init__(self, db, inv, entities, fail=False):
        self.ahead = Ahead()
        self.db, self.inv, self.entities, self.fail, self.records = db, inv, entities, fail, 0

    async def safe(self, label, coro, timeout=60):
        coro.close()
        if self.fail:
            return None
        from app.connectors.base import ConnectorResult
        return ConnectorResult(connector="h2a", source_name="H2A", url="https://h2a-france.org/wp-json", data=_decisions())

    def record(self, res):
        self.records += 1
        return "src1"


def _dossier(db):
    inv = Investigation(title="Cible", query="123456789", status="running", options={}, log=[])
    db.add(inv)
    db.flush()

    def ent(kind, key, label, **data):
        e = Entity(investigation_id=inv.id, kind=kind, key=key, label=label, depth=0, source_ids=[], data=data)
        db.add(e)
        db.flush()
        return e

    root = ent("company", "company:123456789", "CIBLE INDUSTRIE", identite={"nom_raison_sociale": "CIBLE INDUSTRIE"})
    root.is_root = True
    cabinet = ent("company", "company:999", "PRICEWATERHOUSECOOPERS AUDIT", identite={"nom_raison_sociale": "PRICEWATERHOUSECOOPERS AUDIT"})
    cac = ent("person", "person:GEORGHIOU", "Jean-Christophe GEORGHIOU", nom="GEORGHIOU", prenoms="Jean-Christophe")
    pdg = ent("person", "person:LATOUCHE", "Christian LATOUCHE", nom="LATOUCHE", prenoms="Christian")
    other = ent("person", "person:MARTIN", "Paul MARTIN", nom="MARTIN", prenoms="Paul")
    for s, k, role in ((cabinet, "commissaire_aux_comptes", "Commissaire aux comptes titulaire"),
                       (cac, "dirigeant", "Commissaire aux comptes suppléant"),
                       (pdg, "dirigeant", "Président"), (other, "dirigeant", "Directeur général")):
        db.add(Relation(investigation_id=inv.id, source_id=s.id, target_id=root.id, kind=k, role=role, data={}, source_ids=[]))
    db.flush()
    return inv, root, {e.key: e for e in (root, cabinet, cac, pdg, other)}


def test_screen_finds_auditors_and_never_says_clean():
    init_db()
    with SessionLocal() as db:
        inv, root, ents = _dossier(db)
        res = asyncio.run(h2a.screen(FakeEngine(db, inv, ents), root))
        assert res["statut"] == "ok" and res["cac_identifies"] == 2 and res["decisions_total"] == 11
        roles = {c["label"]: c["role"] for c in res["cibles"]}
        assert roles["CIBLE INDUSTRIE"] == "Société enquêtée"
        assert roles["PRICEWATERHOUSECOOPERS AUDIT"].startswith("Commissaire aux comptes titulaire de")
        assert roles["Christian LATOUCHE"].startswith("Dirigeant de CIBLE INDUSTRIE")
        found = {(c["entite"], c["id"]) for c in res["correspondances"]}
        assert found == {("PRICEWATERHOUSECOOPERS AUDIT", 144737), ("Jean-Christophe GEORGHIOU", 144737),
                         ("Christian LATOUCHE", 150165)}
        g = next(c for c in res["correspondances"] if c["entite"] == "Jean-Christophe GEORGHIOU")
        assert g["homonymie"] == "moyen" and g["natures"] == ["blâme"] and "blâme" in g["extrait"]
        lat = next(c for c in res["correspondances"] if c["entite"] == "Christian LATOUCHE")
        assert lat["extrait"].startswith("Le 11 septembre 2025, la commission des sanctions a mis hors de cause M. Christian Latouche")
        assert "ne signifie pas absence de condamnation" in res["couverture"]["avertissement"]
        docs = {d.data["entite"]: d.qualification for d in db.query(Document).filter_by(investigation_id=inv.id)}
        assert docs["Christian LATOUCHE"] == "decision_h2a_sans_sanction"
        assert docs["PRICEWATERHOUSECOOPERS AUDIT"] == "sanction_h2a"
        assert root.data["h2a"]["statut"] == "ok"


def test_screen_blocked_gives_prefilled_links():
    init_db()
    with SessionLocal() as db:
        inv, root, ents = _dossier(db)
        res = asyncio.run(h2a.screen(FakeEngine(db, inv, ents, fail=True), root))
        assert res["statut"] == "inaccessible" and not res["correspondances"]
        urls = [l["url"] for l in res["liens_manuels"]]
        assert "https://h2a-france.org/?s=Christian+LATOUCHE" in urls
        assert "https://h2a-france.org/?s=PRICEWATERHOUSECOOPERS+AUDIT" in urls
