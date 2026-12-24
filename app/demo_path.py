"""Guided demo for the video (M6): Example Corp from discovery to the officer call, one step at a time.

An admin clicks "Start guided demo" (resets the sandbox, like Reset demo data) and then "Run to the
next human step". The automatic steps (code, templates, the simulated employer) run until a step
that needs a person; there the demo STOPS and says where to click: the reviewer approves the
qualification, the reviewer approves the form, and the officer (SIMULATION) records the call outcome.
Nothing here approves anything: those three steps are only done by a person in the UI.

The progress is read from the case itself each time (no separate state), so the demo also survives
a server restart.

Robustness (fix after the M6 browser test, D50):
- One action at a time: start/advance hold demo_reset.exclusive(). A double click gets "still
  running" (409) instead of a reset wiping the data under a half-finished step (that was the 500).
- The reply step always sends the employer's FIRST scripted turn (the one with the facts). Before,
  it sent "the next turn", so after a half-finished reply the demo sent turn 2 or 3, which has no
  facts (turn 3 even reads like an opt-out), and the case stayed in outreach_sent / follow_up_1.
- A step that fails is audited (demo_step_failed) and reported as a message, never a 500.
- A hold (possible opt-out) is shown as a human step for the reviewer, not a silent stall.
- Each human step says which role must act; approvals are the reviewer's alone (D51).

Optional branch "Show AI extraction" (D54): a second lead, Sample Desert Contracting, replies in vague,
unstructured words. Code reads only some facts (country from "Doha", the registration number,
"electricians"); the model extracts the rest (about forty workers, an approved headcount). Offline,
FakeLLM gives a fixed scripted extraction for exactly this email. The case stops on the Review page
with the AI-extracted facts in amber: the reviewer confirms or corrects them, and only then can approve.
The branch never resets anything, so it can run before, during or after the main path.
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
    simulator.reply(LEAD, actor="simulator", turn=0)       # the turn with the facts, whatever came before


def _documents(actor: str) -> None:
    simulator.send_documents(LEAD, actor="simulator")


def _complete(actor: str) -> None:
    forms.complete(CASE, actor="agent")


def _pick_slot(actor: str) -> None:
    simulator.choose_slot(LEAD, 1, actor="simulator")


ROLE_FOR = {"approve_qualification": "reviewer", "approve_form": "reviewer", "officer": "officer"}
ACTION_FOR = {"approve_qualification": "Sign in as reviewer and click Approve on the Review page",
              "approve_form": "Sign in as reviewer and click Approve form on the Review page",
              "officer": "Sign in as officer and record the call outcome on the Officer call page"}
HOLD_FLAG = "possible_opt_out"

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


def _held() -> bool:
    case = cases.get(CASE)
    return bool(case) and HOLD_FLAG in (case.get("flags") or [])


def status() -> dict[str, Any]:
    state = _state()
    steps, current = [], None
    for sid, by, what, done, run, where in STEPS:
        is_done = bool(done(state))
        if not is_done and current is None:
            current = sid
        steps.append({"id": sid, "by": by, "what": what, "done": is_done, "human": run is None, "where": where,
                      "role": ROLE_FOR.get(sid), "action": ACTION_FOR.get(sid)})
    off_path = state is not None and _rank(state) < 0
    waiting = None
    if current is not None:
        cur = next(s for s in steps if s["id"] == current)
        if _held():
            waiting = {"role": "reviewer", "where": "#review",
                       "action": "The case is on hold (a reply may be an opt-out). Sign in as reviewer and resolve it "
                                 "on the Review page (Resume outreach), then continue."}
        elif cur["human"]:
            waiting = {"role": cur["role"], "where": cur["where"], "action": cur["action"]}
    return {"case_id": CASE, "state": state, "steps": steps, "current": current, "finished": current is None,
            "off_path": off_path, "waiting_for": waiting, "tracker": f"#tracker/{CASE}",
            "tip": "Best run with three browser windows (one private window per role): admin runs this page, "
                   "reviewer approves on Review, officer records the call."}


def _advance(actor: str) -> dict[str, Any]:
    ran: list[str] = []
    for _ in range(len(STEPS)):
        st = status()
        if st["finished"] or st["off_path"] or st["waiting_for"]:
            break
        step = next(s for s in STEPS if s[0] == st["current"])
        try:
            step[4](actor)
        except Exception as e:                           # never a 500: say what failed, keep the audit trail
            audit.record(actor, "demo_step_failed", case_id=CASE, detail={"step": step[0], "error": type(e).__name__,
                                                                         "message": str(e)[:300]})
            return {**status(), "ran": ran,
                    "error": f"Step '{step[0]}' failed ({type(e).__name__}: {str(e)[:200]}). "
                             "Nothing was skipped; click 'Run to the next human step' to try it again."}
        ran.append(step[0])
        audit.record(actor, "demo_step", case_id=CASE, detail={"step": step[0]})
        if status()["current"] == step[0]:              # nothing moved: stop rather than loop
            break
    return {**status(), "ran": ran, "error": None}


def advance(actor: str) -> dict[str, Any]:
    """Run automatic steps until a human step (or the end). Returns the new status and what ran."""
    with demo_reset.exclusive():
        return _advance(actor)


def start(actor: str) -> dict[str, Any]:
    with demo_reset.exclusive():
        demo_reset.reset_unlocked(actor)
        audit.record(actor, "demo_started", case_id="", detail={"case": CASE})
        return _advance(actor)


# ---------------------------------------------------------------- optional branch: Show AI extraction (D54)
AI_LEAD, AI_CASE = "LEAD-LI-022", "CASE-LI-022"


def _ai_state() -> str | None:
    case = cases.get(AI_CASE)
    return case["state"] if case else None


def _ai_case() -> dict[str, Any] | None:
    return cases.get(AI_CASE)


AI_STEPS: list[tuple[str, str, str, Any, Any, str]] = [
    ("ai_import", "code", "Import the mock LinkedIn profiles (only if not done yet; nothing is reset)",
     lambda s: s is not None, _import, ""),
    ("ai_outreach", "AI / template", "Write and send the first email to Sample Desert Contracting, with the AI disclosure",
     lambda s: _rank(s) >= _rank("outreach_sent"), lambda a: outreach.start_outreach(AI_LEAD, actor=a), ""),
    ("ai_reply", "employer + code + AI",
     "A vague reply (\"about forty-odd people, mostly electricians and a few nurses, for our Doha site, starting in "
     "spring\"): code reads the country, registration number and electricians; the AI extracts the worker count "
     "and the hiring evidence; qualification is still decided in code",
     lambda s: _rank(s) >= _rank("human_review") or s == "declined",
     lambda a: simulator.reply(AI_LEAD, actor="simulator", turn=0), ""),
    ("ai_verify", "person", "Reviewer: confirm or correct each amber AI-extracted fact, then approve",
     lambda s: _rank(s) >= _rank("documents_requested") or s == "declined", None, "#review"),
]
AI_ACTION = ("Sign in as reviewer, open Review and check the amber AI-extracted facts against the employer's words: "
             "Confirm each one that is right, Correct the ones that are not (the email also mentions nurses), then Approve")


def ai_status() -> dict[str, Any]:
    state = _ai_state()
    steps, current = [], None
    for sid, by, what, done, run, where in AI_STEPS:
        is_done = bool(done(state))
        if not is_done and current is None:
            current = sid
        steps.append({"id": sid, "by": by, "what": what, "done": is_done, "human": run is None, "where": where,
                      "role": "reviewer" if run is None else None, "action": AI_ACTION if run is None else None})
    case = _ai_case()
    held = bool(case) and HOLD_FLAG in (case.get("flags") or [])
    waiting = None
    if current is not None:
        if held:
            waiting = {"role": "reviewer", "where": "#review",
                       "action": "The case is on hold (a reply may be an opt-out). Sign in as reviewer and resolve it "
                                 "on the Review page, then continue."}
        elif next(s for s in steps if s["id"] == current)["human"]:
            waiting = {"role": "reviewer", "where": "#review", "action": AI_ACTION}
    stuck = state is not None and current == "ai_reply" and _rank(state) >= _rank("conversation") \
        and _rank(state) < _rank("human_review")
    return {"case_id": AI_CASE, "state": state, "steps": steps, "current": current, "finished": current is None,
            "waiting_for": waiting, "off_path": stuck or state == "declined", "tracker": f"#tracker/{AI_CASE}"}


def ai_advance(actor: str) -> dict[str, Any]:
    """Run the branch's automatic steps until the reviewer's step. Never resets the sandbox."""
    with demo_reset.exclusive():
        ran: list[str] = []
        for _ in range(len(AI_STEPS)):
            st = ai_status()
            if st["finished"] or st["off_path"] or st["waiting_for"]:
                break
            step = next(s for s in AI_STEPS if s[0] == st["current"])
            try:
                step[4](actor)
            except Exception as e:                       # never a 500 (as in _advance)
                audit.record(actor, "demo_step_failed", case_id=AI_CASE,
                             detail={"step": step[0], "error": type(e).__name__, "message": str(e)[:300]})
                return {**ai_status(), "ran": ran,
                        "error": f"Step '{step[0]}' failed ({type(e).__name__}: {str(e)[:200]}). Click again to retry."}
            ran.append(step[0])
            audit.record(actor, "demo_step", case_id=AI_CASE, detail={"step": step[0], "branch": "ai_extraction"})
            if ai_status()["current"] == step[0]:
                break
        return {**ai_status(), "ran": ran, "error": None}


__all__ = ["status", "advance", "start", "ai_status", "ai_advance", "documents", "scheduling"]
