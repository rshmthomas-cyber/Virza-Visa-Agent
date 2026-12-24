"""F2 outreach: AI disclosure, personalisation, max two follow-ups, opt-outs, outbox idempotency."""
from datetime import datetime, timedelta, timezone

import pytest

from app import audit, cases, conversation, db, leads, optouts, outreach, providers
from app.llm import LLMError


@pytest.fixture
def imported(seeded):
    leads.import_leads()


def _later(days):
    return datetime.now(timezone.utc) + timedelta(days=days)


def _mails_to(email):
    return db.q("SELECT * FROM mail_messages WHERE direction='outbound' AND to_addr=? ORDER BY id", (email,))


# ---------------------------------------------------------------- First email
def test_run_outreach_contacts_leads_above_the_threshold(imported):
    result = outreach.run_outreach()
    below = db.q1("SELECT COUNT(*) AS n FROM leads WHERE score < ?", (outreach.OUTREACH_MIN_SCORE,))["n"]
    assert result["sent"] == 21 - below and result["skipped_low_score"] == below > 0
    assert cases.get("CASE-LI-001")["state"] == "outreach_sent"
    assert cases.get("CASE-LI-019")["state"] == "lead_imported"         # score 0: not contacted


def test_every_outbound_email_discloses_ai_and_offers_opt_out(imported):
    outreach.run_outreach()
    outreach.run_follow_ups(now=_later(3))
    outreach.run_follow_ups(now=_later(6))
    mails = db.q("SELECT * FROM mail_messages WHERE direction='outbound'")
    assert len(mails) > 30
    for m in mails:
        assert outreach.AI_DISCLOSURE in m["body"]
        assert "Reply STOP" in m["body"]
        assert m["from_addr"] == "agent@example.test" and m["subject"].startswith("[SANDBOX]")


def test_first_email_is_personalised_and_safe(imported):
    outreach.start_outreach("LEAD-LI-004")
    body = _mails_to("hr@gulfstar-eng.example")[0]["body"]
    assert "Hello Test HR Contact 04" in body
    assert "Gulf Star Engineering LLC (fictional) is hiring Civil Engineers" in body
    assert "support the United Arab Emirates, Saudi Arabia, Qatar and Oman" in body   # from rules.json
    assert "guarantee" not in body.lower() and "price" not in body.lower()
    assert "Gulf Star Engineering Co" not in body                               # nothing about the similar client


def test_low_score_lead_needs_an_audited_override(imported):
    with pytest.raises(outreach.LowPriorityLead):
        outreach.start_outreach("LEAD-LI-019")
    assert _mails_to("student@example-university.example") == []
    assert outreach.start_outreach("LEAD-LI-019", actor="MOCK-REV-001", override=True)["sent"] == 1
    override = [e for e in audit.entries(case_id="CASE-LI-019") if e["action"] == "outreach_override_low_priority"]
    assert len(override) == 1 and override[0]["actor"] == "MOCK-REV-001"


def test_normal_lead_needs_no_override(imported):
    assert outreach.start_outreach("LEAD-LI-001")["sent"] == 1
    assert not any(e["action"] == "outreach_override_low_priority" for e in audit.entries())


def test_low_score_override_over_the_api(client):
    from conftest import login
    login(client, "reviewer")
    client.post("/api/leads/import")
    refused = client.post("/api/leads/LEAD-LI-019/outreach", json={})
    assert refused.status_code == 409 and "19 scores 0 < 30" in refused.json()["detail"]
    assert client.post("/api/leads/LEAD-LI-019/outreach", json={"override": True}).json()["sent"] == 1


class _OnlineLLM:
    name, offline = "stub", False

    def __init__(self, reply=None, fail=False):
        self.reply, self.fail = reply, fail

    def generate(self, system, prompt):
        if self.fail:
            raise LLMError("model down")
        return self.reply

    def generate_json(self, system, prompt):
        return {}


def test_llm_opening_is_used_when_it_follows_the_rules(imported):
    providers.set_provider("LLM_PROVIDER", _OnlineLLM("Congratulations on the new Dubai project at Example Corp."))
    outreach.start_outreach("LEAD-LI-001")
    assert "Congratulations on the new Dubai project" in _mails_to("hr@example.com")[0]["body"]


@pytest.mark.parametrize("llm", [_OnlineLLM("We guarantee your visas will be approved!"), _OnlineLLM(fail=True)])
def test_bad_or_failed_llm_opening_falls_back_to_template(imported, llm):
    providers.set_provider("LLM_PROVIDER", llm)
    outreach.start_outreach("LEAD-LI-001")
    body = _mails_to("hr@example.com")[0]["body"]
    assert "Example Corp (fictional) is hiring Software Engineers" in body and "guarantee" not in body.lower()


# ---------------------------------------------------------------- Follow-ups
def test_follow_up_waits_three_days(imported):
    outreach.start_outreach("LEAD-LI-001")
    assert outreach.run_follow_ups(now=_later(2))["sent"] == 0
    assert outreach.run_follow_ups(now=_later(3))["sent"] == 1
    assert cases.get("CASE-LI-001")["state"] == "follow_up_1"


def test_third_follow_up_due_is_not_sent(imported):
    """Brief test case: third follow-up due -> no third follow-up is sent."""
    outreach.start_outreach("LEAD-LI-001")
    for days in (3, 6, 9, 12, 30):
        outreach.run_follow_ups(now=_later(days))
    types = [(m["subject"].split(":")[0]) for m in _mails_to("hr@example.com")]
    assert len(types) == 3                                       # first email + 2 follow-ups
    case = cases.get("CASE-LI-001")
    assert case["state"] == "follow_up_2" and case["follow_ups_sent"] == 2

    with pytest.raises(outreach.FollowUpLimitReached):           # even a direct call is refused
        outreach.queue_email(leads.get("LEAD-LI-001"), "follow_up", 3)
    with pytest.raises(Exception):                               # and the database refuses a counter of 3
        with db.tx() as c:
            c.execute("UPDATE cases SET follow_ups_sent=3 WHERE id='CASE-LI-001'")


def test_a_reply_stops_follow_ups(imported):
    outreach.start_outreach("LEAD-LI-001")
    outreach.run_follow_ups(now=_later(3))
    assert conversation.handle_inbound("LEAD-LI-001", "Thanks, tell me more about timelines.")["state"] == "conversation"
    outreach.run_follow_ups(now=_later(30))
    keys = [m["idempotency_key"] for m in _mails_to("hr@example.com")]
    assert keys == ["LEAD-LI-001:outreach:0", "LEAD-LI-001:follow_up:1", "LEAD-LI-001:reply:1"]   # no follow-up 2


def test_reply_cancels_a_follow_up_already_in_the_outbox(imported):
    outreach.start_outreach("LEAD-LI-001")
    outreach.queue_email(leads.get("LEAD-LI-001"), "follow_up", 1)        # queued, not yet delivered
    conversation.handle_inbound("LEAD-LI-001", "Yes, interested.")
    assert outreach.deliver_pending()["sent"] == 0
    assert db.q1("SELECT status FROM outbox WHERE idempotency_key='LEAD-LI-001:follow_up:1'")["status"] == "blocked"


# ---------------------------------------------------------------- Opt-out (gate)
@pytest.mark.parametrize("text", ["STOP", "stop", "Please unsubscribe me", "Remove me from your list",
                                  "Kindly stop emailing us.", "Please do not contact us again", "opt-out"])
def test_opt_out_phrases_are_detected(text):
    assert optouts.is_opt_out_request(text)


@pytest.mark.parametrize("text", ["We can't stop hiring engineers this year", "Tell me more",
                                  "Is there a bus stop near your office?"])
def test_ordinary_replies_are_not_opt_outs(text):
    assert not optouts.is_opt_out_request(text)


def test_GATE_opt_out_stops_all_outreach(imported):
    """Gate: an opt-out reply stops ALL outreach to that address, whatever happens next."""
    outreach.start_outreach("LEAD-LI-001")
    outreach.queue_email(leads.get("LEAD-LI-001"), "follow_up", 1)       # already queued before the opt-out
    result = conversation.handle_inbound("LEAD-LI-001", "STOP")
    assert (result["opt_out"], result["state"], result["reply_sent"]) == (True, "outreach_stopped", False)

    outreach.deliver_pending()
    outreach.run_follow_ups(now=_later(3))
    outreach.run_follow_ups(now=_later(30))
    outreach.start_outreach("LEAD-LI-001")
    outreach.run_outreach(min_score=0)
    leads.import_leads()                                                  # the duplicate profile cannot sneak back in

    assert len(_mails_to("hr@example.com")) == 1                          # only the email before the opt-out
    assert cases.get("CASE-LI-001")["state"] == "outreach_stopped"
    assert optouts.is_opted_out(" HR@Example.com ")
    actions = [e["action"] for e in audit.entries(case_id="CASE-LI-001")]
    assert "opt_out_recorded" in actions and "email_blocked_opt_out" in actions


def test_opt_out_is_checked_again_right_before_delivery(imported):
    lead = leads.get("LEAD-LI-002")
    outreach.queue_email(lead, "outreach", 0)
    optouts.record(lead["email_norm"], reason="phoned the office")       # opt-out arrives another way
    assert outreach.deliver_pending() == {"sent": 0, "blocked": 1, "failed": 0}


# ---------------------------------------------------------------- Outbox reliability
def test_outbox_key_is_unique(imported):
    lead = leads.get("LEAD-LI-001")
    first = outreach.queue_email(lead, "outreach", 0)
    assert outreach.queue_email(lead, "outreach", 0) == first
    with pytest.raises(Exception):
        with db.tx() as c:
            c.execute("INSERT INTO outbox(idempotency_key, lead_id, email_type, sequence_number, to_addr, subject, "
                      "body, created_at) VALUES ('LEAD-LI-001:outreach:0', 'x', 'outreach', 0, 'a', 'b', 'c', 'd')")


def test_crash_after_send_before_mark_does_not_duplicate(imported):
    """Simulates a restart between "transport sent it" and "outbox row marked sent"."""
    lead = leads.get("LEAD-LI-001")
    outreach.queue_email(lead, "outreach", 0)
    row = db.q1("SELECT * FROM outbox WHERE lead_id='LEAD-LI-001'")
    providers.mail().send(to=row["to_addr"], subject=row["subject"], body=row["body"],
                          idempotency_key=row["idempotency_key"])          # sent, then "crash"
    providers.reset()                                                       # "restart"
    assert outreach.deliver_pending()["sent"] == 1                         # row is re-processed ...
    assert len(_mails_to("hr@example.com")) == 1                           # ... but the email exists once


class _BrokenTransport:
    name = "broken"

    def send(self, **kwargs):
        raise ConnectionError("mail server down")

    def receive(self, **kwargs):
        return 0

    def messages(self, employer_id=None, limit=200):
        return []


def test_transport_failure_flags_the_case_and_does_not_crash(imported, monkeypatch):
    monkeypatch.setattr("app.retry.time.sleep", lambda s: None)
    providers.set_provider("MAIL_TRANSPORT", _BrokenTransport())
    assert outreach.start_outreach("LEAD-LI-001")["failed"] == 1
    row = db.q1("SELECT * FROM outbox WHERE lead_id='LEAD-LI-001'")
    assert row["status"] == "failed" and row["attempts"] == outreach.SEND_ATTEMPTS
    case = cases.get("CASE-LI-001")
    assert "email_delivery_failed" in case["flags"] and case["state"] == "lead_imported"


def test_body_without_disclosure_is_never_delivered(imported):
    lead = leads.get("LEAD-LI-001")
    outreach.queue_email(lead, "outreach", 0)
    with db.tx() as c:
        c.execute("UPDATE outbox SET body='Hello, no disclosure here' WHERE lead_id='LEAD-LI-001'")
    assert outreach.deliver_pending()["blocked"] == 1
    assert _mails_to("hr@example.com") == []


# ---------------------------------------------------------------- API
def test_outreach_api_flow(client):
    from conftest import login
    login(client, "reviewer")
    client.post("/api/leads/import")
    assert client.post("/api/outreach/run", json={}).json()["sent"] > 0
    assert client.post("/api/outreach/follow-ups", json={"days_ahead": 3}).json()["sent"] > 0
    stop = client.post("/api/leads/LEAD-LI-002/inbound", json={"body": "STOP"}).json()
    assert stop["opt_out"] is True
    assert client.post("/api/leads/NOPE/outreach").status_code == 404
