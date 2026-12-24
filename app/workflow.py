"""Qualification + human review as a LangGraph workflow (F6 + F7), one thread per qualification run.

    qualify ──declined──────────────────────────────▶ decline ──▶ END
       │                                                   ▲
       └─human_review / qualified─▶ open_review ─▶ review_gate (INTERRUPT) ─▶ apply_decision ─▶ END
                                        ▲                                   (approve / reject)
                                        └──────── edit: re-scored, not declined ───┘

- qualify: runs app/qualification.py (code), stores the result, moves the case.
- open_review: puts a "qualification" item in the reviewer queue (app/review.py).
- review_gate: pauses with interrupt() until a reviewer approves, rejects or edits. The paused
  state is saved by the SQLite checkpointer (var/checkpoints.db), so it survives a restart: after
  a restart the reviewer's decision resumes the same thread.
- apply_decision: approve -> documents_requested + "next steps" email; reject -> declined + polite
  decline email; edit -> the reviewer's corrected facts are re-scored by the SAME code and take the
  normal route again: declined (hard rule or score under 40) -> decline email; otherwise a NEW
  review item with the new score, and the run pauses again. An edit never approves: a "qualified"
  score (70+) always waits for an explicit approve click (BUILD_BRIEF section 6).
Side effects never happen inside review_gate (a node that calls interrupt() runs again on resume);
the pattern is adapted from INERA app/graph.py (approval_gate / reply_gate).
Nothing here calls a language model: decisions are code or a human.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import date
from typing import Any, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from . import audit, cases, config, db, leads, outreach, qualification, review, writer

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None
_app = None


class State(TypedDict, total=False):
    case_id: str
    facts: dict[str, Any]
    meta: dict[str, Any]
    result: dict[str, Any]
    item_id: str
    decision: dict[str, Any]
    final: str | None


# ---------------------------------------------------------------- Nodes
def _store(case_id: str, result: dict[str, Any], facts: dict[str, Any], meta: dict[str, Any], actor: str) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO qualifications(case_id, score, outcome, checks, reasons, created_at, facts, decided_by, actor) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  (case_id, result["score"], result["outcome"], db.dumps(result["checks"]), db.dumps(result["reasons"]),
                   db.now(), db.dumps({"values": facts, "sources": meta}), result["decided_by"], actor))
        audit.record(actor, "qualification_scored", case_id=case_id,
                     detail={"score": result["score"], "outcome": result["outcome"], "decided_by": result["decided_by"],
                             "hard_decline": result["hard_decline"], "escalations": result["escalations"]})


def node_qualify(s: State) -> dict:
    result = qualification.qualify(s["facts"], sources=s.get("meta", {}))
    _store(s["case_id"], result, s["facts"], s.get("meta", {}), "agent")
    with db.tx():
        cases.set_state(s["case_id"], "qualification", detail={"score": result["score"]})
        cases.set_state(s["case_id"], "declined" if result["outcome"] == qualification.DECLINED else "human_review",
                        detail={"outcome": result["outcome"], "decided_by": result["decided_by"]})
    return {"result": result}


def _send(case_id: str, kind: str, reasons: list[str] | None = None) -> bool:
    case = cases.get(case_id)
    lead = leads.get(case["lead_id"])
    draft = writer.write_email(kind, lead, reasons=reasons, case_id=case_id)
    steps = [{"step": "Qualification", "by": "code", "result": "decided by app/qualification.py"}]
    if kind == "next_steps":
        steps.append({"step": "Human review", "by": "human", "result": "approved by the reviewer"})
    queued = outreach.queue_prepared(lead, kind, 0, draft, steps=steps)
    return queued is not None and outreach.deliver_pending()["sent"] > 0


def _decline_reasons(result: dict[str, Any]) -> list[str]:
    """The decisive reasons first; for a low score, the checks that did not pass."""
    if result["decided_by"] == "hard_decline":
        return result["reasons"][:len(result["hard_decline"])]
    return [c["reason"] for c in result["checks"] if c["result"] != "pass"] or result["reasons"][:1]


def node_decline(s: State) -> dict:
    _send(s["case_id"], "decline", _decline_reasons(s["result"]))
    return {"final": "declined"}


def node_open_review(s: State) -> dict:
    r = s["result"]
    item = review.open_item(s["case_id"], "qualification",
                            {"score": r["score"], "outcome": r["outcome"], "decided_by": r["decided_by"],
                             "verify_facts": r["verify_facts"], "escalations": r["escalations"], "unapproved_roles": r["unapproved_roles"],
                             "reasons": r["reasons"], "checks": r["checks"], "facts": s["facts"], "sources": s.get("meta", {})},
                            thread_id=thread_id(s["case_id"]))
    return {"item_id": item}


def node_review_gate(s: State) -> dict:
    # No side effects here: this function runs again when the graph resumes.
    decision = interrupt({"type": "qualification", "case_id": s["case_id"], "item_id": s["item_id"]})
    return {"decision": decision}


def node_apply_decision(s: State) -> dict:
    d, case_id = s["decision"], s["case_id"]
    choice, actor, note = d["decision"], d["by"], d.get("note", "")
    if choice in ("edit", "confirm_facts"):
        # Neither is an approval. "edit" corrects facts (source "reviewer"); "confirm_facts" confirms
        # AI-extracted facts as they are (source "reviewer_confirmed"). The SAME code then re-runs and
        # takes the normal route: declined -> decline email; otherwise a NEW review item showing the new
        # result, and the run pauses again until a person explicitly approves or rejects it (D37, D39).
        facts, meta = dict(s["facts"]), dict(s.get("meta", {}))
        if choice == "edit":
            facts.update(d.get("facts") or {})
            meta.update({k: {"source": "reviewer", "by": actor} for k in (d.get("facts") or {})})
        else:
            meta.update({k: {"source": "reviewer_confirmed", "by": actor,
                             "was": (meta.get(k) or {}).get("source")} for k in (d.get("confirm") or [])})
        result = qualification.qualify(facts, sources=meta)
        _store(case_id, result, facts, meta, actor)
        if result["outcome"] == qualification.DECLINED:
            action = "review_edit_forces_decline" if result["decided_by"] == "hard_decline" else "review_edit_scores_decline"
            audit.record(actor, action, case_id=case_id,
                         detail={"score": result["score"], "hard_decline": result["hard_decline"], "after": choice})
            cases.set_state(case_id, "declined", actor=actor, detail={"by": f"reviewer {choice}", "note": note})
        else:
            audit.record(actor, "review_edit_rescored", case_id=case_id,
                         detail={"score": result["score"], "outcome": result["outcome"], "after": choice,
                                 "escalations": result["escalations"], "verify_facts": result["verify_facts"]})
        return {"result": result, "facts": facts, "meta": meta, "final": None}
    if choice == "approve":
        cases.set_state(case_id, "documents_requested", actor=actor, detail={"note": note})
        _send(case_id, "next_steps")
        return {"final": "approved"}
    cases.set_state(case_id, "declined", actor=actor, detail={"by": "reviewer", "note": note})
    reasons = ["After review by a member of our team, we are not able to take this request forward."]
    _send(case_id, "decline", reasons)
    return {"final": "rejected"}


def _route(s: State) -> str:
    return "decline" if s["result"]["outcome"] == qualification.DECLINED else "open_review"


def _after_decision(s: State) -> str:
    """Approve/reject end the run; an edit goes round again (decline, or a fresh review item)."""
    return END if s.get("final") else _route(s)


def build(checkpointer=None):
    g = StateGraph(State)
    g.add_node("qualify", node_qualify)
    g.add_node("decline", node_decline)
    g.add_node("open_review", node_open_review)
    g.add_node("review_gate", node_review_gate)
    g.add_node("apply_decision", node_apply_decision)
    g.add_edge(START, "qualify")
    g.add_conditional_edges("qualify", _route, ["decline", "open_review"])
    g.add_edge("decline", END)
    g.add_edge("open_review", "review_gate")
    g.add_edge("review_gate", "apply_decision")
    g.add_conditional_edges("apply_decision", _after_decision, ["decline", "open_review", END])
    return g.compile(checkpointer=checkpointer)


# ---------------------------------------------------------------- Runtime (one compiled graph per process)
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


def clear_checkpoints() -> None:
    """Demo reset only: delete every saved workflow thread."""
    app()                                    # make sure the connection is open
    with _lock:
        for (table,) in _conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            _conn.execute(f"DELETE FROM {table}")
        _conn.commit()


def thread_id(case_id: str) -> str:
    return f"qualification:{case_id}"


def _cfg(case_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id(case_id)}}


class NotReady(Exception):
    """The case cannot be qualified now (wrong state, on hold, or opted out)."""


def start(case_id: str, facts: dict[str, Any], meta: dict[str, Any] | None = None, actor: str = "agent") -> dict[str, Any]:
    """Qualify a case in conversation. Returns {outcome, score, paused, item_id}."""
    case = cases.get(case_id)
    if case is None:
        raise KeyError(case_id)
    if case["state"] != "conversation" or outreach.HOLD_FLAG in case["flags"]:
        raise NotReady(f"{case_id} is '{case['state']}'{' and on hold' if outreach.HOLD_FLAG in case['flags'] else ''}")
    audit.record(actor, "qualification_started", case_id=case_id, detail={"thread": thread_id(case_id)})
    out = app().invoke({"case_id": case_id, "facts": facts, "meta": meta or {}}, _cfg(case_id))
    return _summary(case_id, out)


def resume(case_id: str, decision: dict[str, Any]) -> dict[str, Any]:
    out = app().invoke(Command(resume=decision), _cfg(case_id))
    return _summary(case_id, out)


def paused(case_id: str) -> bool:
    snap = app().get_state(_cfg(case_id))
    return bool(snap.next) and "review_gate" in snap.next


def _summary(case_id: str, out: dict[str, Any]) -> dict[str, Any]:
    r = out.get("result") or {}
    return {"case_id": case_id, "outcome": r.get("outcome"), "score": r.get("score"),
            "decided_by": r.get("decided_by"), "paused_for_review": bool(out.get("__interrupt__")),
            "item_id": out.get("item_id"), "final": out.get("final"), "state": cases.get(case_id)["state"]}


