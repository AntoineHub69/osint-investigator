import os
import sys
from pathlib import Path

# Base SQLite isolée pour les tests (le code reste compatible PostgreSQL en production)
DB = Path(__file__).parent / "test.db"
if DB.exists():
    DB.unlink()
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"
os.environ["ENABLE_PRESS"] = "false"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import json

import pytest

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
