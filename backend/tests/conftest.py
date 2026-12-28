import os
import sys
from pathlib import Path

# Base SQLite isolée par défaut. TEST_DATABASE_URL lance la même suite sur PostgreSQL, comme en production :
# son schéma « public » est effacé au départ, elle doit donc être réservée aux tests (nom contenant « test »).
if url := os.environ.get("TEST_DATABASE_URL"):
    if "test" not in url.rsplit("/", 1)[-1]:
        raise SystemExit("TEST_DATABASE_URL doit désigner une base réservée aux tests")
    import psycopg

    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    os.environ["DATABASE_URL"] = url
else:
    DB = Path(__file__).parent / "test.db"
    DB.unlink(missing_ok=True)
    os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["ENABLE_PRESS"] = "false"
os.environ["REFERENTIALS_AUTOLOAD"] = "false"  # pas de téléchargement des référentiels pendant les tests
os.environ["WATCH_AUTO"] = "false"
os.environ["WORKER_PROCESS"] = "false"  # les réponses simulées (respx) n'existent que dans ce processus
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json

import pytest


@pytest.fixture(autouse=True)
def clean_state():
    """Chaque test part d'une base au schéma courant, d'une file vide et de sources sans pause."""
    from sqlalchemy import delete, update

    from app.db import SessionLocal, init_db
    from app.models import DocumentFile, DocumentPages, Investigation
    from app.services import jobs, sources

    init_db()
    sources.reset()
    jobs.RUNNING.clear()
    jobs._closing = False
    with SessionLocal() as db:
        db.execute(delete(DocumentPages))
        db.execute(delete(DocumentFile))
        db.execute(update(Investigation).where(Investigation.status.in_(("running", "pending"))).values(status="stopped"))
        db.commit()


FIX = Path(__file__).parent / "fixtures"


@pytest.fixture
def real_bodacc():
    return json.loads((FIX / "bodacc_danone.json").read_text())


@pytest.fixture
def real_annuaire():
    return json.loads((FIX / "annuaire_danone.json").read_text())


@pytest.fixture
def real_ratios():
    return json.loads((FIX / "ratios_danone.json").read_text())


@pytest.fixture(autouse=True)
def no_silent_rule_failure(request, monkeypatch):
    """L'isolation des contrôles protège la production, mais ne doit pas cacher un défaut du code aux tests : un contrôle
    interrompu fait échouer le test, sauf s'il porte la marque « donnees_abimees »."""
    if request.node.get_closest_marker("donnees_abimees"):
        yield
        return
    from app.services.redflags import FlagBuilder

    interrupted, guard = [], FlagBuilder.guard

    def watched(self, label, entity, rule, *args):
        before = len(self.skipped)
        guard(self, label, entity, rule, *args)
        interrupted.extend(self.skipped[before:])

    monkeypatch.setattr(FlagBuilder, "guard", watched)
    yield
    assert not interrupted, interrupted


def pytest_configure(config):
    config.addinivalue_line("markers", "donnees_abimees: données volontairement illisibles, des contrôles peuvent être interrompus")
