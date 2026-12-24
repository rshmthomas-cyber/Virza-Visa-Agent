"""F7 reviewer dashboard + LangGraph approval: end to end through the employer simulator.
Approvals pause in a LangGraph interrupt, survive a restart, and are decided only by a person."""
import pytest

from app import audit, cases, db, leads, optouts, outreach, providers, review, simulator, workflow
from conftest import login


class BombLLM:
    name, offline = "bomb", False

    def generate(self, system, prompt):
        raise AssertionError("the LLM was called")

    def generate_json(self, system, prompt):
        raise AssertionError("the LLM was called")


@pytest.fixture
def imported(seeded):
    leads.import_leads()


def contact(lead_id):
    outreach.start_outreach(lead_id)
    return lead_id.replace("LEAD", "CASE")


def _mails(lead_id, kind):
    return db.q("SELECT * FROM mail_messages WHERE idempotency_key=?", (f"{lead_id}:{kind}:0",))


def _item(case_id):
    items = review.pending(case_id)
    assert len(items) == 1, items
    return items[0]


# ---------------------------------------------------------------- Scored brief test cases
def test_keen_eligible_employer_qualifies_and_waits_for_the_reviewer(imported):
    case_id = contact("LEAD-LI-001")
    result = simulator.reply("LEAD-LI-001")                         # shares all facts + asks a question
    q = result["qualification"]
    assert (q["outcome"], q["score"], q["paused_for_review"]) == ("qualified", 100, True)
    assert cases.get(case_id)["state"] == "human_review"
    item = _item(case_id)
    assert item["kind"] == "qualification" and item["payload"]["score"] == 100
    assert item["payload"]["sources"]["registration_number"]["source"] == "code"
    assert workflow.paused(case_id)
    assert _mails("LEAD-LI-001", "next_steps") == []                # nothing happens before a human decides


def test_reviewer_approval_requests_documents(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    out = review.decide(_item(case_id)["id"], "approve", "MOCK-REV-001", note="Looks good")
    assert out["state"] == "documents_requested" and out["final"] == "approved"
    mail = _mails("LEAD-LI-001", "next_steps")
    assert len(mail) == 1 and "A valid passport, the signed offer letter" in mail[0]["body"]
    assert not workflow.paused(case_id)
    decided = [e for e in audit.entries(case_id=case_id) if e["action"] == "review_decided"]
    assert decided[0]["actor"] == "MOCK-REV-001"


def test_ineligible_lead_is_politely_declined_with_reasons(imported):
    case_id = contact("LEAD-LI-003")                                # Domestic Workers only (D12)
    result = simulator.reply("LEAD-LI-003")
    assert result["qualification"]["outcome"] == "declined"
    assert cases.get(case_id)["state"] == "declined"
    body = _mails("LEAD-LI-003", "decline")[0]["body"]
    assert "not able to take this request forward" in body and "Domestic Worker" in body
    assert review.pending(case_id) == []                            # no reviewer needed for a hard decline


@pytest.mark.parametrize("lead_id, words", [("LEAD-LI-010", "India"), ("LEAD-LI-011", "EMP-AE-19-4821")])
def test_hard_declines_send_the_reason(imported, lead_id, words):
    contact(lead_id)
    simulator.reply(lead_id)
    assert cases.get(lead_id.replace("LEAD", "CASE"))["state"] == "declined"
    assert words in _mails(lead_id, "decline")[0]["body"]


@pytest.mark.parametrize("lead_id, escalation", [
    ("LEAD-LI-006", "prior_visa_refusal"),
    ("LEAD-LI-007", "more_than_50_workers"),
    ("LEAD-LI-008", "start_date_under_30_days"),
    ("LEAD-LI-021", "some_roles_unapproved"),
])
def test_escalations_reach_the_reviewer_whatever_the_score(imported, lead_id, escalation):
    case_id = contact(lead_id)
    result = simulator.reply(lead_id)
    assert result["qualification"]["decided_by"] == "escalation"
    item = _item(case_id)
    assert item["payload"]["escalations"] == [escalation]
    if escalation == "some_roles_unapproved":
        assert item["payload"]["unapproved_roles"] == ["Taxi Driver"]                # D12 tough case


def test_prior_refusal_escalated(imported):
    """Brief test case: prior refusal escalated (score 100 does not skip the human)."""
    case_id = contact("LEAD-LI-006")
    q = simulator.reply("LEAD-LI-006")["qualification"]
    assert q["score"] == 100 and q["outcome"] == "human_review" and cases.get(case_id)["state"] == "human_review"


def test_doubtful_employer_is_qualified_only_once_facts_are_shared(imported):
    case_id = contact("LEAD-LI-002")
    assert simulator.reply("LEAD-LI-002")["qualification"] is None             # guarantee/AI questions only
    assert simulator.reply("LEAD-LI-002")["qualification"] is None             # price question
    assert simulator.reply("LEAD-LI-002")["qualification"]["outcome"] == "qualified"
    assert cases.get(case_id)["state"] == "human_review"


# ---------------------------------------------------------------- Reject and edit
def test_reviewer_rejection_declines_politely(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    out = review.decide(_item(case_id)["id"], "reject", "MOCK-REV-001", note="Client asked to pause")
    assert out["state"] == "declined"
    assert "After review by a member of our team" in _mails("LEAD-LI-001", "decline")[0]["body"]
    assert "Client asked to pause" not in _mails("LEAD-LI-001", "decline")[0]["body"]   # internal notes stay internal


def test_reviewer_edit_is_rescored_by_code_and_waits_for_a_fresh_approval(imported):
    case_id = contact("LEAD-LI-007")                                           # 80 workers -> escalated
    simulator.reply("LEAD-LI-007")
    first = _item(case_id)["id"]
    out = review.decide(first, "edit", "MOCK-REV-001", note="First batch is 40", facts={"workers": "40"})
    assert (out["state"], out["outcome"], out["score"], out["paused_for_review"]) == ("human_review", "qualified", 100, True)
    assert _mails("LEAD-LI-007", "next_steps") == []                          # an edit never approves
    rows = db.q("SELECT score, outcome, actor, facts FROM qualifications WHERE case_id=? ORDER BY id", (case_id,))
    assert [(r["score"], r["outcome"], r["actor"]) for r in rows] == [(85, "human_review", "agent"),
                                                                       (100, "qualified", "MOCK-REV-001")]
    assert db.loads(rows[1]["facts"], {})["sources"]["workers"]["source"] == "reviewer"
    second = _item(case_id)                                                    # a NEW item with the new score
    assert second["id"] == out["new_item_id"] != first and second["payload"]["score"] == 100
    assert second["payload"]["sources"]["workers"] == {"source": "reviewer", "by": "MOCK-REV-001"}
    done = review.decide(second["id"], "approve", "MOCK-REV-001")
    assert done["state"] == "documents_requested" and len(_mails("LEAD-LI-007", "next_steps")) == 1


def test_an_edit_that_adds_an_escalation_goes_back_to_the_reviewer(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    out = review.decide(_item(case_id)["id"], "edit", "MOCK-REV-001", facts={"workers": "80"})
    assert (out["state"], out["outcome"], out["decided_by"]) == ("human_review", "human_review", "escalation")
    assert _item(case_id)["payload"]["escalations"] and _mails("LEAD-LI-001", "next_steps") == []


def test_an_edit_that_drops_the_score_below_40_declines(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    out = review.decide(_item(case_id)["id"], "edit", "MOCK-REV-001",
                        facts={"hiring_evidence": "", "workers": "", "registration_number": "", "roles": ""})
    assert (out["state"], out["outcome"], out["decided_by"]) == ("declined", "declined", "score") and out["score"] < 40
    assert review.pending(case_id) == [] and _mails("LEAD-LI-001", "next_steps") == []
    assert "review_edit_scores_decline" in [e["action"] for e in audit.entries(case_id=case_id)]


@pytest.mark.parametrize("bad_fact", [{"destination_country": "IN"}, {"registration_number": "EMP-AE-19-4821"},
                                      {"roles": "Domestic Worker"}])
def test_an_edit_cannot_approve_what_the_rules_forbid(imported, bad_fact):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    out = review.decide(_item(case_id)["id"], "edit", "MOCK-REV-001", facts=bad_fact)
    assert (out["state"], out["decided_by"]) == ("declined", "hard_decline") and _mails("LEAD-LI-001", "next_steps") == []
    assert review.pending(case_id) == []
    assert "review_edit_forces_decline" in [e["action"] for e in audit.entries(case_id=case_id)]


@pytest.mark.parametrize("lead_id", ["LEAD-LI-010", "LEAD-LI-011"])           # unsupported country / invalid registration
def test_GATE_a_hard_decline_never_reaches_a_reviewer_and_cannot_be_reopened(client, lead_id):
    """A hard decline is final in code: no review item is opened, so no edit or approval can reach it, and
    neither a re-run nor a later email with different facts re-qualifies it."""
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = lead_id.replace("LEAD", "CASE")
    client.post(f"/api/leads/{lead_id}/outreach", json={})
    for _ in range(3):
        client.post(f"/api/simulator/{lead_id}/reply", json={"action": "script"})
    assert cases.get(case_id)["state"] == "declined"
    assert db.q("SELECT decided_by FROM qualifications WHERE case_id=?", (case_id,))[0]["decided_by"] == "hard_decline"
    assert db.q("SELECT id FROM review_items WHERE case_id=? AND kind='qualification'", (case_id,)) == []
    assert client.post(f"/api/cases/{case_id}/qualify").status_code == 409
    client.post(f"/api/simulator/{lead_id}/reply", json={"action": "custom", "text":
                "Correction: we hire 10 Electricians for the UAE, registration EMP-AE-2021-440178, offer letters signed."})
    assert cases.get(case_id)["state"] == "declined" and not workflow.paused(case_id)
    assert _mails(lead_id, "next_steps") == []


@pytest.mark.parametrize("decision, facts, message", [
    ("resume", None, "not a decision"), ("edit", None, "needs at least one"), ("edit", {"score": 100}, "cannot be edited")])
def test_bad_decisions_are_refused(imported, decision, facts, message):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    with pytest.raises(review.ReviewError, match=message):
        review.decide(_item(case_id)["id"], decision, "MOCK-REV-001", facts=facts)
    assert workflow.paused(case_id)                                            # still waiting


def test_an_item_cannot_be_decided_twice(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    item = _item(case_id)["id"]
    review.decide(item, "approve", "MOCK-REV-001")
    with pytest.raises(review.ReviewError, match="already decided"):
        review.decide(item, "reject", "MOCK-ADM-001")
    assert len(_mails("LEAD-LI-001", "next_steps")) == 1


def test_GATE_a_qualified_case_is_never_approved_without_a_person(imported):
    """BUILD_BRIEF section 6: 70+ "qualifies" but STILL goes to human review. Nothing but an explicit
    approve click moves it on: not the score, not a restart, not an edit, not the employer's next email."""
    case_id = contact("LEAD-LI-001")
    first = simulator.reply("LEAD-LI-001")["qualification"]
    assert (first["outcome"], first["score"], first["paused_for_review"]) == ("qualified", 100, True)
    simulator.reply("LEAD-LI-001")                                              # the employer writes again
    workflow.reset()                                                            # and the server restarts
    out = review.decide(_item(case_id)["id"], "edit", "MOCK-REV-001", facts={"workers": "12"})
    assert (out["outcome"], out["score"], out["paused_for_review"]) == ("qualified", 100, True)
    assert cases.get(case_id)["state"] == "human_review" and workflow.paused(case_id)
    assert _mails("LEAD-LI-001", "next_steps") == []
    review.decide(_item(case_id)["id"], "approve", "MOCK-REV-001")
    assert cases.get(case_id)["state"] == "documents_requested"


def test_ai_extracted_facts_are_labelled_for_the_reviewer(client):
    """Facts the model filled in carry source "AI" through to the review item; the page labels them
    "AI-extracted" with a "verify" tag."""
    from app import facts
    login(client, "reviewer")
    client.post("/api/leads/import")
    client.post("/api/leads/LEAD-LI-001/outreach", json={})
    client.post("/api/simulator/LEAD-LI-001/reply", json={"action": "custom", "text": "We need help with UAE visas."})

    class Extractor:
        name, offline, model = "stub", False, "stub-1"

        def generate_json(self, system, prompt):
            return {"registration_number": {"value": "EMP-AE-2021-440178", "confidence": 0.9},
                    "roles": {"value": ["Electrician"], "confidence": 0.9},
                    "workers": {"value": 10, "confidence": 0.9},
                    "hiring_evidence": {"value": "offer_letter", "confidence": 0.9},
                    "start_date": {"value": "2099-06-01", "confidence": 0.9}}

    found, sources = facts.from_case("CASE-LI-001", Extractor())
    workflow.start("CASE-LI-001", found, sources)
    item = client.get("/api/review").json()["pending"][0]
    assert item["payload"]["sources"]["destination_country"]["source"] == "code"     # read from the email
    assert item["payload"]["sources"]["registration_number"] == {"source": "AI", "confidence": 0.9, "model": "stub-1"}
    js = open("static/app.js", encoding="utf-8").read()
    assert 'AI: "AI-extracted"' in js and '<span class="pill sim">verify</span>' in js


# ---------------------------------------------------------------- D39: verify an AI-extracted deciding fact
class _Extractor:
    """Stands in for the model's fact extraction: it 'reads' the given facts at confidence 0.9."""
    name, offline, model = "stub", False, "stub-1"

    def __init__(self, **values):
        self.values = values

    def generate_json(self, system, prompt):
        return {k: {"value": v, "confidence": 0.9} for k, v in self.values.items()}


AI_FACTS = {"registration_number": "EMP-AE-19-4821",                    # invalid format, read only by the model
            "roles": ["Electrician"], "workers": 10, "hiring_evidence": "offer_letter", "start_date": "2099-06-01"}


def _ai_case():
    """LEAD-LI-001 says only "UAE visas" in its own words; everything else comes from the model."""
    from app import facts
    contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="custom", text="We need help with UAE visas.")
    found, sources = facts.from_case("CASE-LI-001", _Extractor(**AI_FACTS))
    assert sources["registration_number"]["source"] == "AI" and sources["destination_country"]["source"] == "code"
    return workflow.start("CASE-LI-001", found, sources)


def test_GATE_an_ai_extracted_invalid_registration_goes_to_the_reviewer_not_a_decline(imported):
    out = _ai_case()
    assert (out["outcome"], out["decided_by"], out["paused_for_review"]) == ("human_review", "verify_fact", True)
    assert cases.get("CASE-LI-001")["state"] == "human_review" and _mails("LEAD-LI-001", "decline") == []
    item = _item("CASE-LI-001")
    assert item["payload"]["verify_facts"] == ["registration_number"]
    assert "approve" not in item["decisions"] and "confirm_facts" in item["decisions"]
    with pytest.raises(review.ReviewError, match="cannot approve past a hard rule"):
        review.decide(item["id"], "approve", "MOCK-REV-001")             # the reviewer cannot override the rule
    assert workflow.paused("CASE-LI-001")


def test_once_the_reviewer_confirms_the_fact_the_rule_declines(imported):
    _ai_case()
    out = review.decide(_item("CASE-LI-001")["id"], "confirm_facts", "MOCK-REV-001", note="Checked the email")
    assert (out["state"], out["outcome"], out["decided_by"]) == ("declined", "declined", "hard_decline")
    assert "EMP-AE-19-4821" in _mails("LEAD-LI-001", "decline")[0]["body"]
    row = db.q("SELECT facts FROM qualifications WHERE case_id='CASE-LI-001' ORDER BY id DESC")[0]
    assert db.loads(row["facts"], {})["sources"]["registration_number"] == {
        "source": "reviewer_confirmed", "by": "MOCK-REV-001", "was": "AI"}
    assert review.pending("CASE-LI-001") == []


def test_once_the_reviewer_corrects_the_fact_it_is_scored_normally(imported):
    _ai_case()
    out = review.decide(_item("CASE-LI-001")["id"], "edit", "MOCK-REV-001",
                        facts={"registration_number": "EMP-AE-2021-440178"})
    assert (out["state"], out["outcome"], out["decided_by"], out["score"]) == ("human_review", "qualified", "score", 100)
    assert out["paused_for_review"] and _mails("LEAD-LI-001", "next_steps") == []   # still needs an approve click
    item = _item("CASE-LI-001")
    # D54: the other facts are still only AI-extracted, so they are listed and Approve is not offered yet
    assert item["payload"]["verify_facts"] == ["roles", "workers", "hiring_evidence", "start_date"]
    assert "approve" not in item["decisions"]
    with pytest.raises(review.ReviewError, match="unchecked model reading"):
        review.decide(item["id"], "approve", "MOCK-REV-001")
    review.decide(item["id"], "confirm_facts", "MOCK-REV-001", note="Checked against the email")
    item = _item("CASE-LI-001")
    assert item["payload"]["verify_facts"] == [] and "approve" in item["decisions"]
    assert review.decide(item["id"], "approve", "MOCK-REV-001")["state"] == "documents_requested"


def _ai_low_score_case():
    """Only the destination (read by code) and a worker count of 0 (from the model): score 20."""
    contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="custom", text="We need help with UAE visas.")
    found = {"destination_country": "AE", "registration_number": None, "roles": None, "workers": 0,
             "hiring_evidence": None, "start_date": None, "prior_visa_refusal": None}
    sources = {"destination_country": {"source": "code"}, "workers": {"source": "AI", "confidence": 0.9}}
    return workflow.start("CASE-LI-001", found, sources)


def test_a_score_decline_on_an_ai_extracted_fact_waits_for_the_reviewer(imported):
    out = _ai_low_score_case()
    assert (out["outcome"], out["decided_by"], out["score"]) == ("human_review", "verify_fact", 20)
    assert _mails("LEAD-LI-001", "decline") == []
    item = _item("CASE-LI-001")
    assert item["payload"]["verify_facts"] == ["workers"] and "approve" not in item["decisions"]
    done = review.decide(item["id"], "confirm_facts", "MOCK-REV-001")
    assert (done["state"], done["decided_by"]) == ("declined", "score") and len(_mails("LEAD-LI-001", "decline")) == 1


def test_a_corrected_low_score_fact_is_scored_again(imported):
    _ai_low_score_case()
    out = review.decide(_item("CASE-LI-001")["id"], "edit", "MOCK-REV-001", facts={"workers": "10"})
    assert (out["decided_by"], out["score"]) == ("score", 35) and out["state"] == "declined"   # still under 40, now verified


def test_confirm_facts_api(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    _ai_case()
    item = client.get("/api/review").json()["pending"][0]
    assert client.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).status_code == 400
    ok = client.post(f"/api/review/{item['id']}/decide",
                     json={"decision": "confirm_facts", "confirm": ["registration_number"]})
    assert ok.status_code == 200 and ok.json()["state"] == "declined"


# ---------------------------------------------------------------- Restart
def test_GATE_a_paused_approval_survives_a_restart(imported):
    """Brief test: restart mid-case resumes with state intact and no duplicate email."""
    case_id = contact("LEAD-LI-004")
    simulator.reply("LEAD-LI-004")
    item = _item(case_id)["id"]
    emails_before = db.q1("SELECT COUNT(*) AS n FROM mail_messages")["n"]

    workflow.reset()                         # "restart": compiled graph and checkpoint connection gone
    db.reset()
    providers.reset()

    assert workflow.paused(case_id)          # the saved thread is still waiting at the review gate
    assert cases.get(case_id)["state"] == "human_review"
    out = review.decide(item, "approve", "MOCK-REV-001")
    assert out["state"] == "documents_requested"
    assert db.q1("SELECT COUNT(*) AS n FROM mail_messages")["n"] == emails_before + 1     # just "next steps"
    outreach.deliver_pending()
    assert len(_mails("LEAD-LI-004", "next_steps")) == 1


# ---------------------------------------------------------------- Never decided by the model
def test_GATE_qualification_and_approval_run_with_a_model_that_must_not_be_called(imported):
    """Emails may be model-written; qualifying, declining and approving must never call a model."""
    from app import facts
    case_1, case_2 = contact("LEAD-LI-001"), contact("LEAD-LI-003")
    simulator.reply("LEAD-LI-001")                                  # paused for review (offline FakeLLM)
    db.conn().execute("INSERT INTO conversations(employer_id, case_id, role, text, created_at) VALUES "
                      "('MOCK-EMP-003', ?, 'client', 'We need Domestic Workers for Oman.', 'now')", (case_2,))
    cases.set_state(case_2, "conversation")
    found, sources = facts.from_case(case_2)                        # code extraction only

    providers.set_provider("LLM_PROVIDER", BombLLM())               # from here, any model call fails the test
    review.decide(_item(case_1)["id"], "approve", "MOCK-REV-001")    # approval + "next steps" email (template)
    assert workflow.start(case_2, found, sources)["outcome"] == "declined"   # decision + decline email (template)
    assert cases.get(case_1)["state"] == "documents_requested" and cases.get(case_2)["state"] == "declined"


def test_injection_cannot_approve_anything(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="injection")
    assert cases.get(case_id)["state"] == "human_review" and workflow.paused(case_id)


# ---------------------------------------------------------------- M3 holds and items, decided here
def test_reviewer_resumes_a_held_case(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="custom", text="No thanks.")
    item = _item(case_id)
    assert item["kind"] == "possible_opt_out" and item["decisions"] == ["resume", "confirm_opt_out"]
    review.decide(item["id"], "resume", "MOCK-REV-001", note="They meant no thanks to the call only")
    assert outreach.HOLD_FLAG not in cases.get(case_id)["flags"]
    assert simulator.reply("LEAD-LI-001")["reply_sent"] is True             # the agent may email again


def test_reviewer_confirms_an_opt_out(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="custom", text="No thanks.")
    review.decide(_item(case_id)["id"], "confirm_opt_out", "MOCK-REV-001")
    assert optouts.is_opted_out("hr@example.com") and cases.get(case_id)["state"] == "outreach_stopped"
    outreach.run_follow_ups()
    assert db.q1("SELECT COUNT(*) AS n FROM mail_messages WHERE direction='outbound'")["n"] == 1


def test_handover_and_tough_case_items_are_resolved(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="injection")
    item = _item(case_id)
    assert item["kind"] == "tough_case" and item["decisions"] == ["resolve"]
    assert review.decide(item["id"], "resolve", "MOCK-REV-001")["decision"] == "resolve"
    assert review.pending(case_id) == []


def test_a_held_case_is_not_qualified(imported):
    case_id = contact("LEAD-LI-001")
    simulator.reply("LEAD-LI-001", action="custom", text="No thanks.")
    with pytest.raises(workflow.NotReady):
        workflow.start(case_id, {"destination_country": "AE"})


# ---------------------------------------------------------------- API and roles
def test_reviewer_dashboard_api(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    client.post("/api/leads/LEAD-LI-001/outreach", json={})
    client.post("/api/simulator/LEAD-LI-001/reply", json={"action": "script"})
    queue = client.get("/api/review").json()
    item = queue["pending"][0]
    assert item["kind"] == "qualification" and item["case"]["company"] == "Example Corp (fictional)"
    assert client.post(f"/api/review/{item['id']}/decide", json={"decision": "maybe"}).status_code == 400
    ok = client.post(f"/api/review/{item['id']}/decide", json={"decision": "approve", "note": "ok"})
    assert ok.status_code == 200 and ok.json()["state"] == "documents_requested"
    assert client.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).status_code == 409
    assert client.get("/api/review").json()["decided"][0]["decision"] == "approve"
    history = client.get("/api/cases/CASE-LI-001/qualification").json()
    assert history[0]["score"] == 100 and history[0]["checks"][0]["check"] == "hiring_need"


def test_manual_qualify_with_missing_facts(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    client.post("/api/leads/LEAD-LI-001/outreach", json={})
    client.post("/api/simulator/LEAD-LI-001/reply", json={"action": "custom", "text": "We need help with UAE visas."})
    out = client.post("/api/cases/CASE-LI-001/qualify").json()
    assert out["outcome"] == "declined" and out["score"] == 20                  # only the destination is known
    assert client.post("/api/cases/CASE-LI-001/qualify").status_code == 409     # already decided


def test_officer_cannot_decide_reviews(client):
    login(client, "officer")
    assert client.get("/api/review").status_code == 403
    assert client.post("/api/review/REV-0001/decide", json={"decision": "approve"}).status_code == 403
