"""Lecture guidée du bilan et rapprochement avec Offshore Leaks. Données synthétiques, aucune personne ni société réelle."""
import asyncio
import json

import httpx
import pytest
import respx

from app.connectors import registry
from app.connectors.offshore_leaks import BASE, parse_batch, parse_node
from app.db import SessionLocal
from app.models import Document
from app.services import offshore
from app.services.accounts_audit import reduce_bilan_saisi
from app.services.ahead import Ahead
from app.services.balance_reading import reading
from app.services.http import HttpError
from app.services.offshore import company_same, person_same
from tests.test_legality import bilan, net

SOLID = dict(total_actif=1_000_000, total_bilan=1_000_000, actif_immobilise=300_000, actif_circulant=700_000, capitaux_propres=500_000,
             total_dettes=500_000, dettes_moins_un_an=300_000, emprunts_bancaires=200_000, disponibilites=150_000, concours_bancaires=0,
             stock_marchandises=100_000, resultat_net=50_000)
WEAK = dict(total_actif=1_000_000, total_bilan=1_000_000, actif_immobilise=700_000, actif_circulant=300_000, capitaux_propres=100_000,
            total_dettes=900_000, dettes_moins_un_an=600_000, emprunts_bancaires=300_000, disponibilites=10_000, concours_bancaires=90_000)


def test_reading_computes_the_balance_equation():
    r = reading([bilan(2024, **SOLID)], "s")["exercices"][0]
    assert (r["fonds_de_roulement"], r["tresorerie_nette"], r["bfr"]) == (400_000, 150_000, 250_000)
    # même besoin par l'autre côté du bilan : actif circulant hors trésorerie moins dettes à court terme
    assert r["bfr"] == 700_000 - 150_000 - 300_000
    assert (r["liquidite_generale"], r["liquidite_reduite"], r["solvabilite"], r["endettement"]) == (2.33, 2.0, 50.0, 40.0)


def test_reading_never_guesses_missing_maturities():
    partial = {k: v for k, v in SOLID.items() if k not in ("dettes_moins_un_an", "concours_bancaires")}
    out = reading([bilan(2024, **partial)])
    r = out["exercices"][0]
    assert r["fonds_de_roulement"] is None and r["tresorerie_nette"] is None and r["liquidite_generale"] is None and r["solvabilite"] == 50.0
    assert "bfr" not in {x["cle"] for x in out["lignes"]}
    assert reading([]) is None and reading(None) is None
    assert reading([{**bilan(2024, **SOLID), "type_bilan": "K"}]) is None, "les comptes consolidés décrivent le groupe"


def test_liasse_net_column_is_rebuilt_from_gross():
    item = {"bilanSaisi": {"dateCloture": "2024-12-31", "typeBilan": "C", "bilan": {"identite": {}, "detail": {"pages": [
        {"numero": 1, "liasses": [{"code": "BJ", "m1": "900", "m2": "300"}, {"code": "CO", "m1": "2000", "m2": "300", "m3": "1700"}]},
        {"numero": 2, "liasses": [{"code": "EG", "m1": "400", "m2": "999"}]}]}}}}
    assert reduce_bilan_saisi(item)["postes"] == {"actif_immobilise": 600, "total_actif": 1700, "dettes_moins_un_an": 400}


def test_balance_flags():
    with SessionLocal() as db:
        n = net(db)
        weak = n.company("FRAGILE", root=True, saisis=[bilan(y, **WEAK) for y in (2023, 2024)])
        n.company("SOLIDE", saisis=[bilan(2023, **WEAK), bilan(2024, **SOLID)])
        # Commerce de détail : fonds de roulement négatif, mais trésorerie positive
        shop = {**WEAK, "disponibilites": 200_000, "concours_bancaires": 0}
        n.company("COMMERCE", saisis=[bilan(y, **shop) for y in (2023, 2024)])
        odd = n.company("ECART", saisis=[bilan(2024, **{**SOLID, "total_actif": 990_000})])
        assert [f.entity_id for f in n.flags("TRESORERIE_NETTE_NEGATIVE")] == [weak.id]
        assert [f.entity_id for f in n.flags("BILAN_DESEQUILIBRE")] == [odd.id]


def test_confidential_income_statement_above_small_company_size():
    big = {**SOLID, "total_actif": 9_000_000, "total_bilan": 9_000_000}

    def years(code="2", **kw):
        return [{**bilan(y, **{**big, **kw}), "code_confidentialite": code} for y in (2024, 2025)]

    with SessionLocal() as db:
        n = net(db)
        hit = n.company("GRANDE", root=True, saisis=years(), tranche_effectif_salarie="22")
        n.company("PEU DE SALARIES", saisis=years(), tranche_effectif_salarie="11")
        n.company("PETIT BILAN", saisis=years(total_actif=5_000_000, total_bilan=5_000_000), tranche_effectif_salarie="22")
        n.company("COMPTES PUBLICS", saisis=years(code="0"), tranche_effectif_salarie="22")
        assert [f.entity_id for f in n.flags("CONFIDENTIALITE_HORS_SEUILS")] == [hit.id]


# ------------------------------------------------------------------ Offshore Leaks
def test_names_must_be_identical():
    assert company_same(["BOREAL TRADING SAS"], "Boreal Trading Ltd.")
    assert company_same(["BOREAL TRADING SAS"], "BOREAL TRADING, S.A.") and company_same(["BOREAL TRADING SAS"], "Boreal Trading S.A.R.L.")
    assert not company_same(["BOREAL TRADING SAS"], "Boreal Trading Europe Ltd")
    assert not company_same(["CAPITAL SAS"], "Capital Ltd"), "nom trop générique"
    assert person_same("TESTOV", "Ivan, Petrovich", "TESTOV Ivan") and person_same("TESTOV", "Ivan, Petrovich", "Mr. Ivan Petrovich Testov")
    assert person_same("LE GOFF", "Jean-Marc", "Jean-Marc Le Goff") and not person_same("LE GOFF", "Jean-Marc", "Jean Le Goff")
    assert not person_same("TESTOV", "Ivan", "Ivan Igor Testov"), "autre prénom inconnu du dossier"
    assert not person_same("TESTOV", None, "Ivan Testov")


def test_answer_without_result_is_a_failure():
    assert parse_batch({"q0": {"result": []}}, ["q0"]) == {"q0": []}
    for bad in ({}, {"error": "x"}, {"q0": {}}, []):
        with pytest.raises(ValueError):
            parse_batch(bad, ["q0"])
    c = parse_batch({"q0": {"result": [{"id": "12", "name": "X", "types": [{"id": "u", "name": "Officer"}]}, {"id": "../x", "name": "Y"}]}}, ["q0"])
    assert [(x["id"], x["type"]) for x in c["q0"]] == [("12", "Officer")]
    assert parse_node({"properties": {"country_codes": ["FRA;CHE"], "data_source": "Panama Papers"}})["pays"] == ["FRA", "CHE"]


class Engine:
    def __init__(self, n, ents):
        self.db, self.inv, self.entities, self.ahead, self.log, self.n = n.db, n.inv, {e.id: e for e in ents}, Ahead(), [], 0

    async def safe(self, label, coro, timeout=60):
        try:
            return await coro
        except HttpError:
            return None

    def record(self, res):
        self.n += 1
        return f"src-{self.n}"

    def logline(self, msg, level="info"):
        self.log.append((level, msg))


def dossier(db):
    n = net(db)
    root = n.company("BOREAL TRADING SAS", root=True)
    ents = [root, n.person("TESTOV", "Ivan"), n.person("MODELE", "Anna")]
    db.commit()  # le cache HTTP écrit dans sa propre session
    return n, root, ents


@respx.mock
def test_screen_separates_french_records_from_namesakes():
    answers = {"BOREAL TRADING SAS": [("1", "BOREAL TRADING LTD", "Entity"), ("9", "BOREAL SHIPPING LTD", "Entity")],
               "Ivan TESTOV": [("2", "Ivan Testov", "Officer")], "Anna MODELE": []}

    def reconcile(request):
        q = json.loads(request.content)["queries"]
        return httpx.Response(201, json={k: {"result": [{"id": i, "name": nm, "score": 90, "types": [{"name": t}]} for i, nm, t in answers[v["query"]]]}
                                         for k, v in q.items()})

    respx.post(f"{BASE}/api/v1/reconcile").mock(side_effect=reconcile)
    respx.get(f"{BASE}/api/v1/rest/nodes/1").respond(json={"id": 1, "properties": {"country_codes": ["VG"], "data_source": "Panama Papers"}})
    respx.get(f"{BASE}/api/v1/rest/nodes/2").respond(json={"id": 2, "properties": {"country_codes": ["FR"], "data_source": "Pandora Papers"}})
    with SessionLocal() as db:
        n, root, ents = dossier(db)
        eng = Engine(n, ents)
        out = asyncio.run(offshore.screen(eng, root))
        offshore.log_result(eng, out)
        assert [(x["id"], x["homonymie"]) for x in out["correspondances"]] == [("2", "moyen"), ("1", "eleve")]
        assert (out["societes"], out["personnes"], out["statut"]) == (1, 2, "ok") and eng.log[0][0] == "warning"
        docs = db.query(Document).filter_by(investigation_id=n.inv.id, kind="offshore").all()
        assert [d.entity_id for d in docs] == [ents[1].id]
        flags = n.flags("OFFSHORE_LEAKS")
        assert [(f.entity_id, f.severity) for f in flags] == [(ents[1].id, "low")] and "Pandora Papers" in flags[0].description


@respx.mock
def test_unreachable_database_is_never_an_empty_result(monkeypatch):
    async def no_wait(*_):
        return None

    monkeypatch.setattr("app.services.http.asyncio.sleep", no_wait)
    respx.post(f"{BASE}/api/v1/reconcile").respond(200, text="<html>maintenance</html>")
    with SessionLocal() as db:
        n, root, ents = dossier(db)
        root.label = "AUTRE NOM INEDIT"
        eng = Engine(n, ents)
        out = asyncio.run(offshore.screen(eng, root))
        offshore.log_result(eng, out)
        assert out["statut"] == "inaccessible" and out["erreur"] and "NON VÉRIFIÉ" in eng.log[0][1]
    assert registry.get("offshore_leaks").describe()["access"] == "libre"
