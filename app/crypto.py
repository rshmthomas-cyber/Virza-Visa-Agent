"""Encryption at rest for uploaded documents (Fernet: AES-128-CBC + HMAC-SHA256).

The key comes only from DOC_ENCRYPTION_KEY in .env (generated on first run by
app/bootstrap_env.py). Documents are written to disk only through encrypt_bytes(), so the
files under var/documents are unreadable without the key. Used from M5 (document collection).
"""
from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from . import config


class EncryptionKeyMissing(RuntimeError):
    pass


def _fernet(key: str | None = None) -> Fernet:
    key = key or config.doc_encryption_key()
    if not key:
        raise EncryptionKeyMissing("DOC_ENCRYPTION_KEY is not set. Run run.ps1 / run.sh once to generate it.")
    return Fernet(key.encode("ascii"))


def new_key() -> str:
    return Fernet.generate_key().decode("ascii")


def encrypt_bytes(data: bytes, key: str | None = None) -> bytes:
    return _fernet(key).encrypt(data)


def decrypt_bytes(token: bytes, key: str | None = None) -> bytes:
    """Raises cryptography.fernet.InvalidToken if the data was changed or the key is wrong."""
    return _fernet(key).decrypt(token)


__all__ = ["encrypt_bytes", "decrypt_bytes", "new_key", "EncryptionKeyMissing", "InvalidToken"]
