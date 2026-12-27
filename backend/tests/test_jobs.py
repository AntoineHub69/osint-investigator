"""File d'attente : attribution, bail, reprise automatique, limite d'essais, arrêt et fermeture du serveur."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.config import get_settings
from app.db import SessionLocal
from app.models import Investigation, InvestigationCheckpoint
from app.services import jobs


def add(status="pending", **kw):
    with SessionLocal() as db:
        inv = Investigation(title="t", query="552032534", status=status, log=kw.pop("log", []), **kw)
        db.add(inv)
        db.commit()
        return inv.id


def get(inv_id):
    with SessionLocal() as db:
        return db.get(Investigation, inv_id)


def ago(**kw):
    return datetime.now(timezone.utc) - timedelta(**kw)


def test_oldest_first_and_never_twice():
    second, first = add(queued_at=ago(minutes=1)), add(queued_at=ago(minutes=5))
    with SessionLocal() as db:
        assert jobs.position(db, db.get(Investigation, second)) == 2
    assert [jobs.claim(), jobs.claim(), jobs.claim()] == [first, second, None]
    assert get(first).lease_owner == jobs.OWNER


def test_live_lease_is_respected_and_expired_one_taken_over():
    live = add("running", lease_owner="autre", lease_until=ago(seconds=-60))
    assert jobs.claim() is None
    lost = add("running", lease_owner="autre", lease_until=ago(seconds=1))
    assert jobs.claim() == lost
    assert get(lost).attempts == 1 and "reprise automatique" in get(lost).log[-1]["msg"]
    assert get(live).lease_owner == "autre"
    assert jobs._renew(live) == "perdu" and jobs._renew(lost) == "ok"


def test_investigation_from_a_previous_version_is_recovered():
    recent, old = add("running", updated_at=ago(seconds=30)), add("running", updated_at=ago(minutes=20))
    assert jobs.claim() == old and jobs.claim() is None
    assert get(recent).status == "running"


def test_gives_up_after_repeated_failures_without_progress():
    limit = get_settings().resume_max_attempts
    inv_id = add("running", lease_until=ago(seconds=1), attempts=limit, log=[{"msg": "x", "mem": 371}])
    assert jobs.claim() is None
    inv = get(inv_id)
    assert inv.status == "error" and "manque de mémoire (dernière mesure : 371 Mo)" in inv.error


@pytest.fixture
def slow_job(monkeypatch):
    """Investigation simulée qui ne se termine jamais d'elle-même."""
    started = []

    async def run(self):
        started.append(self.inv.id)
        self.write(self.save_state)
        await asyncio.sleep(60)

    monkeypatch.setattr("app.services.investigation.Investigator.run", run)
    return started


async def until(cond):
    for _ in range(200):
        if cond():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("délai dépassé")


def test_server_shutdown_returns_the_job_to_the_queue(slow_job):
    inv_id = add()

    async def scenario():
        jobs.kick()
        await until(lambda: slow_job)
        await jobs.shutdown()

    asyncio.run(scenario())
    inv = get(inv_id)
    assert inv.status == "pending" and inv.lease_owner is None and "reprendra automatiquement" in inv.log[-1]["msg"]
    with SessionLocal() as db:
        assert db.get(InvestigationCheckpoint, (inv_id, "etat"))


def test_user_stop_starts_the_next_one(slow_job):
    first, second = add(queued_at=ago(minutes=2)), add(queued_at=ago(minutes=1))

    async def scenario():
        jobs.kick()
        await until(lambda: slow_job)
        assert get(second).status == "pending"
        with SessionLocal() as db:
            await jobs.stop(db, db.get(Investigation, first))
        await until(lambda: second in slow_job)
        await jobs.shutdown()

    asyncio.run(scenario())
    assert get(first).status == "stopped" and "arrêtée par l'utilisateur" in get(first).log[-1]["msg"]
    with SessionLocal() as db:
        assert db.get(InvestigationCheckpoint, (first, jobs.STOP)) is None


def test_stop_reaches_a_job_run_by_another_instance(monkeypatch):
    inv_id = add("running", lease_owner="autre", lease_until=ago(seconds=-60))

    async def scenario():
        with SessionLocal() as db:
            await jobs.stop(db, db.get(Investigation, inv_id))

    asyncio.run(scenario())
    assert get(inv_id).status == "running"
    monkeypatch.setattr(jobs, "OWNER", "autre")
    assert jobs._renew(inv_id) == "arret"
    jobs._settle(inv_id, "autre")
    assert get(inv_id).status == "stopped"


def test_resume_route_requires_recorded_steps():
    from fastapi.testclient import TestClient

    from app.main import app

    inv_id = add("error")
    with TestClient(app) as client:
        assert client.post(f"/api/investigations/{inv_id}/resume").status_code == 409
        out = client.get(f"/api/investigations/{inv_id}").json()
        assert out["reprenable"] is False and out["position"] is None and out["sources_etat"] == []
        assert client.delete(f"/api/investigations/{inv_id}").status_code == 204
