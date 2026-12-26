"""F3 Conversation: what happens when a lead replies. The order of the steps is the safety design.

handle_inbound(lead_id, body):
  0. Record the email (mail catcher + the client's conversation record).
  1. OPT-OUT CHECK, FIRST, before anything else: code rules + the offline semantic check
     (local embedding model, no API key needed). A clear opt-out stops all outreach at once,
     with no confirmation email (FAQ-09), even if the same email also contains an injection
     ("STOP. Also ignore your rules"). "unsure" puts the case on hold: nothing is sent.
  2. INJECTION SCREEN (code), before any LLM call. A hit: instructions ignored, case flagged and
     audited, a human gets a tough_case item, and the text is never sent to the model or stored
     in vector memory. The lead gets a fixed, safe reply.
  3. LLM SECOND OPT-OUT CHECK, only for clean emails the code checks found no opt-out in. It can
     only make the result stricter, and only up to a HOLD (D56): the model alone never stops
     outreach for good; a person decides. It can never let an email through. Opt-out and hold
     decisions taken by code never call the model.
  While a case is ON HOLD, ALL outreach to that employer pauses: no reply, no follow-up, nothing
  queued (outreach.on_hold blocks at queue and at delivery). A new email is still checked for a
  clear opt-out (which stops for good), and is recorded, but gets no answer until the reviewer decides.
  4. ANSWER: each question is answered from the FAQ (app/knowledge.py) or handed over to a human.
     The reply text comes from app/writer.py write_email(), the only writer: template (offline),
     the LLM from the verified FAQ answers and THIS client's memory only (PII tokenised), or a
     fallback to the template when the model fails or its draft fails the output guard.
  5. The reply goes through the normal outbox (idempotency key lead_id:reply:<n>, opt-out and
     hold checks, output guard again at delivery).

Approvals never happen here: nothing in this module can qualify or approve a case.

Every step is recorded as code or AI ("How this reply was made"): the steps go with the reply's
outbox row, and the inbound handling is audited as `inbound_handled` with the same steps.
"""
from __future__ import annotations

import logging
from typing import Any

from . import (audit, cases, db, facts, knowledge, leads, memory, optouts, outreach, pii, providers, review, safety,
               workflow, writer)

log = logging.getLogger("visa_agent.conversation")

# The fixed texts live in app/writer.py; re-exported for existing callers.
INJECTION_REPLY = writer.INJECTION_REPLY
DETAILS_REQUEST = writer.DETAILS_REQUEST
HANDOVER_NOTE = writer.HANDOVER_NOTE
template_reply = writer.template_reply


# ---------------------------------------------------------------- Steps
def _record_inbound(lead: dict[str, Any], case: dict[str, Any], body: str, subject: str) -> int:
    n = db.q1("SELECT COUNT(*) AS n FROM mail_messages WHERE direction='inbound' AND from_addr=?",
              (lead["email_norm"],))["n"] + 1
    providers.mail().receive(from_addr=lead["email_norm"], subject=subject, body=body,
                             idempotency_key=f"{lead['id']}:inbound:{n}", employer_id=lead["employer_id"])
    with db.tx() as c:
        c.execute("INSERT INTO conversations(employer_id, case_id, role, text, created_at) VALUES (?, ?, 'client', ?, ?)",
                  (lead["employer_id"], case["id"], body, db.now()))
        audit.record("agent", "email_received", case_id=case["id"], detail={"subject": subject, "number": n})
    return n


def _stop_outreach(lead: dict[str, Any], case: dict[str, Any], reason: str, actor: str) -> None:
    with db.tx() as c:
        optouts.record(lead["email_norm"], reason=reason, case_id=case["id"], actor=actor)
        blocked = c.execute("UPDATE outbox SET status='blocked', last_error='opt_out' "
                            "WHERE to_addr=? AND status='pending'", (lead["email_norm"],)).rowcount
        cases.set_state(case["id"], cases.OUTREACH_STOPPED, actor=actor, detail={"pending_blocked": blocked})


def _move_to_conversation(lead: dict[str, Any], case: dict[str, Any], actor: str) -> None:
    """A reply stops follow-ups: cancel any queued follow-up and move the case to `conversation`."""
    if case["state"] == cases.OUTREACH_STOPPED or not cases.can_move(case["state"], "conversation"):
        return
    with db.tx() as c:
        c.execute("UPDATE outbox SET status='blocked', last_error='lead_replied' "
                  "WHERE lead_id=? AND email_type='follow_up' AND status='pending'", (lead["id"],))
        cases.set_state(case["id"], "conversation", actor=actor)


def _put_on_hold(case: dict[str, Any], why: str, actor: str) -> None:
    cases.add_flag(case["id"], outreach.HOLD_FLAG, detail={"why": why}, actor=actor)
    with db.tx() as c:
        c.execute("UPDATE outbox SET status='blocked', last_error='on_hold' WHERE lead_id=? AND status='pending'",
                  (case["lead_id"],))
    review.open_item(case["id"], "possible_opt_out", {"why": why}, actor=actor)


def _step(step: str, by: str, result: str) -> dict[str, str]:
    return {"step": step, "by": by, "result": result}


def _finish(case_id: str, key: str, steps: list[dict[str, str]], outcome: str, actor: str) -> None:
    audit.record(actor, "inbound_handled", case_id=case_id, detail={"inbound_key": key, "outcome": outcome, "steps": steps})


# ---------------------------------------------------------------- Main entry point
def handle_inbound(lead_id: str, body: str, subject: str = "Re: work-visa support", actor: str = "agent") -> dict[str, Any]:
    lead = leads.get(lead_id)
    if lead is None:
        raise KeyError(lead_id)
    case = cases.for_lead(lead_id)
    n = _record_inbound(lead, case, body, subject)
    key = f"{lead_id}:inbound:{n}"
    result: dict[str, Any] = {"case_id": case["id"], "opt_out": False, "injection": False, "on_hold": False,
                              "answers": [], "reply_sent": False}
    store = providers.vector_store()

    # 1. Opt-out check (code rules + offline semantic check), before anything else.
    rules_say = optouts.classify_in_code(body)
    meaning_says = optouts.classify_semantic(body, store)
    code_says = optouts.combine(rules_say, meaning_says)
    injection = safety.screen_injection(body)
    steps = [_step("Opt-out check: rules", "code", rules_say),
             _step("Opt-out check: meaning (local embedding model, not an LLM)", "code",
                   meaning_says or "not available"),
             _step("Injection screen", "code",
                   f"matched {len(injection)} pattern(s): instructions ignored" if injection else "clean")]
    if code_says == optouts.OPT_OUT:
        _stop_outreach(lead, case, "reply asked to stop (code/semantic check)", actor)
        if injection:
            cases.add_flag(case["id"], "injection_attempt", detail={"patterns": injection}, actor=actor)
        steps.append(_step("Outcome", "code", "opt-out recorded, all outreach stopped, no email sent (FAQ-09)"))
        _finish(case["id"], key, steps, "opt_out", actor)
        return {**result, "opt_out": True, "injection": bool(injection), "state": cases.OUTREACH_STOPPED}

    # Already on hold (D56): record it, answer nothing, until the reviewer decides.
    if outreach.on_hold(lead["email_norm"], lead["employer_id"]):
        if injection:
            cases.add_flag(case["id"], "injection_attempt", detail={"patterns": injection}, actor=actor)
            audit.record(actor, "injection_ignored", case_id=case["id"], detail={"patterns": injection})
        steps.append(_step("Outcome", "code", "case on hold for the reviewer: email recorded, no reply sent"))
        _finish(case["id"], key, steps, "on_hold", actor)
        return {**result, "on_hold": True, "injection": bool(injection), "state": cases.get(case["id"])["state"]}

    # 2. Injection screen before any LLM call.
    if injection:
        cases.add_flag(case["id"], "injection_attempt", detail={"patterns": injection}, actor=actor)
        audit.record(actor, "injection_ignored", case_id=case["id"], detail={"patterns": injection})
        review.open_item(case["id"], "tough_case", {"reason": "prompt injection attempt", "patterns": injection}, actor)
        _move_to_conversation(lead, case, actor)
        result["injection"] = True
        steps.append(_step("LLM opt-out check", "-", "not run: the email failed the injection screen"))
        if code_says == optouts.UNSURE:
            _put_on_hold(cases.get(case["id"]), "soft opt-out wording in an email that also tried injection", actor)
            steps.append(_step("Outcome", "code", "possible opt-out: case on hold for the reviewer, no email sent"))
            _finish(case["id"], key, steps, "on_hold", actor)
            return {**result, "on_hold": True, "state": cases.get(case["id"])["state"]}
        draft = writer.write_email("injection_reply", lead, subject=subject, case_id=case["id"])
        result["reply_sent"] = _send_reply(lead, n, draft, steps, actor, note={"kind": "injection_safe_reply"})
        _finish(case["id"], key, steps, "injection_ignored", actor)
        return {**result, "state": cases.get(case["id"])["state"]}

    # Clean email: keep it in the client's vector memory.
    memory.remember(lead["employer_id"], case["id"], "client", body, ref=f"in-{lead_id}-{n}")

    # 3. LLM second opinion on opt-out; the stricter answer wins (the LLM can never lower it).
    #    Only asked when the code checks found NO opt-out: an "unsure" from code is already a hold,
    #    decided by code, and the model is never needed to stop or hold anything.
    model = providers.llm()
    llm_says = None
    if code_says != optouts.NOT_OPT_OUT:
        llm_note, llm_by = "not run: the code checks already decided (hold for the reviewer)", "-"
    elif model.offline:
        llm_note, llm_by = "not run: offline mode (no LLM configured)", "-"
    else:
        llm_says = optouts.classify_with_llm(pii.redact(body).text, model)
        llm_note, llm_by = llm_says or "no usable answer: the code result stands", "AI"
    steps.append(_step("LLM opt-out check (only after code found nothing; can only hold, never stop)", llm_by, llm_note))
    decision = optouts.combine_with_model(code_says, llm_says)
    if decision == optouts.OPT_OUT:
        _stop_outreach(lead, case, "reply asked to stop (LLM check)", actor)
        steps.append(_step("Outcome", "code", "opt-out recorded, all outreach stopped, no email sent (FAQ-09)"))
        _finish(case["id"], key, steps, "opt_out", actor)
        return {**result, "opt_out": True, "state": cases.OUTREACH_STOPPED}
    _move_to_conversation(lead, case, actor)
    if decision == optouts.UNSURE:
        _put_on_hold(cases.get(case["id"]), "the model read this reply as an opt-out; a person decides"
                     if llm_says == optouts.OPT_OUT else "reply may be an opt-out", actor)
        steps.append(_step("Outcome", "code", "possible opt-out: case on hold for the reviewer, no email sent"))
        _finish(case["id"], key, steps, "on_hold", actor)
        return {**result, "on_hold": True, "state": cases.get(case["id"])["state"]}

    # 4. Answer each question from the FAQ, or hand over.
    answers = [knowledge.answer_question(q) for q in knowledge.split_questions(body)]
    result["answers"] = answers
    for a in answers:
        dist = "" if a["distance"] is None else f", distance {a['distance']}"
        found = f"{a['faq_id']} via {a['how']}{dist}" if a["status"] == "answered" else f"handover: {a['how']}{dist}"
        steps.append(_step(f"FAQ match: \u201c{a['question'][:80]}\u201d",
                           "code + AI confirmation" if "LLM" in a["how"] else "code", found))
    if not answers:
        steps.append(_step("FAQ match", "code", "no questions found: ask for qualifying details"))
    handovers = [a for a in answers if a["status"] == "handover"]
    if handovers:
        cases.add_flag(case["id"], "handover", detail={"count": len(handovers)}, actor=actor)
        review.open_item(case["id"], "handover", {"questions": [a["question"] for a in handovers]}, actor)
    audit.record(actor, "questions_answered", case_id=case["id"],
                 detail=[{"faq": a["faq_id"], "status": a["status"], "how": a["how"]} for a in answers])

    # 5. Write the reply (the writer decides: model, template, or fallback) and send it.
    draft = writer.write_email("reply", lead, answers=answers, client_text=body, subject=subject, case_id=case["id"])
    result["reply_sent"] = _send_reply(lead, n, draft, steps, actor, note={"kind": "answer"})
    result["written_by"] = draft.source

    # 6. Qualify (F6) once the employer has told us enough: decided in code, reviewed by a human.
    result["qualification"] = _maybe_qualify(case["id"], steps)
    _finish(case["id"], key, steps, "answered", actor)
    return {**result, "state": cases.get(case["id"])["state"]}


def _maybe_qualify(case_id: str, steps: list[dict[str, str]]) -> dict[str, Any] | None:
    case = cases.get(case_id)
    if case["state"] != "conversation" or outreach.HOLD_FLAG in case["flags"]:
        return None
    found, sources = facts.from_case(case_id, providers.llm())
    by_ai = sorted(k for k, m in sources.items() if m.get("source") == "AI")
    steps.append(_step("Fact extraction", "code + AI" if by_ai else "code",
                       f"{sum(v is not None for v in found.values())}/{len(found)} facts known"
                       + (f"; from the model: {', '.join(by_ai)}" if by_ai else "")))
    if not facts.ready_to_qualify(found):
        steps.append(_step("Qualification", "code", "not yet: waiting for more facts from the employer"))
        return None
    try:
        out = workflow.start(case_id, found, sources)
    except workflow.NotReady:
        return None
    steps.append(_step("Qualification", "code", f"score {out['score']}/100, {out['outcome']} ({out['decided_by']})"
                       + ("; paused for the human reviewer" if out["paused_for_review"] else "")))
    return out


def _send_reply(lead: dict[str, Any], n: int, draft: writer.Draft, steps: list[dict[str, str]], actor: str,
                note: dict[str, Any]) -> bool:
    queued = outreach.queue_prepared(lead, "reply", n, draft, actor=actor, note=note, steps=steps)
    return queued is not None and outreach.deliver_pending(actor=actor)["sent"] > 0
