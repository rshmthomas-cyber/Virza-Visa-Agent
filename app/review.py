"""The human reviewer's queue (F7). M3 adds items; the reviewer dashboard to decide them comes in M4.

Kinds used so far (M3; decided on the reviewer dashboard in M4):
  handover          - the agent could not answer a question confidently; a human should reply
  tough_case        - e.g. an injection attempt: instructions ignored, a human should look
  possible_opt_out  - the reply might be an opt-out; all automatic email is on hold until decided
"""
from __future__ import annotations

from typing import Any

from . import audit, db


def open_item(case_id: str, kind: str, payload: dict[str, Any], actor: str = "agent") -> str:
    with db.tx() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM review_items").fetchone()["n"] + 1
        item_id = f"REV-{n:04d}"
        c.execute("INSERT INTO review_items(id, case_id, kind, payload, created_at) VALUES (?, ?, ?, ?, ?)",
                  (item_id, case_id, kind, db.dumps(payload), db.now()))
        audit.record(actor, f"review_queued:{kind}", case_id=case_id, detail={"item": item_id})
    return item_id


def pending(case_id: str | None = None) -> list[dict[str, Any]]:
    sql, params = "SELECT * FROM review_items WHERE status='pending'", ()
    if case_id:
        sql, params = sql + " AND case_id=?", (case_id,)
    rows = db.q(sql + " ORDER BY created_at, id", params)
    for r in rows:
        r["payload"] = db.loads(r["payload"], {})
    return rows
