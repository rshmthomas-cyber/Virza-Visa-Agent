"""SQLite access: one shared connection, a lock, and four tiny helpers (tx, q, q1, now).

Adapted from Attenara app/db.py. The difference: the connection is opened lazily from
config.db_path(), and reset() closes it, so tests can point each test at its own temporary
database. The schema lives in app/schema.sql and is applied on first connect (idempotent).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from . import config

SCHEMA_FILE = Path(__file__).with_name("schema.sql")

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None


def now() -> str:
    """UTC timestamp, ISO 8601, second precision."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    """Return the shared connection, opening it (and creating tables) on first use."""
    global _conn
    with _lock:
        if _conn is None:
            c = sqlite3.connect(config.db_path(), check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            c.executescript(SCHEMA_FILE.read_text(encoding="utf-8"))
            _add_missing_columns(c)
            c.commit()
            _conn = c
        return _conn


# Columns added after the first release of a table: added in place to older databases.
ADDED_COLUMNS = {"outbox": ["source", "model", "prompt_sha256", "output_sha256", "parts", "steps"],
                 "qualifications": ["facts", "decided_by", "actor"],
                 "review_items": ["decision", "thread_id"],
                 "documents": ["sha256", "size_bytes", "mime", "checks", "uploaded_by", "superseded_by"],
                 "form_fields": ["status", "source_detail", "note", "reviewed_by", "reviewed_at"]}


def _add_missing_columns(c: sqlite3.Connection) -> None:
    for table, columns in ADDED_COLUMNS.items():
        have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
        for col in columns:
            if col not in have:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")


def reset() -> None:
    """Close the connection. The next call to conn() opens config.db_path() again."""
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn = None


_depth = 0      # how many tx() blocks are open (only touched while holding _lock)


@contextmanager
def tx() -> Iterator[sqlite3.Connection]:
    """A transaction: commits on success, rolls back on any exception.

    Nested tx() blocks join the outer one: only the outermost block commits or rolls back.
    So "mark email sent + change case state + audit it" is all-or-nothing even though each
    helper opens its own tx()."""
    global _depth
    with _lock:
        c = conn()
        _depth += 1
        try:
            yield c
            if _depth == 1:
                c.commit()
        except Exception:
            if _depth == 1:
                c.rollback()
            raise
        finally:
            _depth -= 1


def q(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def q1(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, default=str, sort_keys=True)


def loads(s: str | None, default: Any = None) -> Any:
    if not s:
        return default
    try:
        return json.loads(s)
    except ValueError:
        return default
