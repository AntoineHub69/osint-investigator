"""Collecte : identifiants inexploitables, sociétés non servies au premier essai, plafond d'entités, listes de dépôts INPI."""
import asyncio

import httpx
import pytest
import respx
from sqlalchemy import select

from app.config import get_settings
from app.connectors import registry
from app.connectors.base import ConnectorResult
from app.db import SessionLocal
from app.models import Entity, HttpCache, Investigation
from app.services import investigation as engine
from app.services import jobs, sources
from app.services.http import HttpError, ResponseTooLarge
from app.services.normalize import officer_company_key, valid_siren

from .test_resume import ACTS, new_investigation, world  # noqa: F401
from .test_unlimited_reading import no_wait  # noqa: F401

ROOT = "552032534"
SOURCE = ConnectorResult(connector="annuaire", source_name="Annuaire", url="https://annuaire.test", data=None, payload={})


def pm(siren, name):
    return {"type_dirigeant": "personne morale", "siren": siren, "denomination": name, "qualite": "Président"}


def fiche(siren, dirigeants=()):
    return {"siren": siren, "nom_complet": f"SOCIETE {siren}", "dirigeants": list(dirigeants), "siege": {}}


@pytest.fixture
def registre(monkeypatch):
    """Annuaire simulé : fiches par SIREN, ou erreur à lever ; note chaque demande."""
    fiches, asked = {}, []

    async def get_company(siren):
        asked.append(siren)
        out = fiches.get(siren)
        if isinstance(out, list):  # réponses successives
            out = out.pop(0) if len(out) > 1 else out[0]
        if isinstance(out, Exception):
            raise out
        return SOURCE.__class__(**{**SOURCE.__dict__, "data": out}) if out else None

    async def nothing(*a, **kw):
        return None

    monkeypatch.setattr(registry.annuaire, "get_company", get_company)
    monkeypatch.setattr(registry.ratios, "financials", nothing)
    monkeypatch.setattr(registry.bodacc, "announcements", nothing)
    monkeypatch.setattr(engine, "RETRY_PAUSE", 0)
    return fiches, asked


def cascade(depth=2, options=None):
    with SessionLocal() as db:
        inv = Investigation(title="t", query=ROOT, root_siren=ROOT, depth=depth, options=options or {}, log=[])
        db.add(inv)
        db.commit()
        e = engine.Investigator(db, inv)

        async def go():
            await e.process_company(ROOT, 0)
            await e.cascade()

        asyncio.run(go())
        root = e.entities[f"company:{ROOT}"]
        e.note_truncation(root)
        db.commit()
        return {k: (x.siren, dict(x.data or {})) for k, x in e.entities.items()}, [line["msg"] for line in inv.log], root.data


def test_unusable_company_numbers():
    assert valid_siren(ROOT) and not any(map(valid_siren, (None, "", "0", "000000000", "12345678", "HRB123456", 552032534)))
    assert officer_company_key(pm("0", "Holding BV")) == officer_company_key(pm("0", "HOLDING BV")) == ("sans_siren:holding bv", None)
    assert officer_company_key(pm("0", None)) is None


def test_annuaire_is_never_called_with_a_bad_number():
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=httpx.Response(400))
        assert asyncio.run(registry.annuaire.get_company("0")) is None
        assert not route.called


def test_foreign_officers_are_kept_apart_and_never_requested(registre):
    fiches, asked = registre
    fiches[ROOT] = fiche(ROOT, [pm("0", "ALPHA BV"), pm("0", "BETA GMBH")])
    found, _, _ = cascade()
    assert asked == [ROOT]
    assert {k: s for k, (s, _) in found.items() if k != f"company:{ROOT}"} == {"sans_siren:alpha bv": None, "sans_siren:beta gmbh": None}


def test_company_lost_to_a_slow_source_is_asked_again(registre):
    fiches, asked = registre
    fiches[ROOT] = fiche(ROOT, [pm("111111111", "MERE")])
    fiches["111111111"] = [HttpError("lent", None), fiche("111111111", [pm("222222222", "GRAND-MERE")])]
    fiches["222222222"] = fiche("222222222")
    found, log, _ = cascade()
    assert asked == [ROOT, "111111111", "111111111", "222222222"]
    data = found["company:111111111"][1]
    assert data["identite"]["siren"] == "111111111" and "collecte_incomplete" not in data
    assert any("1/1 société(s) récupérée(s)" in m for m in log)


def test_company_skipped_while_source_is_down_is_not_called_unknown(registre):
    fiches, _ = registre
    sirens = [f"{i}" * 9 for i in range(1, 8)]
    fiches[ROOT] = fiche(ROOT, [pm(s, s) for s in sirens])
    fiches.update({s: HttpError("panne", 503) for s in sirens})
    found, _, _ = cascade(depth=1)
    assert all(found[f"company:{s}"][1].get("collecte_incomplete") and not found[f"company:{s}"][1].get("introuvable") for s in sirens)


def test_slow_answer_leaves_time_for_another_try():
    policy = sources.policy_for("https://recherche-entreprises.api.gouv.fr/search")
    assert 2 * policy.timeout + policy.base * 1.2 < engine.LINKED_STEP_TIMEOUT
    with SessionLocal() as db:
        db.query(HttpCache).delete()
        db.commit()
    seen = []

    def answer(request):
        seen.append(request.extensions["timeout"]["read"])
        if len(seen) == 1:
            raise httpx.ReadTimeout("lent")
        return httpx.Response(200, json={"results": [fiche(ROOT)]})

    with respx.mock() as router, pytest.MonkeyPatch.context() as mp:
        mp.setattr(sources.Policy, "delay", lambda self, attempt: 0)
        router.route().mock(side_effect=answer)
        assert asyncio.run(registry.annuaire.get_company(ROOT)).data["siren"] == ROOT
    assert seen == [policy.timeout] * 2


def test_truncated_collection_says_what_is_missing(registre):
    fiches, _ = registre
    sirens = [f"{i}" * 9 for i in range(1, 8)]
    fiches[ROOT] = fiche(ROOT, [pm(s, s) for s in sirens])
    _, log, data = cascade(options={"max_entities": 4})
    cut = data["collecte_tronquee"]
    assert (cut["plafond"], cut["societes_ecartees"], cut["personnes_ecartees"]) == (4, 4, 0)
    assert any("Plafond de 4 entités atteint" in m and "4 société(s)" in m for m in log)
    _, _, data = cascade(options={"max_entities": 50})
    assert "collecte_tronquee" not in data


def test_cap_is_checked_when_launching(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(jobs, "kick", lambda: None)
    client, limit = TestClient(app), get_settings().max_entities_limit
    for bad in (10, limit + 1, "500", True):
        assert client.post("/api/investigations", json={"query": ROOT, "options": {"max_entities": bad}}).status_code == 422
    out = client.post("/api/investigations", json={"query": ROOT, "options": {"max_entities": 500}}).json()
    assert out["options"]["max_entities"] == 500
    with SessionLocal() as db:
        db.get(Investigation, out["id"]).status = "done"
        db.commit()
    again = client.post(f"/api/investigations/{out['id']}/rerun?max_entities=99999").json()
    assert again["options"]["max_entities"] == limit


# ------------------------------------------------------------------ lecture des actes
def lists(monkeypatch, answer):
    asked = []

    async def attachments(siren):
        asked.append(siren)
        out = answer(len(asked))
        if isinstance(out, Exception):
            raise out
        return ConnectorResult(connector="inpi_rne", source_name="INPI", url="https://inpi.test", data={"documents": out}, payload={})

    monkeypatch.setattr(registry.inpi, "attachments", attachments)
    return asked


def outcome(inv_id):
    with SessionLocal() as db:
        inv = db.get(Investigation, inv_id)
        root = db.scalar(select(Entity).where(Entity.investigation_id == inv_id, Entity.is_root.is_(True)))
        return inv.error, root.data["lecture_actes"]["societes"][0]


@pytest.mark.parametrize("error, motif, unavailable", [
    (HttpError("HTTP 404", 404), "aucun dossier", False),
    (ResponseTooLarge("trop gros", 200), "trop volumineuse", True),
])
def test_definitive_refusal_does_not_fail_the_reading_forever(world, monkeypatch, no_wait, error, motif, unavailable):  # noqa: F811
    lists(monkeypatch, lambda n: error)
    inv_id = new_investigation()
    world.run(inv_id)
    err, bucket = outcome(inv_id)
    assert not err and motif in bucket["depots_motif"] and bucket["depots_indisponibles"] is unavailable


def test_unanswered_list_is_asked_again_then_explained(world, monkeypatch, no_wait):  # noqa: F811
    down = True
    lists(monkeypatch, lambda n: HttpError("panne", 503) if down else ACTS)
    inv_id = new_investigation()
    world.run(inv_id)
    err, _ = outcome(inv_id)
    assert "Lecture des actes (INPI sans réponse : liste des dépôts non obtenue pour DANONE)" in err
    down = False
    with SessionLocal() as db:
        jobs.enqueue(db, db.get(Investigation, inv_id), fresh=False)
    world.run(inv_id)
    err, bucket = outcome(inv_id)
    assert not err and not bucket["depots_indisponibles"] and len(bucket["documents"]) == len(ACTS)
