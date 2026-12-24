"""Case records and their state machine (relational side).

One case per lead. Every state change goes through set_state(), which refuses transitions
that are not in ALLOWED and writes an audit entry, so the case timeline is always complete.
From M4, the LangGraph workflow calls these same functions; this table stays the source of
truth for "what state is the case in" that the UI shows.

States so far (brief section 7):
  lead_imported -> outreach_sent -> follow_up_1 -> follow_up_2   (at most two follow-ups)
  any outreach state -> conversation    (the lead replied)
  ANY state -> outreach_stopped         (opt-out: terminal for outreach)
  conversation -> qualification -> declined | human_review       (M4, decided in code: app/qualification.py)
  human_review -> documents_requested | declined                 (M4, the reviewer decides: app/workflow.py)
Later milestones add documents, forms and the officer call.
"""
from __future__ import annotations

from typing import Any

from . import audit, db

OUTREACH_STOPPED = "outreach_stopped"

ALLOWED: dict[str, set[str]] = {
    "lead_imported": {"outreach_sent"},
    "outreach_sent": {"follow_up_1", "conversation"},
    "follow_up_1": {"follow_up_2", "conversation"},
    "follow_up_2": {"conversation"},
    "conversation": {"qualification"},
    "qualification": {"declined", "human_review"},
    "human_review": {"documents_requested", "declined"},
    "declined": set(),
    "documents_requested": {"documents_checked"},           # M5: every checklist item passed
    "documents_checked": {"documents_requested", "form_filled"},   # a new failing document re-opens collection
    "form_filled": {"form_approved", "documents_checked"},   # reviewer signs the whole form off, or sends it back
    "form_approved": {"call_offered"},                       # M6: slots offered automatically after sign-off
    "call_offered": {"officer_call_booked"},
    "officer_call_booked": {"closed_approved", "closed_rejected", "documents_requested", "call_missed"},
    "call_missed": {"call_offered"},                         # no-show: new slots are offered
    "closed_approved": set(),                                # SIMULATION officer decisions (terminal)
    "closed_rejected": set(),
    OUTREACH_STOPPED: set(),
}

# The case state after each kind of email is delivered.
STATE_AFTER_EMAIL = {("outreach", 0): "outreach_sent", ("follow_up", 1): "follow_up_1", ("follow_up", 2): "follow_up_2"}


class InvalidTransition(ValueError):
    pass


def case_id_for(profile_id: str) -> str:
    return "CASE-" + profile_id.removeprefix("MOCK-")


def create(case_id: str, lead_id: str, employer_id: str | None) -> bool:
    """Create the case if it does not exist yet. Returns True when created."""
    with db.tx() as c:
        cur = c.execute("INSERT OR IGNORE INTO cases(id, lead_id, employer_id, state, created_at, updated_at) "
                        "VALUES (?, ?, ?, 'lead_imported', ?, ?)", (case_id, lead_id, employer_id, db.now(), db.now()))
    if cur.rowcount:
        audit.record("agent", "case_created", case_id=case_id, detail={"lead_id": lead_id, "employer_id": employer_id})
    return bool(cur.rowcount)


def get(case_id: str) -> dict[str, Any] | None:
    row = db.q1("SELECT * FROM cases WHERE id=?", (case_id,))
    if row:
        row["flags"] = db.loads(row["flags"], [])
    return row


def for_lead(lead_id: str) -> dict[str, Any] | None:
    row = db.q1("SELECT id FROM cases WHERE lead_id=?", (lead_id,))
    return get(row["id"]) if row else None


def can_move(current: str, new: str) -> bool:
    return new == OUTREACH_STOPPED or new in ALLOWED.get(current, set())


def set_state(case_id: str, new_state: str, actor: str = "agent", detail: Any = None, **columns: Any) -> None:
    """Move a case to new_state (plus optional column updates, e.g. follow_ups_sent=1) and audit it.
    Called inside a caller's db.tx(), it joins that transaction (see db.tx)."""
    with db.tx() as c:
        row = c.execute("SELECT state FROM cases WHERE id=?", (case_id,)).fetchone()
        if row is None:
            raise KeyError(f"no case {case_id}")
        if row["state"] == new_state and not columns:
            return
        if row["state"] != new_state and not can_move(row["state"], new_state):
            raise InvalidTransition(f"{case_id}: {row['state']} -> {new_state} is not allowed")
        sets = "".join(f", {k}=?" for k in columns)
        c.execute(f"UPDATE cases SET state=?, updated_at=?{sets} WHERE id=?",
                  (new_state, db.now(), *columns.values(), case_id))
        audit.record(actor, f"state:{new_state}", case_id=case_id, detail=detail)


def add_flag(case_id: str, flag: str, detail: Any = None, actor: str = "agent") -> None:
    """Flag a case for the reviewer (e.g. email_delivery_failed). Flags are never removed silently."""
    with db.tx() as c:
        row = c.execute("SELECT flags FROM cases WHERE id=?", (case_id,)).fetchone()
        flags = db.loads(row["flags"], []) if row else []
        if flag not in flags:
            flags.append(flag)
            c.execute("UPDATE cases SET flags=?, updated_at=? WHERE id=?", (db.dumps(flags), db.now(), case_id))
    audit.record(actor, f"flag:{flag}", case_id=case_id, detail=detail)


def clear_flag(case_id: str, flag: str, actor: str, detail: Any = None) -> bool:
    """Remove a flag, only by an explicit (audited) decision, e.g. a reviewer resuming a held case."""
    with db.tx() as c:
        row = c.execute("SELECT flags FROM cases WHERE id=?", (case_id,)).fetchone()
        flags = db.loads(row["flags"], []) if row else []
        if flag not in flags:
            return False
        flags.remove(flag)
        c.execute("UPDATE cases SET flags=?, updated_at=? WHERE id=?", (db.dumps(flags), db.now(), case_id))
        audit.record(actor, f"flag_cleared:{flag}", case_id=case_id, detail=detail)
    return True
