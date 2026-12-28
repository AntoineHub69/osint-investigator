"""Défauts relevés par l'auto-diagnostic : données partielles, fausses alertes, réponses trompeuses des sources, phrases coupées."""
import copy
import random
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from pathlib import Path

import httpx
import pytest
import respx

from app.connectors import registry
from app.connectors.inpi import _token
from app.config import get_settings
from app.db import SessionLocal
from app.models import Event, HttpCache
from app.services import http, sources
from app.services.act_facts import extract_facts
from app.services.ocr import Page, find_capital_operations
from app.services.redflags import detect_red_flags
from app.services.report import render_pdf_isolated

from .test_legality import bilan, net

TODAY = date(2026, 12, 22)
ACTIVE = {"date_creation": "2005-03-01", "tranche_effectif_salarie": "11", "activite_principale": "25.62B"}
READ = {"count": 3, "depots_comptes": [], "radiations": [], "transferts_siege": []}  # BODACC consulté


@pytest.fixture
def n():
    with SessionLocal() as db:
        yield net(db)
        db.rollback()


def flags(n) -> dict[str, list]:
    n.db.flush()
    out: dict[str, list] = {}
    for f in detect_red_flags(n.db, n.inv, today=TODAY):
        out.setdefault(f.code, []).append(f)
    return out


def event(n, ent, category, day, text=""):
    n.add(Event(investigation_id=n.inv.id, entity_id=ent.id, date=day, category=category, title=category, description=text,
                source_id="b", data={}))


def read_bodacc(ent, **changes):
    ent.data = {**ent.data, "bodacc": {**READ, **changes}}


# ------------------------------------------------------------------ une donnée abîmée n'arrête qu'un contrôle
@pytest.mark.donnees_abimees
def test_broken_item_only_stops_its_own_check(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    read_bodacc(root)
    event(n, root, "bodacc_collective", date(2026, 5, 1), "Jugement d'ouverture")
    root.data = {**root.data, "gouvernance": ["illisible"]}
    found = flags(n)
    assert "PROCEDURE_COLLECTIVE" in found and "COMPTES_NON_DEPOSES" in found
    skipped = root.data["controles_legaux"]["non_evalues"]
    assert "changements de commissaire aux comptes" in {s["controle"] for s in skipped}
    assert "changements de commissaire aux comptes" in n.inv.risk_detail["controles_interrompus"]


@pytest.mark.donnees_abimees
def test_rules_survive_any_missing_value(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    read_bodacc(root, radiations=["2018-04-02"], transferts_siege=["2025-01-01", "2026-01-01"])
    person = n.person("DURAND")
    n.link(person, root, role="Président")
    root.data = {**root.data, "gouvernance": [{"date": "2024-01-01", "roles": [{"role": "Commissaire aux comptes titulaire", "nom": "A"}]}],
                 "adresse_partagee": {"nombre_societes": 7, "adresse": "1 rue X", "liens_dirigeants": [{"motif": "dirigeant_commun"}]},
                 "comptes_inpi": {"source_id": "s", "bilans_saisis": [bilan(2024), bilan(2025)]}}
    n.db.flush()
    reference = copy.deepcopy(root.data)

    def places(node, path=()):
        items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
        for key, value in items:
            yield (*path, key)
            yield from places(value, (*path, key))

    todo = list(places(reference))
    for path in random.Random(1).sample(todo, min(60, len(todo))):
        data = copy.deepcopy(reference)
        node = data
        for key in path[:-1]:
            node = node[key]
        node[path[-1]] = None
        root.data = data
        detect_red_flags(n.db, n.inv, today=TODAY)  # ne doit jamais lever d'exception


# ------------------------------------------------------------------ fausses alertes
def test_missing_accounts_need_bodacc_and_a_form_that_files_accounts(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    assert "COMPTES_NON_DEPOSES" not in flags(n)  # BODACC en panne : rien n'a été vérifié
    read_bodacc(root)
    assert "COMPTES_NON_DEPOSES" in flags(n)
    for form in ("6540", "9220"):  # société civile immobilière, association
        root.data = {**root.data, "identite": {**root.data["identite"], "nature_juridique": form}}
        assert "COMPTES_NON_DEPOSES" not in flags(n)
    read_bodacc(root, depots_comptes=["2020-12-31", "2021-12-31"])  # elle déposait ses comptes, puis a cessé
    assert "COMPTES_NON_DEPOSES" in flags(n)


def test_seat_transfer_is_not_a_closure(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    read_bodacc(root, radiations=["2018-04-02"], depots_comptes=["2024-12-31", "2025-12-31"])
    assert "RADIATION" not in flags(n)
    read_bodacc(root, radiations=["2026-04-02"], depots_comptes=["2024-12-31"])  # plus rien depuis : à vérifier
    assert [f.severity for f in flags(n)["RADIATION"]] == ["low"]


def test_auditor_is_not_a_manager_of_its_clients(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    auditor, boss = n.person("AUDIT"), n.person("PATRON")
    for who, role in ((auditor, "Commissaire aux comptes titulaire"), (boss, "Gérant")):
        n.link(who, root, role=role)
        for i in range(9):
            client = n.company(f"{who.label}-{i}", **ACTIVE)
            n.link(who, client, role=role)
            if i < 3:
                event(n, client, "bodacc_collective", date(2024, 1, 1))
    found = flags(n)
    for code in ("MULTI_MANDATS", "SOCIETES_DEFAILLANTES_DIRIGEANT"):
        assert [f.entity_id for f in found[code]] == [boss.id]


def test_possible_namesakes_weigh_less(n):
    root = n.company("CIBLE", root=True, **ACTIVE)
    person = n.person("MARTIN")
    n.link(person, root, role="Gérant")
    for i in range(3):
        other = n.company(f"F{i}", **ACTIVE)
        n.link(person, other, role="Gérant")
        event(n, other, "bodacc_collective", date(2024, 1, 1))
    assert flags(n)["SOCIETES_DEFAILLANTES_DIRIGEANT"][0].severity == "high"
    person.data = {**person.data, "date_de_naissance": None}
    found = flags(n)
    assert found["SOCIETES_DEFAILLANTES_DIRIGEANT"][0].severity == "medium"
    assert "homonymes" in found["SOCIETES_DEFAILLANTES_DIRIGEANT"][0].description
    assert all(f.confidence == 0.5 for f in found["PROCEDURE_COLLECTIVE_LIEE"])


def test_circular_management_is_recognised(n):
    a, b, c = n.company("A", root=True, **ACTIVE), n.company("B", **ACTIVE), n.company("C", **ACTIVE)
    n.link(b, a, "dirigeant_pm")
    n.link(c, b, "dirigeant_pm")
    flag = flags(n)["STRUCTURE_COMPLEXE"][0]
    assert flag.severity == "medium" and "2 niveaux" in flag.title
    n.link(a, c, "dirigeant_pm")
    flag = flags(n)["STRUCTURE_COMPLEXE"][0]
    assert flag.severity == "high" and "circulaire" in flag.title
    assert {x["societe"] for x in flag.evidence[0]["boucle"]} == {"A", "B", "C"}


# ------------------------------------------------------------------ sources : une réponse 200 trompeuse n'est pas « aucun résultat »
CALLS = {
    "annuaire": lambda: registry.annuaire.get_company("552032534"), "bodacc": lambda: registry.bodacc.announcements("552032534"),
    "ratios_inpi_bce": lambda: registry.ratios.financials("552032534"), "decp": lambda: registry.decp.marches("552032534"),
    "boamp": lambda: registry.boamp.attributions("CIBLE"), "amf": lambda: registry.amf.listing(), "gels_avoirs": lambda: registry.gels.names(),
}


@pytest.fixture
def fast(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(http.asyncio, "sleep", sleep)
    with SessionLocal() as db:  # aucune copie de secours laissée par un autre test
        db.query(HttpCache).delete()
        db.commit()
    sources.reset()
    yield waits
    sources.reset()


async def attempt(call) -> tuple[bool, dict]:
    health = sources.Health()
    sources.track(health)
    http._clients.clear()
    try:
        await call()
        return True, health.state
    except http.HttpError:
        return False, health.state


@pytest.mark.parametrize("body", ["<html>maintenance</html>", '{"results": [{"siren"', "{}"])
@pytest.mark.parametrize("source", CALLS)
@respx.mock
def test_misleading_answer_counts_as_a_failure(source, body, fast):
    import asyncio

    respx.route().mock(return_value=httpx.Response(200, text=body))
    ok, state = asyncio.run(attempt(CALLS[source]))
    assert not ok and sources.status_of(state[source]) == "indisponible"


@respx.mock
def test_announced_maintenance_and_long_quota_stop_early(fast):
    import asyncio

    route = respx.route()
    for answer, calls in ((httpx.Response(503, text="Site en maintenance"), 3), (httpx.Response(429, headers={"Retry-After": "300"}), 1)):
        sources.reset()
        route.mock(return_value=answer)
        before = route.call_count
        asyncio.run(attempt(CALLS["bodacc"]))
        asyncio.run(attempt(CALLS["bodacc"]))  # source en pause : elle n'est pas rappelée
        assert route.call_count == before + calls
    assert sources.paused(sources.policy_for("https://bodacc-datadila.opendatasoft.com/")) > 200


@respx.mock
def test_missing_inpi_token_is_not_kept(fast, monkeypatch):
    import asyncio

    monkeypatch.setattr(get_settings(), "inpi_username", "u")
    monkeypatch.setattr(get_settings(), "inpi_password", "p")
    monkeypatch.setitem(_token, "value", None)
    respx.route().mock(return_value=httpx.Response(200, text="{}"))
    ok, _ = asyncio.run(attempt(lambda: registry.inpi.company("552032534")))
    assert not ok and _token["value"] is None


# ------------------------------------------------------------------ rapport PDF : un seul rendu à la fois
def test_reports_are_rendered_one_at_a_time(monkeypatch):
    running, peak = [], []

    def fake_run(cmd, **_):
        running.append(cmd)
        peak.append(len(running))
        time.sleep(0.05)
        if cmd[2] == "app.services.pdf_parts":
            Path(cmd[4]).write_bytes(b"%PDF")
        running.pop()
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(render_pdf_isolated, ["a", "b", "c"]))
    assert peak == [1] * 6  # lecture de la base puis mise en page, pour chacun


# ------------------------------------------------------------------ actes : une ligne blanche au milieu d'une phrase
def test_paragraph_break_inside_a_sentence():
    text = ("Monsieur Jean DURAND cède à la société HOLDING DURAND, qui accepte, 250 actions de la société\n\nMATIALGO moyennant le prix de "
            "75 000 euros.\n\nL'assemblée décide d'augmenter le capital social d'une somme de 50 000 euros, pour le porter de\n\n"
            "10 000 euros à 60 000 euros, par la création de 5 000 actions nouvelles.")
    sale, increase = find_capital_operations([Page.native(1, text)])
    assert sale["type"] == "cession" and sale["resume"] == "75 000 € contre 250 actions"
    assert increase["type"] == "augmentation_capital"
    assert increase["resume"] == "50 000 € contre 5 000 actions; capital porté de 10 000 € à 60 000 €"


@pytest.mark.parametrize("text, name, role", [
    ("Madame Claire MARTIN est nommée en qualité de président pour une durée de trois exercices.", "MARTIN", "president"),
    ("Est nommé gérant de la société Monsieur Paul DURAND, pour une durée illimitée.", "DURAND", "gerant"),
])
def test_appointment_in_the_passive_voice(text, name, role):
    found = extract_facts([Page.native(1, text)], None)["mandats"]
    assert [(m["action"], m["qui"]["nom"], m["fonction"]) for m in found] == [("nomination", name, role)]
