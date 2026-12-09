from __future__ import annotations

import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _no_live_keys(monkeypatch):
    for key in (
        "DEEPSEEK_API_KEY", "DEEPSEEK_BASE_URL", "DEEPSEEK_MODEL", "DEEPSEEK_THINKING",
        "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY",
        "OPENAI_API_KEY", "SERPER_API_KEY", "TAVILY_API_KEY", "SERPAPI_API_KEY",
        "CUSTOM_LLM_BASE_URL", "CUSTOM_LLM_API_KEY", "CUSTOM_LLM_MODEL",
        "CUSTOM_LLM_JSON_MODE", "CUSTOM_LLM_VISION",
    ):
        monkeypatch.delenv(key, raising=False)
    yield


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    import app.db as db

    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.sqlite")
    db.init_db()
    return db


@pytest.fixture()
def scabali():
    return ROOT / "tests" / "fixtures" / "Scabali_Store.xlsx", sorted((ROOT / "tests" / "fixtures" / "scabali_images").glob("*"))
