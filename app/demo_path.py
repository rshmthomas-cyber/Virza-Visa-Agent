"""Guided demo for the video (M6): Example Corp from discovery to the officer call, one step at a time.

An admin clicks "Start guided demo" (resets the sandbox, like Reset demo data) and then "Run to the
next human step". The automatic steps (code, templates, the simulated employer) run until a step
that needs a person; there the demo STOPS and says where to click: the reviewer approves the
qualification, the reviewer approves the form, and the officer (SIMULATION) records the call outcome.
Nothing here approves anything: those three steps are only done by a person in the UI.

The progress is read from the case itself each time (no separate state), so the demo also survives
a server restart.
"""
from __future__ import annotations

from typing import Any

from . import audit, cases, demo_reset, documents, forms, leads, outreach, scheduling, simulator

LEAD, CASE = "LEAD-LI-001", "CASE-LI-001"
ORDER = ["lead_imported", "outreach_sent", "follow_up_1", "follow_up_2", "conversation", "qualification",
         "human_review", "documents_requested", "documents_checked", "form_filled", "form_approved", "call_offered",
         "officer_call_booked", "call_missed", "closed_approved", "closed_rejected"]


def _rank(state: str | None) -> int:
    return ORDER.index(state) if state in ORDER else -1


def _state() -> str | None:
    case = cases.get(CASE)
    return case["state"] if case else None


def _import(actor: str) -> None:
    leads.import_leads()


def _outreach(actor: str) -> None:
    outreach.start_outreach(LEAD, actor=actor)


def _reply(actor: str) -> None:
    simulator.reply(LEAD, actor="simulator")


def _documents(actor: str) -> None:
    simulator.send_documents(LEAD, actor="simulator")


def _complete(actor: str) -> None:
    forms.complete(CASE, actor="agent")


def _pick_slot(actor: str) -> None:
    simulator.choose_slot(LEAD, 1, actor="simulator")


# (id, who, what, done when, run or None for a human step, where to click)
STEPS: list[tuple[str, str, str, Any, Any, str]] = [
    ("import", "code", "Import the mock LinkedIn profiles; remove the duplicate; score and rank the leads",
     lambda s: s is not None, _import, ""),
    ("outreach", "AI / template", "Write and send the first email to Example Corp, with the AI disclosure",
     lambda s: _rank(s) >= _rank("outreach_sent"), _outreach, ""),
    ("reply", "employer + code", "Example Corp replies with its details; the agent answers and qualifies it in code",
     lambda s: _rank(s) >= _rank("human_review"), _reply, ""),
    ("approve_qualification", "person", "Reviewer: approve the qualification",
     lambda s: _rank(s) >= _rank("documents_requested"), None, "#review"),
    ("documents", "employer + code", "Example Corp sends its workers' SAMPLE documents; code checks every one",
     lambda s: _rank(s) >= _rank("documents_checked"), _documents, ""),
    ("form", "code", "The visa form is filled from the checked documents and marked complete",
     lambda s: _rank(s) >= _rank("form_filled"), _complete, ""),
    ("approve_form", "person", "Reviewer: approve the whole form (Approve form); 3 call slots are then offered",
     lambda s: _rank(s) >= _rank("call_offered"), None, "#review"),
    ("book", "employer + code", "Example Corp picks the first slot; the call is booked and confirmed by email",
     lambda s: _rank(s) >= _rank("officer_call_booked"), _pick_slot, ""),
    ("officer", "person", "Officer (log in as 'officer', SIMULATION): record the call outcome",
     lambda s: s in ("closed_approved", "closed_rejected"), None, "#officer"),
]


def status() -> dict[str, Any]:
    state = _state()
    steps, current = [], None
    for sid, by, what, done, run, where in STEPS:
        is_done = bool(done(state))
        if not is_done and current is None:
            current = sid
        steps.append({"id": sid, "by": by, "what": what, "done": is_done, "human": run is None, "where": where})
    off_path = state is not None and _rank(state) < 0
    return {"case_id": CASE, "state": state, "steps": steps, "current": current, "finished": current is None,
            "off_path": off_path, "tracker": f"#tracker/{CASE}"}


def advance(actor: str) -> dict[str, Any]:
    """Run automatic steps until a human step (or the end). Returns the new status and what ran."""
    ran = []
    for _ in range(len(STEPS)):
        st = status()
        if st["finished"] or st["off_path"]:
            break
        step = next(s for s in STEPS if s[0] == st["current"])
        if step[4] is None:                              # a person must do this one: stop here
            break
        step[4](actor)
        ran.append(step[0])
        audit.record(actor, "demo_step", case_id=CASE, detail={"step": step[0]})
        if status()["current"] == step[0]:              # nothing moved (e.g. a hold): stop rather than loop
            break
    return {**status(), "ran": ran}


def start(actor: str) -> dict[str, Any]:
    demo_reset.reset_demo(actor)
    audit.record(actor, "demo_started", case_id="", detail={"case": CASE})
    return advance(actor)


__all__ = ["status", "advance", "start", "documents", "scheduling"]
