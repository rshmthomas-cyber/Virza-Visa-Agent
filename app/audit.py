"""Tamper-evident audit log: every agent step, email, decision, approval and role action.

Each row stores the SHA-256 of (previous row's hash + this row's fields). Editing or deleting
any row breaks every hash after it, and verify_chain() reports the first broken row.
Adapted from Attenara app/governance.py (audit / verify_audit_chain); added case_id so a
case's timeline can be filtered, and a CSV export.
"""
from __future__ import annotations

import csv
import hashlib
import io
from typing import Any

from . import db

GENESIS = "GENESIS"
CSV_COLUMNS = ["id", "ts", "actor", "action", "case_id", "detail", "prev_hash", "hash"]


def _hash(prev: str, ts: str, actor: str, action: str, case_id: str, detail: str) -> str:
    return hashlib.sha256(f"{prev}|{ts}|{actor}|{action}|{case_id}|{detail}".encode("utf-8")).hexdigest()


def record(actor: str, action: str, case_id: str = "", detail: Any = None) -> None:
    """Append one entry. `detail` may be a string or anything JSON-serialisable."""
    detail_s = detail if isinstance(detail, str) else ("" if detail is None else db.dumps(detail))
    with db.tx() as c:
        row = c.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        prev = row["hash"] if row else GENESIS
        ts = db.now()
        h = _hash(prev, ts, actor, action, case_id, detail_s)
        c.execute("INSERT INTO audit_log(ts, actor, action, case_id, detail, prev_hash, hash) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?)", (ts, actor, action, case_id, detail_s, prev, h))


def verify_chain() -> dict[str, Any]:
    """Recompute every hash in order. Any edited, inserted or deleted row breaks the chain."""
    rows = db.q("SELECT * FROM audit_log ORDER BY id")
    prev = GENESIS
    for r in rows:
        expected = _hash(prev, r["ts"], r["actor"], r["action"], r["case_id"], r["detail"])
        if r["prev_hash"] != prev or r["hash"] != expected:
            return {"valid": False, "broken_at_id": r["id"], "entries": len(rows)}
        prev = r["hash"]
    return {"valid": True, "entries": len(rows), "head": prev[:16]}


def entries(case_id: str | None = None, limit: int = 500) -> list[dict[str, Any]]:
    if case_id:
        return db.q("SELECT * FROM audit_log WHERE case_id=? ORDER BY id DESC LIMIT ?", (case_id, limit))
    return db.q("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))


def export_csv() -> str:
    """The whole log, oldest first, as CSV text (hashes included so it can be re-verified offline)."""
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    for r in db.q("SELECT * FROM audit_log ORDER BY id"):
        writer.writerow({k: r[k] for k in CSV_COLUMNS})
    return out.getvalue()
