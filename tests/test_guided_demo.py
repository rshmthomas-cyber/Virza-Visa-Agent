"""Guided demo: the M6 browser-test bug (500 at step 3, case stuck in follow_up_1), its regression
tests, the whole demo end to end through the API with one session per role, and D51 (only the
reviewer approves; admin sees the Review page read-only)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import audit, cases, db, demo_path, demo_reset, leads, memory, outreach, review, simulator
from tests.conftest import PASSWORDS, login

ADMIN, REV = "MOCK-ADM-001", "MOCK-REV-001"


def actions(case_id: str = "CASE-LI-001") -> list[str]:
    return [e["action"] for e in audit.entries() if e["case_id"] == case_id]


def session(role: str) -> TestClient:
    """A separate browser session (own cookie jar) for one role, like a separate window."""
    from app.main import app
    c = TestClient(app)
    res = c.post("/api/auth/login", json={"username": role, "password": PASSWORDS[role]})
    assert res.status_code == 200, res.text
    return c


def mails(kind: str) -> list[dict]:
    return db.q("SELECT idempotency_key FROM mail_messages WHERE idempotency_key LIKE ?", (f"LEAD-LI-001:{kind}:%",))


# ---------------------------------------------------------------- The bug: regression tests
def test_a_reply_that_failed_half_way_does_not_leave_the_demo_stuck(seeded, monkeypatch):
    """Root cause: the reply was stored, then handling crashed. The old demo then sent the NEXT scripted
    turn (no facts; turn 3 even reads like an opt-out), so the case never qualified and stayed put."""
    real = memory.remember
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated crash half-way through the reply")
        return real(*a, **k)

    monkeypatch.setattr(memory, "remember", flaky)
    out = demo_path.start(ADMIN)
    assert out["error"] and "reply" in out["error"]                      # reported, not raised (no 500)
    assert out["current"] == "reply" and cases.get("CASE-LI-001")["state"] == "outreach_sent"
    assert "demo_step_failed" in actions()
    out = demo_path.advance(ADMIN)                                       # click again
    assert out["error"] is None and out["ran"] == ["reply"]
    assert out["current"] == "approve_qualification" and cases.get("CASE-LI-001")["state"] == "human_review"


def test_the_demo_continues_from_follow_up_1(seeded):
    """The reported state: follow-ups were sent before the employer replied."""
    demo_reset.reset_demo(ADMIN)
    leads.import_leads()
    outreach.start_outreach("LEAD-LI-001", actor="test")
    outreach.run_follow_ups(now=datetime.now(timezone.utc) + timedelta(days=4), actor="test")
    assert cases.get("CASE-LI-001")["state"] == "follow_up_1"
    simulator.reply("LEAD-LI-001", action="custom", text="Thanks, we will look at it next week.")   # no facts
    out = demo_path.advance(ADMIN)
    assert out["error"] is None and out["current"] == "approve_qualification"
    assert cases.get("CASE-LI-001")["state"] == "human_review"


def test_a_second_click_while_a_step_runs_gets_409_not_500(client):
    login(client, "admin")
    with demo_reset.exclusive():                                         # a step (or reset) is running
        assert client.post("/api/admin/demo/next").status_code == 409
        assert client.post("/api/admin/demo/start", json={"confirm": "RESET"}).status_code == 409
        assert client.post("/api/admin/demo-reset", json={"confirm": "RESET"}).status_code == 409
    assert client.post("/api/admin/demo/start", json={"confirm": "RESET"}).status_code == 200


def test_a_failing_step_is_a_message_not_a_500(client, monkeypatch):
    login(client, "admin")
    client.post("/api/admin/demo/start", json={"confirm": "RESET"})
    review.decide(review.pending("CASE-LI-001")[0]["id"], "approve", REV)

    def boom(*a, **k):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(simulator, "send_documents", boom)
    res = client.post("/api/admin/demo/next")
    assert res.status_code == 200 and "documents" in res.json()["error"] and "OSError" in res.json()["error"]
    assert "demo_step_failed" in actions()


def test_a_hold_is_shown_as_the_reviewer_s_turn(seeded):
    demo_reset.reset_demo(ADMIN)
    leads.import_leads()
    outreach.start_outreach("LEAD-LI-001", actor="test")
    cases.add_flag("CASE-LI-001", "possible_opt_out", actor="test")
    out = demo_path.advance(ADMIN)
    assert out["ran"] == [] and out["waiting_for"]["role"] == "reviewer" and "hold" in out["waiting_for"]["action"]


# ---------------------------------------------------------------- The whole demo, end to end
def test_the_guided_demo_runs_end_to_end_with_one_window_per_role(client):
    """All 9 steps through the API, as in the browser: admin drives, reviewer approves twice,
    officer (SIMULATION) records the outcome. Each pause names the role that must act."""
    admin, reviewer, officer = session("admin"), session("reviewer"), session("officer")

    st = admin.post("/api/admin/demo/start", json={"confirm": "RESET"}).json()
    assert st["ran"] == ["import", "outreach", "reply"] and st["current"] == "approve_qualification"
    assert st["waiting_for"]["role"] == "reviewer" and "Sign in as reviewer" in st["waiting_for"]["action"]
    assert "three browser windows" in st["tip"]
    assert admin.post("/api/admin/demo/next").json()["ran"] == []                       # waits for the person

    item = reviewer.get("/api/review").json()["pending"][0]
    assert admin.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).status_code == 403
    assert reviewer.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).status_code == 200

    st = admin.post("/api/admin/demo/next").json()
    assert st["ran"] == ["documents", "form"] and st["current"] == "approve_form"
    assert st["waiting_for"]["role"] == "reviewer" and "Approve form" in st["waiting_for"]["action"]
    sign = next(i for i in reviewer.get("/api/review").json()["pending"] if i["kind"] == "form_approval")
    assert reviewer.post(f"/api/review/{sign['id']}/decide", json={"decision": "approve"}).json()["state"] == "call_offered"

    st = admin.post("/api/admin/demo/next").json()
    assert st["ran"] == ["book"] and st["current"] == "officer" and st["waiting_for"]["role"] == "officer"

    assert officer.get("/api/officer/cases/CASE-LI-001").status_code == 200
    res = officer.post("/api/officer/cases/CASE-LI-001/outcome", json={"outcome": "completed", "decision": "approve"})
    assert res.status_code == 200

    st = admin.get("/api/admin/demo").json()
    assert st["finished"] and st["state"] == "closed_approved" and all(s["done"] for s in st["steps"])
    assert len(st["steps"]) == 9
    for kind in ("outreach", "next_steps", "call_slots", "call_confirmation", "case_update"):
        assert len(mails(kind)) == 1, kind                                                # every email once
    steps = [e["detail"] for e in audit.entries() if e["action"] == "demo_step"]      # newest first
    assert [db.loads(d, {})["step"] for d in reversed(steps)] == ["import", "outreach", "reply", "documents", "form", "book"]
    assert "demo_step_failed" not in actions()
    assert admin.get("/api/audit/verify").json()["valid"]


# ---------------------------------------------------------------- D51: only the reviewer decides
def test_GATE_only_the_reviewer_approves_admin_is_read_only(client):
    admin, reviewer = session("admin"), session("reviewer")
    admin.post("/api/admin/demo/start", json={"confirm": "RESET"})
    item = review.pending("CASE-LI-001")[0]

    page = admin.get("/api/review")                                          # admin can look
    assert page.status_code == 200 and page.json()["can_decide"] is False
    assert reviewer.get("/api/review").json()["can_decide"] is True
    for decision in ("approve", "reject"):                                   # ... but not act
        assert admin.post(f"/api/review/{item['id']}/decide", json={"decision": decision}).status_code == 403
    assert any(e["action"] == "access_denied" and e["actor"] == ADMIN for e in audit.entries())
    with pytest.raises(review.NotAllowed):                                   # nor through the code path
        review.decide(item["id"], "approve", ADMIN)
    assert "decision_refused" in actions()
    assert review.get(item["id"])["status"] == "pending"
    assert cases.get("CASE-LI-001")["state"] == "human_review"
    for path, body in ((f"/api/cases/CASE-LI-001/documents/resolve", {"check": "x", "result": "pass", "note": "n"}),
                       (f"/api/cases/CASE-LI-001/form/fields", {"worker_id": "w", "field": "f", "action": "confirm"})):
        assert admin.post(path, json=body).status_code == 403
    assert reviewer.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).status_code == 200


# ---------------------------------------------------------------- Optional branch: Show AI extraction (D54)
def test_the_ai_extraction_branch_offline_reviewer_confirms_and_corrects_then_approves(client):
    """Sample Desert Contracting replies vaguely. Code reads country, registration and "electricians";
    the offline FakeLLM extracts the worker count and hiring evidence. The Review page lists those as
    AI-extracted (amber); Approve is refused until the reviewer confirms or corrects every one."""
    admin, rev = session("admin"), session("reviewer")
    st = admin.get("/api/admin/demo/ai").json()
    assert st["state"] is None and st["current"] == "ai_import"

    st = admin.post("/api/admin/demo/ai/next").json()
    assert st["error"] is None and st["ran"] == ["ai_import", "ai_outreach", "ai_reply"], st
    assert st["state"] == "human_review" and st["waiting_for"]["role"] == "reviewer"
    assert "Confirm each one" in st["waiting_for"]["action"]
    assert admin.post("/api/admin/demo/ai/next").json()["ran"] == []           # waits for the person

    item = next(i for i in rev.get("/api/review").json()["pending"] if i["case_id"] == demo_path.AI_CASE)
    p = item["payload"]
    assert (p["outcome"], p["score"], p["decided_by"]) == ("qualified", 90, "score")
    assert p["verify_facts"] == ["workers", "hiring_evidence"]
    assert {k: v["source"] for k, v in p["sources"].items()} == {
        "destination_country": "code", "registration_number": "code", "roles": "code",
        "workers": "AI", "hiring_evidence": "AI"}
    assert p["sources"]["workers"]["model"] == "FakeLLM (offline, scripted)"
    assert "approve" not in item["decisions"] and "confirm_facts" in item["decisions"]
    assert "confirm or correct the number of workers, hiring evidence" in item["summary"]
    assert any("forty-odd people" in t for t in item["client_said"])           # the source, beside the facts

    # Approve is refused on an unchecked model reading, even through the API
    res = rev.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"})
    assert res.status_code == 400 and "unchecked model reading" in res.json()["detail"]
    # Admin cannot confirm (D51)
    assert admin.post(f"/api/review/{item['id']}/decide",
                      json={"decision": "confirm_facts", "confirm": ["workers"]}).status_code == 403

    # 1. Confirm the hiring evidence only
    out = rev.post(f"/api/review/{item['id']}/decide",
                   json={"decision": "confirm_facts", "confirm": ["hiring_evidence"], "note": "Email says signed off"}).json()
    item = review.get(out["new_item_id"])
    assert item["payload"]["verify_facts"] == ["workers"]
    assert item["payload"]["sources"]["hiring_evidence"] == {"source": "reviewer_confirmed", "by": REV, "was": "AI"}

    # 2. Correct the worker count and add the nurses code missed; unchanged fields keep their source
    out = rev.post(f"/api/review/{item['id']}/decide", json={"decision": "edit", "facts": {
        "workers": "42", "roles": "Electrician, Registered Nurse", "destination_country": "QA"}}).json()
    item = review.get(out["new_item_id"])
    s = item["payload"]["sources"]
    assert (s["workers"]["source"], s["roles"]["source"], s["destination_country"]["source"]) == ("reviewer", "reviewer", "code")
    assert item["payload"]["facts"]["roles"] == ["Electrician", "Registered Nurse"]
    assert item["payload"]["verify_facts"] == [] and "approve" in item["decisions"]
    assert admin.get("/api/admin/demo/ai").json()["current"] == "ai_verify"

    # 3. Now Approve is possible, and the branch is finished
    assert rev.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).json()["state"] == "documents_requested"
    st = admin.get("/api/admin/demo/ai").json()
    assert st["finished"] and st["waiting_for"] is None
    decided = [db.loads(e["detail"], {}) for e in audit.entries() if e["case_id"] == demo_path.AI_CASE and e["action"] == "review_decided"]
    assert [d["decision"] for d in reversed(decided)] == ["confirm_facts", "edit", "approve"]
    assert audit.verify_chain()["valid"] is True


def test_an_unchanged_edit_is_not_a_correction(seeded):
    """Sending a fact back unchanged must not quietly mark an AI fact as reviewer-checked (D54)."""
    demo_path.ai_advance(ADMIN)
    item = review.pending(demo_path.AI_CASE)[0]
    with pytest.raises(review.ReviewError, match="at least one changed fact"):
        review.decide(item["id"], "edit", REV, facts={"workers": 40, "hiring_evidence": "approved_headcount"})
    with pytest.raises(review.ReviewError, match="not waiting to be verified"):
        review.decide(item["id"], "confirm_facts", REV, confirm=["destination_country"])


def test_the_ai_branch_runs_alongside_the_main_demo_without_a_reset(seeded):
    demo_path.start(ADMIN)
    before = cases.get("CASE-LI-001")["state"]
    demo_path.ai_advance(ADMIN)
    assert cases.get("CASE-LI-001")["state"] == before                       # main path untouched
    assert demo_path.ai_status()["current"] == "ai_verify"
    assert "demo_reset" not in [e["action"] for e in audit.entries()][:5]
