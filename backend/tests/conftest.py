from __future__ import annotations

import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, monkeypatch):
    """Setiap test memakai database dan folder file sendiri."""
    from app import config, db

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test.db'}")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("AUTH_MODE", "none")
    monkeypatch.setenv("SEED_DEFAULT_CATEGORIES", "true")  # tes memakai master bawaan
    config.get_settings.cache_clear()
    db.init_engine()
    yield
    config.get_settings.cache_clear()


@pytest.fixture
def session():
    from app import db

    gen = db.get_session()
    s = next(gen)
    yield s
    gen.close()
