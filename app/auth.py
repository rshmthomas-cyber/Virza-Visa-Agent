"""Login, sessions and role-based access control (RBAC).

- Passwords are stored as PBKDF2-SHA256 hashes with a random salt (Python standard library).
- Login creates a random session token. The browser keeps it in an HttpOnly cookie; the
  database keeps only its SHA-256, so a leaked database cannot be replayed as a login.
- Every API endpoint declares `Depends(require_role(...))`. The role is checked on the server
  for every request; the UI hiding a button is never the protection. A test walks every route
  to prove each one has this dependency.

Roles: reviewer (MOCK-REV-001), officer (MOCK-VO-001, a SIMULATION of a visa officer), admin.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, Request

from . import audit, config, db

ROLES = ("reviewer", "officer", "admin")
COOKIE_NAME = "visa_session"
PBKDF2_ITERATIONS = 200_000


# ---------------------------------------------------------------- Password hashing
def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations))
    return hmac.compare_digest(digest.hex(), digest_hex)


# ---------------------------------------------------------------- Sessions
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def login(username: str, password: str) -> tuple[str, dict[str, Any]] | None:
    """Return (session_token, user) on success, None on failure. Both outcomes are audited."""
    user = db.q1("SELECT * FROM users WHERE username=?", (username,))
    if not user or not verify_password(password, user["password_hash"]):
        audit.record(actor=f"anonymous:{username[:40]}", action="login_failed")
        return None
    token = secrets.token_urlsafe(32)
    created = datetime.now(timezone.utc)
    expires = created + timedelta(hours=config.SESSION_HOURS)
    with db.tx() as c:
        c.execute("INSERT INTO sessions(token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
                  (_token_hash(token), user["id"], created.isoformat(timespec="seconds"),
                   expires.isoformat(timespec="seconds")))
    audit.record(actor=user["id"], action="login", detail={"role": user["role"]})
    return token, public_user(user)


def logout(token: str) -> None:
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (_token_hash(token),))


def user_for_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    row = db.q1("SELECT u.*, s.expires_at FROM sessions s JOIN users u ON u.id = s.user_id "
                "WHERE s.token_hash=?", (_token_hash(token),))
    if not row or row["expires_at"] < db.now():
        return None
    return public_user(row)


def public_user(row: dict[str, Any]) -> dict[str, Any]:
    """The user fields that are safe to return to the browser (never the password hash)."""
    return {"id": row["id"], "username": row["username"], "display_name": row["display_name"],
            "role": row["role"], "simulation": row["role"] == "officer"}


# ---------------------------------------------------------------- FastAPI dependency
def require_role(*allowed: str):
    """FastAPI dependency: `Depends(require_role("reviewer", "admin"))`.

    401 when not logged in; 403 (and an audit entry) when logged in with the wrong role.
    """
    unknown = set(allowed) - set(ROLES)
    if not allowed or unknown:
        raise ValueError(f"require_role needs one or more of {ROLES}, got {allowed}")

    def check(request: Request) -> dict[str, Any]:
        user = user_for_token(request.cookies.get(COOKIE_NAME))
        if user is None:
            raise HTTPException(status_code=401, detail="Login required")
        if user["role"] not in allowed:
            audit.record(actor=user["id"], action="access_denied",
                         detail={"path": request.url.path, "role": user["role"]})
            raise HTTPException(status_code=403, detail=f"Role '{user['role']}' cannot use this endpoint")
        return user

    check.allowed_roles = allowed          # read by the RBAC test that walks every route
    return check
