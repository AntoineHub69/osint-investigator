"""Politique par source : essais espacés, pause d'une source en panne, copie de secours, durée de cache, purge."""
import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx

from app.config import get_settings
from app.db import SessionLocal
from app.models import HttpCache
from app.services import http, sources

URL = "https://bodacc-datadila.opendatasoft.com/api/x"
BODACC = sources.policy_for(URL)


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    out = []

    async def sleep(d):
        out.append(d)

    monkeypatch.setattr(http.asyncio, "sleep", sleep)
    with SessionLocal() as db:
        db.query(HttpCache).delete()
        db.commit()
    return out


def age_cache(days):
    with SessionLocal() as db:
        for r in db.query(HttpCache):
            r.fetched_at = datetime.now(timezone.utc) - timedelta(days=days)
        db.commit()


def tracked(coro):
    health = sources.Health()

    async def run():
        sources.track(health)
        try:
            return await coro
        except http.HttpError as exc:
            return exc

    return asyncio.run(run()), health.state


def test_every_connector_has_its_policy():
    from app.connectors import registry

    known = {p.id for p in sources.POLICIES}
    assert {c.id for c in registry.ALL} <= known


@respx.mock
def test_waits_grow_between_attempts_then_failure_is_noted(waits):
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    res, state = tracked(http.request("GET", URL))
    assert isinstance(res, http.HttpError) and route.call_count == BODACC.retries
    long = [w for w in waits if w > 1]
    assert len(long) == BODACC.retries - 1 and long[0] < long[1] < long[2] and max(long) <= BODACC.cap * 1.2
    assert sources.status_of(state["bodacc"]) == "indisponible"
    assert [s["nom"] for s in sources.missing(state) if s["id"] == "bodacc"]


@respx.mock
def test_failing_source_is_paused_then_called_again(monkeypatch):
    route = respx.get(url__startswith=URL).mock(return_value=httpx.Response(503))
    for i in range(BODACC.pause_after + 3):
        tracked(http.request("GET", URL, params={"i": i}))
    assert route.call_count == BODACC.retries * BODACC.pause_after  # les suivantes échouent sans appel
    sources._paused_until["bodacc"] = 0
    route.mock(return_value=httpx.Response(200, text="{}"))
    res, state = tracked(http.request("GET", URL))
    assert res.status_code == 200 and state["bodacc"]["ok"] == 1 and not sources._failures


@respx.mock
def test_dated_copy_is_used_and_reported():
    route = respx.get(URL).mock(return_value=httpx.Response(200, text='{"a": 1}'))
    tracked(http.request("GET", URL))
    age_cache(5)
    route.mock(return_value=httpx.Response(503))
    res, state = tracked(http.request("GET", URL))
    assert res.json() == {"a": 1} and res.copy_reason
    assert sources.status_of(state["bodacc"]) == "copie"
    assert state["bodacc"]["copie_du"] == (datetime.now(timezone.utc) - timedelta(days=5)).date().isoformat()
    assert not any(s["id"] == "bodacc" for s in sources.missing(state))


@respx.mock
def test_ttl_can_be_set_per_source(monkeypatch):
    route = respx.get(URL).mock(return_value=httpx.Response(200, text="{}"))
    tracked(http.request("GET", URL))
    age_cache(0.1)
    tracked(http.request("GET", URL))
    assert route.call_count == 1
    monkeypatch.setattr(get_settings(), "source_ttl", {"bodacc": 3600})
    tracked(http.request("GET", URL))
    assert route.call_count == 2


def test_purge_by_age_and_volume():
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        for i, days in enumerate((0, 1, 2, 90)):
            db.add(HttpCache(key=f"k{i}", url=f"u{i}", status_code=200, body="x", size=600_000, fetched_at=now - timedelta(days=days)))
        db.commit()
    assert http.purge_cache(max_age_days=30, max_mb=1) == {"anciennes": 1, "volume": 2}
    with SessionLocal() as db:
        assert [r.key for r in db.query(HttpCache)] == ["k0"]


def test_unknown_state_is_not_presented_as_verified():
    assert sources.report(None) == []
