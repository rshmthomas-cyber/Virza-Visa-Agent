"""Shared test setup: every test runs offline in its own temporary sandbox.

- VISA_DATA_DIR -> a fresh tmp folder per test (own SQLite file and Chroma folder)
- LLM_PROVIDER=fake and no GEMINI_API_KEY -> no network, deterministic
- EMBEDDING_PROVIDER=hash -> no model download
"""
from __future__ import annotations

import os

# Set before any app module is imported, so nothing ever touches the real var/ folder or network.
os.environ["LLM_PROVIDER"] = "fake"
os.environ["EMBEDDING_PROVIDER"] = "hash"
os.environ["ANONYMIZED_TELEMETRY"] = "False"

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import db, providers, signoff, workflow

PASSWORDS = {"reviewer": "test-review-pw", "officer": "test-officer-pw", "admin": "test-admin-pw"}


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setenv("VISA_DATA_DIR", str(tmp_path / "var"))
    monkeypatch.setenv("LLM_PROVIDER", "fake")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hash")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("DOC_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("DEMO_PASSWORD_REVIEWER", PASSWORDS["reviewer"])
    monkeypatch.setenv("DEMO_PASSWORD_OFFICER", PASSWORDS["officer"])
    monkeypatch.setenv("DEMO_PASSWORD_ADMIN", PASSWORDS["admin"])
    db.reset()
    providers.reset()
    workflow.reset()
    signoff.reset()
    yield tmp_path
    workflow.reset()
    signoff.reset()
    db.reset()
    providers.reset()


@pytest.fixture
def seeded():
    from app import seed
    return seed.seed_all()


@pytest.fixture
def client(seeded):
    from app.main import app
    with TestClient(app) as c:
        yield c


def login(client: TestClient, role: str) -> TestClient:
    res = client.post("/api/auth/login", json={"username": role, "password": PASSWORDS[role]})
    assert res.status_code == 200, res.text
    return client
