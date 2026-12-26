"""D56: a possible opt-out HOLDS the employer. While held, ALL outreach to that employer pauses (no
reply, no follow-up, nothing queued or delivered), also after a restart, until the reviewer decides
"opt-out" (stop for good) or "not an opt-out" (resume). Both choices are audited."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app import audit, cases, conversation, db, leads, optouts, outreach, providers, review, signoff, workflow
from app.llm import FakeLLM

LEAD, CASE, EMAIL, REV = "LEAD-LI-001", "CASE-LI-001", "hr@example.com", "MOCK-REV-001"


class OnlineStub(FakeLLM):
    offline = False


def _later(days):
    return datetime.now(timezone.utc) + timedelta(days=days)


def outbound() -> int:
    return db.q1("SELECT COUNT(*) AS n FROM mail_messages WHERE direction='outbound' AND to_addr=?", (EMAIL,))["n"]


def actions() -> list[str]:
    return [e["action"] for e in audit.entries() if e["case_id"] == CASE]


def restart():
    """What a server restart does to the process: every connection and cache is dropped."""
    workflow.reset()
    signoff.reset()
    providers.reset()
    db.reset()


@pytest.fixture
def held(seeded):
    leads.import_leads()
    outreach.start_outreach(LEAD)
    assert outbound() == 1
    out = conversation.handle_inbound(LEAD, "No thanks.")                 # unsure wording: held
    assert out["on_hold"] and outreach.on_hold(EMAIL)
    return out


def test_a_held_employer_gets_zero_emails_even_when_follow_ups_fall_due(held):
    for days in (3, 7, 30):
        outreach.run_follow_ups(now=_later(days))
    out = conversation.handle_inbound(LEAD, "Which documents would you need from us?")    # a question while held
    assert out["on_hold"] and out["reply_sent"] is False and out["answers"] == []
    outreach.deliver_pending()
    assert outbound() == 1                                               # only the first outreach email, ever
    assert db.q1("SELECT COUNT(*) AS n FROM outbox WHERE lead_id=? AND status='pending'", (LEAD,))["n"] == 0


def test_nothing_already_queued_goes_out_once_held(seeded):
    """A follow-up queued before the hold is blocked, and one that falls due on a held case is never queued."""
    leads.import_leads()
    outreach.start_outreach(LEAD)
    outreach.queue_email(leads.get(LEAD), "follow_up", 1)                # queued, not yet delivered
    cases.add_flag(CASE, outreach.HOLD_FLAG, detail={"why": "test"}, actor="test")
    assert outreach.run_follow_ups(now=_later(10))["queued"] == 0
    assert outreach.deliver_pending()["sent"] == 0
    assert outbound() == 1


def test_a_hold_survives_a_restart_and_still_sends_nothing(held):
    restart()
    assert outreach.HOLD_FLAG in cases.get(CASE)["flags"]
    assert [i["kind"] for i in review.pending(CASE)] == ["possible_opt_out"]
    outreach.run_follow_ups(now=_later(10))
    conversation.handle_inbound(LEAD, "How long does processing take?")
    outreach.deliver_pending()
    assert outbound() == 1


def test_a_clear_opt_out_while_held_still_stops_for_good(held):
    out = conversation.handle_inbound(LEAD, "Please take us off your mailing list.")
    assert out["opt_out"] and cases.get(CASE)["state"] == cases.OUTREACH_STOPPED and outbound() == 1


def test_reviewer_not_an_opt_out_resumes_and_is_audited(held):
    item = review.pending(CASE)[0]
    review.decide(item["id"], "resume", REV, note="They only meant no thanks to the call")
    entry = next(e for e in audit.entries() if e["case_id"] == CASE and e["action"] == "review_decided")
    assert entry["actor"] == REV and db.loads(entry["detail"], {})["decision"] == "resume"
    assert "flag_cleared:possible_opt_out" in actions() and not outreach.on_hold(EMAIL)
    out = conversation.handle_inbound(LEAD, "Which documents do you need for each worker?")
    assert out["reply_sent"] is True and outbound() == 2                 # outreach resumed


def test_reviewer_opt_out_stops_for_good_and_is_audited(held):
    item = review.pending(CASE)[0]
    review.decide(item["id"], "confirm_opt_out", REV, note="Confirmed by phone")
    entry = next(e for e in audit.entries() if e["case_id"] == CASE and e["action"] == "review_decided")
    assert entry["actor"] == REV and db.loads(entry["detail"], {})["decision"] == "confirm_opt_out"
    assert "opt_out_recorded" in actions() and optouts.is_opted_out(EMAIL)
    assert cases.get(CASE)["state"] == cases.OUTREACH_STOPPED
    outreach.run_follow_ups(now=_later(10))
    conversation.handle_inbound(LEAD, "Actually, which documents do you need?")
    assert outbound() == 1


def test_a_model_only_opt_out_holds_the_employer_with_zero_emails(seeded):
    """The M7 finding: with Gemini, "Please stop the process for worker 3 only…" was stopped for good.
    Now the model's reading only holds the employer for a person."""
    leads.import_leads()
    outreach.start_outreach(LEAD)
    providers.set_provider("LLM_PROVIDER", OnlineStub(json_replies=[{"opt_out": True, "confidence": 0.95}]))
    out = conversation.handle_inbound(LEAD, "Please stop the process for worker 3 only, the rest can continue.")
    assert out["on_hold"] and not out["opt_out"] and not optouts.is_opted_out(EMAIL)
    outreach.run_follow_ups(now=_later(10))
    outreach.deliver_pending()
    assert outbound() == 1
