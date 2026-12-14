"""Shared fixtures. Every test gets its own temporary SQLite database and the mock AI provider, so the
suite runs fully offline and never touches storage/claims.db or the Gemini key."""
from __future__ import annotations

import pytest

from src.core import store


@pytest.fixture(autouse=True)
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAIMS_DB_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("CLAIMS_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    store.init_db()
    yield tmp_path


@pytest.fixture
def seeded(db):
    from src.core.seeding import load_all
    load_all()
    return db
