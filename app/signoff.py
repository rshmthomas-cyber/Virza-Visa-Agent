"""Whole-form sign-off (M6): the reviewer approves the completed visa form before anything goes to
the officer. A LangGraph run with one human pause, like app/workflow.py (D37):

    open_item ─▶ signoff_gate (INTERRUPT) ─▶ apply ─▶ END

- open_item: puts a "form_approval" item in the reviewer queue (app/review.py).
- signoff_gate: pauses with interrupt() until a reviewer approves or sends the form back. The
  state is saved by the SQLite checkpointer, so the pause survives a restart. No side effects
  here: this node runs again on resume (INERA pattern).
- apply: approve -> audit "form_approved" (reviewer id) and the case moves to form_approved, then
  the officer-call slots are offered (app/scheduling.py); send back -> the case returns to
  documents_checked so fields can be corrected, and the form is completed and signed off again.

One thread per sign-off round: "form_signoff:<case_id>:<round>". Nothing here calls a model.
"""
from __future__ import annotations

import sqlite3
import threading
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import audit, cases, config, db, forms, review

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
_app = None


class State(TypedDict, total=False):
    case_id: str
    round: int
    item_id: str
    decision: dict[str, Any]
    final: str


def node_open_item(s: State) -> dict:
    rows = forms._rows(s["case_id"])
    item = review.open_item(s["case_id"], "form_approval",
                            {"round": s["round"], "fields": len(rows),
                             "workers": len({r["worker_id"] for r in rows}),
                             "reviewed_fields": sum(r["status"] in ("confirmed", "corrected") for r in rows),
                             "auto_verified_fields": sum(r["status"] == "verified" for r in rows)},
                            thread_id=thread_id(s["case_id"], s["round"]))
    return {"item_id": item}


def node_gate(s: State) -> dict:
    # No side effects here: this function runs again when the graph resumes.
    decision = interrupt({"type": "form_approval", "case_id": s["case_id"], "item_id": s["item_id"]})
    return {"decision": decision}


def node_apply(s: State) -> dict:
    from . import scheduling                          # scheduling imports signoff's helpers
    d, case_id = s["decision"], s["case_id"]
    if d["decision"] == "approve":
        with db.tx():
            audit.record(d["by"], "form_approved", case_id=case_id,
                         detail={"reviewer": d["by"], "round": s["round"], "item": s["item_id"], "note": d.get("note", "")[:300]})
            cases.set_state(case_id, "form_approved", actor=d["by"], detail={"item": s["item_id"]})
        scheduling.offer_slots(case_id, actor="agent")
        return {"final": "approved"}
    audit.record(d["by"], "form_sent_back", case_id=case_id, detail={"round": s["round"], "note": d.get("note", "")[:300]})
    cases.set_state(case_id, "documents_checked", actor=d["by"], detail={"by": "reviewer: form sent back"})
    return {"final": "sent_back"}


def build(checkpointer=None):
    g = StateGraph(State)
    g.add_node("open_item", node_open_item)
    g.add_node("signoff_gate", node_gate)
    g.add_node("apply", node_apply)
    g.add_edge(START, "open_item")
    g.add_edge("open_item", "signoff_gate")
    g.add_edge("signoff_gate", "apply")
    g.add_edge("apply", END)
    return g.compile(checkpointer=checkpointer)


def app():
    global _conn, _app
    with _lock:
        if _app is None:
            path = config.checkpoint_db_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(str(path), check_same_thread=False)
            _app = build(SqliteSaver(_conn))
        return _app


def reset() -> None:
    """Forget the compiled graph and close the checkpoint connection (a 'restart' in tests)."""
    global _conn, _app
    with _lock:
        if _conn is not None:
            _conn.close()
        _conn, _app = None, None


def thread_id(case_id: str, round_: int) -> str:
    return f"form_signoff:{case_id}:{round_}"


def _cfg(case_id: str, round_: int) -> dict:
    return {"configurable": {"thread_id": thread_id(case_id, round_)}}


def current_round(case_id: str) -> int:
    return db.q1("SELECT COUNT(*) AS n FROM review_items WHERE case_id=? AND kind='form_approval'", (case_id,))["n"]


def start(case_id: str) -> dict[str, Any]:
    """Open a new sign-off round for a completed form; the run pauses for the reviewer."""
    round_ = current_round(case_id) + 1
    out = app().invoke({"case_id": case_id, "round": round_}, _cfg(case_id, round_))
    return {"round": round_, "item_id": out.get("item_id"), "paused": bool(out.get("__interrupt__"))}


def resume(case_id: str, round_: int, decision: dict[str, Any]) -> dict[str, Any]:
    out = app().invoke(Command(resume=decision), _cfg(case_id, round_))
    return {"final": out.get("final"), "state": cases.get(case_id)["state"]}


def paused(case_id: str, round_: int | None = None) -> bool:
    snap = app().get_state(_cfg(case_id, round_ or current_round(case_id)))
    return bool(snap.next) and "signoff_gate" in snap.next


def signed_off(case_id: str) -> dict[str, Any] | None:
    """The approval of the CURRENT form: the latest sign-off round, decided "approve"."""
    row = db.q1("SELECT * FROM review_items WHERE case_id=? AND kind='form_approval' ORDER BY id DESC LIMIT 1", (case_id,))
    if row and row["status"] == "approved" and row["decision"] == "approve":
        return {"item_id": row["id"], "by": row["decided_by"], "at": row["decided_at"], "note": row["decision_note"]}
    return None
