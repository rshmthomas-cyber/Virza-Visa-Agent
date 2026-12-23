"""Encryption round-trip, first-run .env bootstrap, and the app starting with no Gemini key."""
import pytest
from cryptography.fernet import Fernet

from app import bootstrap_env, crypto


def test_encryption_round_trip():
    data = b"SAMPLE passport scan bytes"
    token = crypto.encrypt_bytes(data)
    assert token != data and b"SAMPLE" not in token
    assert crypto.decrypt_bytes(token) == data


def test_wrong_key_cannot_decrypt():
    token = crypto.encrypt_bytes(b"secret")
    with pytest.raises(crypto.InvalidToken):
        crypto.decrypt_bytes(token, key=crypto.new_key())


def test_missing_key_fails_clearly(monkeypatch):
    monkeypatch.delenv("DOC_ENCRYPTION_KEY")
    with pytest.raises(crypto.EncryptionKeyMissing):
        crypto.encrypt_bytes(b"x")


def test_bootstrap_creates_env_and_generates_key_once(tmp_path):
    (tmp_path / ".env.example").write_text("LLM_PROVIDER=auto\nDOC_ENCRYPTION_KEY=\nPORT=8000\n", encoding="utf-8")
    actions = bootstrap_env.ensure_env(tmp_path)
    assert len(actions) == 2
    text = (tmp_path / ".env").read_text(encoding="utf-8")
    key = text.split("DOC_ENCRYPTION_KEY=")[1].splitlines()[0]
    Fernet(key.encode())                                   # a valid Fernet key
    assert bootstrap_env.ensure_env(tmp_path) == []        # second run changes nothing
    assert (tmp_path / ".env").read_text(encoding="utf-8") == text


def test_app_runs_offline_with_no_gemini_key(client):
    health = client.get("/api/health").json()
    assert health["sandbox"] is True
    assert health["providers"]["LLM_PROVIDER"] == "fake"
    assert "GEMINI_API_KEY" not in str(health)


def test_ui_shell_pages_carry_the_sandbox_banner(client):
    for path in ("/login", "/app"):
        assert "SYNTHETIC DATA ONLY" in client.get(path).text
