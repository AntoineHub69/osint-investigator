"""Migrations : base neuve, base de production antérieure à Alembic (données conservées), relance sans effet."""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text

from app.db import Base

BACKEND = Path(__file__).resolve().parents[1]
NEW = ("queued_at", "lease_owner", "lease_until", "attempts", "risk_score", "risk_detail", "sources_state")


@pytest.fixture
def database(tmp_path):
    """Base vide, du même type que celle de la suite."""
    url = os.environ["DATABASE_URL"]
    if url.startswith("sqlite"):
        yield f"sqlite:///{tmp_path / 'm.db'}"
        return
    import psycopg

    name, admin = "osint_test_migrations", url
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f"DROP DATABASE IF EXISTS {name}")
        c.execute(f"CREATE DATABASE {name}")
    yield url.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f"DROP DATABASE {name} WITH (FORCE)")


def migrate(url):
    subprocess.run([sys.executable, "-c", "from app.db import init_db; init_db()"], cwd=BACKEND, check=True,
                   env={**os.environ, "DATABASE_URL": url})


def engine_for(url):
    return create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1))


def test_new_database_matches_the_models(database):
    migrate(database)
    migrate(database)  # relance sans effet
    insp = inspect(engine_for(database))
    for name, table in Base.metadata.tables.items():
        assert {c["name"] for c in insp.get_columns(name)} == set(table.columns.keys()), name


def test_existing_database_is_upgraded_with_its_data(database):
    """Base telle que create_all l'a laissée en production : pas de table alembic_version, colonnes nouvelles absentes."""
    eng = engine_for(database)
    old = [t for n, t in Base.metadata.tables.items() if n not in ("investigation_checkpoints", "document_files", "document_pages", "index_nodes", "index_links")]
    Base.metadata.create_all(eng, tables=old)
    with eng.begin() as c:
        c.execute(text("DROP INDEX ix_investigations_queued_at"))
        c.execute(text("DROP INDEX ix_http_cache_fetched_at"))
        for col in NEW:
            c.execute(text(f"ALTER TABLE investigations DROP COLUMN {col}"))
        c.execute(text("ALTER TABLE http_cache DROP COLUMN size"))
        c.execute(text("ALTER TABLE watches DROP COLUMN last_attempt_at"))
        c.execute(text("INSERT INTO investigations (id, title, query, status, depth, options, progress, log, created_at, updated_at) "
                       "VALUES ('a', 'Ancienne', 'q', 'done', 1, '{}', 100, '[]', '2026-01-01 00:00:00', '2026-01-01 00:00:00')"))
        c.execute(text("INSERT INTO http_cache (key, url, status_code, body, fetched_at) VALUES ('k', 'u', 200, 'abcd', '2026-01-01 00:00:00')"))
    eng.dispose()
    migrate(database)
    with engine_for(database).connect() as c:
        assert c.execute(text("SELECT title, attempts, risk_score FROM investigations")).one() == ("Ancienne", 0, None)
        assert c.execute(text("SELECT size FROM http_cache")).scalar() == 4
