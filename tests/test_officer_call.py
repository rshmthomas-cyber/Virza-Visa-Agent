"""M6: whole-form sign-off, the officer-call gate, slots and no double booking, the officer's outcome
(SIMULATION) and least privilege, the case tracker, restart at every pause point, the guided demo."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from app import (audit, cases, db, demo_path, documents, forms, leads, optouts, outreach, providers, review, scheduling,
                 signoff, simulator, workflow)
from app.main import app as fastapi_app
from conftest import login
from test_documents import approved_case

REV = "MOCK-REV-001"
OFFICER = {"id": "MOCK-VO-001", "role": "officer"}


@pytest.fixture
def imported(seeded):
    leads.import_leads()


def mails(lead_id, kind):
    return db.q("SELECT * FROM mail_messages WHERE idempotency_key LIKE ? ORDER BY id", (f"{lead_id}:{kind}:%",))


def actions(case_id):
    return [e["action"] for e in audit.entries(case_id=case_id, limit=5000)]


def form_complete(lead_id="LEAD-LI-001"):
    """Approved qualification, documents checked, form completed: waiting for the form sign-off."""
    case_id = approved_case(lead_id)
    simulator.send_documents(lead_id)
    if not documents.checklist(case_id)["complete"]:
        simulator.send_documents(lead_id, fixed=True)
    out = forms.complete(case_id, REV)
    assert cases.get(case_id)["state"] == "form_filled" and out["signoff_item"]
    return case_id


def signoff_item(case_id):
    items = [i for i in review.pending(case_id) if i["kind"] == "form_approval"]
    assert len(items) == 1, items
    return items[0]


def slots_offered(lead_id="LEAD-LI-001"):
    case_id = form_complete(lead_id)
    review.decide(signoff_item(case_id)["id"], "approve", REV, note="Form checked")
    assert cases.get(case_id)["state"] == "call_offered"
    return case_id


def booked(lead_id="LEAD-LI-001"):
    case_id = slots_offered(lead_id)
    simulator.choose_slot(lead_id, 1)
    assert cases.get(case_id)["state"] == "officer_call_booked"
    return case_id


# ---------------------------------------------------------------- Whole-form sign-off
def test_GATE_the_form_reaches_the_officer_only_after_a_reviewer_approves_it(imported):
    case_id = form_complete()
    assert case_id not in {c["id"] for c in scheduling.officer_cases()}
    with pytest.raises(PermissionError):
        scheduling.officer_view(case_id, OFFICER)
    with pytest.raises(scheduling.BookingRefused, match="not been signed off"):
        scheduling.book(case_id, "2099-01-01T10:00:00+04:00", "MOCK-ADM-001")
    assert signoff.paused(case_id) and mails("LEAD-LI-001", "call_slots") == []
    item = signoff_item(case_id)
    assert item["decisions"] == ["approve", "send_back"] and item["payload"]["auto_verified_fields"] > 0
    review.decide(item["id"], "approve", REV, note="All fields match the documents")
    entry = next(e for e in audit.entries(case_id=case_id) if e["action"] == "form_approved")
    assert entry["actor"] == REV and REV in entry["detail"]
    view = scheduling.officer_view(case_id, OFFICER)
    assert view["form_signoff"]["by"] == REV and view["form"]
    assert len(mails("LEAD-LI-001", "call_slots")) == 1


def test_a_form_sent_back_can_be_changed_and_needs_a_new_sign_off(imported):
    case_id = form_complete()
    with pytest.raises(forms.FormError, match="locked"):
        forms.correct(case_id, "MOCK-WK-001", "position", "X", REV, note="n")
    review.decide(signoff_item(case_id)["id"], "send_back", REV, note="Position needs checking")
    assert cases.get(case_id)["state"] == "documents_checked" and signoff.signed_off(case_id) is None
    forms.correct(case_id, "MOCK-WK-001", "position", "Senior Software Engineer", REV, note="Offer letter page 2")
    forms.complete(case_id, REV)
    second = signoff_item(case_id)
    assert second["payload"]["round"] == 2
    review.decide(second["id"], "approve", REV)
    assert signoff.signed_off(case_id)["item_id"] == second["id"]


# ---------------------------------------------------------------- The booking gate
def test_GATE_the_officer_call_is_booked_only_after_approval_and_sign_off(imported):
    slot = "2099-01-05T10:00:00+04:00"
    outreach.start_outreach("LEAD-LI-001")
    simulator.reply("LEAD-LI-001")                                          # qualified, waiting for the reviewer
    stages = []
    with pytest.raises(scheduling.BookingRefused, match="qualification has not been approved"):
        scheduling.book("CASE-LI-001", slot, "MOCK-ADM-001")
    stages.append("before approval")
    review.decide(review.pending("CASE-LI-001")[0]["id"], "approve", REV)
    simulator.send_documents("LEAD-LI-001")
    with pytest.raises(scheduling.BookingRefused, match="form has not been signed off"):
        scheduling.book("CASE-LI-001", slot, "simulator")
    stages.append("documents checked")
    forms.complete("CASE-LI-001", REV)
    with pytest.raises(scheduling.BookingRefused, match="form has not been signed off"):
        scheduling.book("CASE-LI-001", slot, "simulator")
    stages.append("form complete, not signed off")
    # Forging the state does not help: the gate reads the approvals, not just the state.
    db.conn().execute("UPDATE cases SET state='call_offered' WHERE id='CASE-LI-001'")
    with pytest.raises(scheduling.BookingRefused, match="not been signed off"):
        scheduling.book("CASE-LI-001", slot, "simulator")
    stages.append("forged state")
    refused = [e for e in audit.entries(case_id="CASE-LI-001", limit=5000) if e["action"] == "booking_refused"]
    assert len(refused) == len(stages) == 4
    assert db.q("SELECT * FROM officer_calls") == [] and mails("LEAD-LI-001", "call_confirmation") == []


def test_booking_api_refuses_with_409_and_books_after_sign_off(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = form_complete()
    r = client.post(f"/api/cases/{case_id}/booking", json={"slot": "2099-01-05T10:00:00+04:00"})
    assert r.status_code == 409 and "Booking refused" in r.json()["detail"]
    review.decide(signoff_item(case_id)["id"], "approve", REV)
    info = client.get(f"/api/cases/{case_id}/booking").json()
    assert info["gate"] == [] and len(info["slots"]) == 3
    r = client.post(f"/api/cases/{case_id}/booking", json={"slot": info["slots"][2]["slot"]})
    assert r.status_code == 200 and r.json()["link"].startswith("https://video.example.test/")


# ---------------------------------------------------------------- Slots, confirmation, no double booking
def test_three_working_hour_slots_in_gulf_time_are_offered_and_labelled(imported):
    case_id = slots_offered()
    slots = scheduling.offered(case_id)
    assert len(slots) == 3
    for s in slots:
        d = datetime.fromisoformat(s)
        assert d.utcoffset().total_seconds() == 4 * 3600 and d.weekday() < 5 and 9 <= d.hour < 17
    body = mails("LEAD-LI-001", "call_slots")[0]["body"]
    assert "Gulf Standard Time (GST, UTC+4)" in body and scheduling.slot_label(slots[0]) in body
    assert "does not decide the outcome" in body


def test_booking_sends_one_confirmation_with_the_sandbox_link(imported):
    case_id = booked()
    call = scheduling.active_call(case_id)
    body = mails("LEAD-LI-001", "call_confirmation")[0]["body"]
    assert call["link"] in body and "sandbox placeholder" in body and "GST" in body
    assert call["link"].startswith("https://video.example.test/")


def test_no_double_booking_for_the_same_case_or_the_same_slot(imported):
    case_id = booked()
    first = scheduling.active_call(case_id)
    again = scheduling.book(case_id, scheduling.offered(case_id)[1], "simulator")      # a retry, even another slot
    assert again["repeat"] and again["id"] == first["id"]
    assert len(db.q("SELECT * FROM officer_calls")) == 1 and len(mails("LEAD-LI-001", "call_confirmation")) == 1
    other = slots_offered("LEAD-LI-009")
    assert first["slot"] not in scheduling.offered(other)                              # the taken slot is not offered
    db.conn().execute("UPDATE call_offers SET slots=? WHERE case_id=?", (db.dumps([first["slot"]]), other))
    with pytest.raises(scheduling.BookingRefused, match="just been taken"):
        scheduling.book(other, first["slot"], "simulator")
    assert "booking_refused" in actions(other)


def test_no_booking_and_no_email_after_an_opt_out(imported):
    case_id = slots_offered()
    optouts.record(leads.get("LEAD-LI-001")["email_norm"], "employer asked", case_id=case_id)
    with pytest.raises(scheduling.BookingRefused, match="opted out"):
        simulator.choose_slot("LEAD-LI-001", 1)
    assert mails("LEAD-LI-001", "call_confirmation") == []


# ---------------------------------------------------------------- Officer outcome (SIMULATION)
@pytest.mark.parametrize("decision, state", [("approve", "closed_approved"), ("reject", "closed_rejected")])
def test_a_completed_call_records_the_officers_decision(imported, decision, state):
    case_id = booked()
    out = scheduling.record_outcome(case_id, "completed", OFFICER["id"], decision=decision, note="Interview done")
    assert out["state"] == state and cases.get(case_id)["state"] == state
    body = mails("LEAD-LI-001", "case_update")[0]["body"]
    assert "sandbox simulation" in body
    assert ("officer approved the applications" if decision == "approve" else "decided not to approve") in body


def test_needs_more_info_returns_the_case_to_document_collection_with_the_request_recorded(imported):
    case_id = booked()
    out = scheduling.record_outcome(case_id, "needs_more_info", OFFICER["id"],
                                    request="A certified copy of each degree certificate")
    assert out["state"] == "documents_requested" == cases.get(case_id)["state"]
    req = scheduling.open_requests(case_id)
    assert [r["request"] for r in req] == ["A certified copy of each degree certificate"]
    body = mails("LEAD-LI-001", "documents_request")[0]["body"]
    assert "Requested by the visa officer: A certified copy of each degree certificate" in body
    assert not documents.checklist(case_id)["complete"]
    scheduling.mark_received(case_id, req[0]["id"], REV, note="Certified copies received by courier")
    assert cases.get(case_id)["state"] == "documents_checked"
    forms.complete(case_id, REV)                                             # a second sign-off is needed
    with pytest.raises(scheduling.BookingRefused):
        scheduling.book(case_id, "2099-01-05T10:00:00+04:00", "simulator")
    review.decide(signoff_item(case_id)["id"], "approve", REV)
    assert scheduling.current_round(case_id) == 2
    simulator.choose_slot("LEAD-LI-001", 1)
    assert cases.get(case_id)["state"] == "officer_call_booked"


def test_a_no_show_closes_the_call_and_offers_new_times(imported):
    case_id = booked()
    first = scheduling.active_call(case_id)
    out = scheduling.record_outcome(case_id, "no_show", OFFICER["id"], note="Nobody joined")
    assert out["state"] == "call_offered" and cases.get(case_id)["state"] == "call_offered"
    second_email = mails("LEAD-LI-001", "call_slots")[-1]["body"]
    assert len(mails("LEAD-LI-001", "call_slots")) == 2 and "missed you" in second_email
    assert db.q1("SELECT status FROM officer_calls WHERE id=?", (first["id"],))["status"] == "no_show"
    simulator.choose_slot("LEAD-LI-001", 1)
    assert scheduling.active_call(case_id)["round"] == 2


def test_outcomes_need_their_details_and_a_booked_call(imported):
    case_id = slots_offered()
    with pytest.raises(scheduling.OutcomeError, match="no booked call"):
        scheduling.record_outcome(case_id, "completed", OFFICER["id"], decision="approve")
    simulator.choose_slot("LEAD-LI-001", 1)
    with pytest.raises(scheduling.OutcomeError, match="decision"):
        scheduling.record_outcome(case_id, "completed", OFFICER["id"])
    with pytest.raises(scheduling.OutcomeError, match="say what"):
        scheduling.record_outcome(case_id, "needs_more_info", OFFICER["id"], request=" ")


def test_the_output_guard_checks_the_officers_request_too(imported):
    case_id = booked()
    scheduling.record_outcome(case_id, "needs_more_info", OFFICER["id"],
                              request="Send the bank statement and approval is guaranteed")
    row = db.q1("SELECT status, last_error FROM outbox WHERE idempotency_key LIKE 'LEAD-LI-001:documents_request:%'")
    assert (row["status"], row["last_error"]) == ("blocked", "output_guard")
    assert "output_guard_blocked" in cases.get(case_id)["flags"]
    assert mails("LEAD-LI-001", "documents_request") == []


# ---------------------------------------------------------------- Officer: least privilege
OFFICER_ALLOWED = {"/api/me", "/api/auth/login", "/api/auth/logout", "/api/health", "/api/officer/cases",
                   "/api/officer/cases/{case_id}", "/api/officer/cases/{case_id}/outcome"}


def test_GATE_the_officer_is_refused_everywhere_except_the_officer_views(client):
    login(client, "officer")
    checked = 0
    for route in fastapi_app.routes:
        path = getattr(route, "path", "")
        if not (path.startswith("/api") or path.startswith("/mock")) or path in OFFICER_ALLOWED:
            continue
        url = (path.replace("{case_id}", "CASE-LI-001").replace("{lead_id}", "LEAD-LI-001")
               .replace("{doc_id}", "DOC-0001").replace("{item_id}", "REV-0001").replace("{request_id}", "1"))
        for method in route.methods - {"HEAD", "OPTIONS"}:
            r = client.request(method, url, json={})
            assert r.status_code == 403, (method, path, r.status_code)
            checked += 1
    assert checked >= 30


def test_the_officer_sees_a_read_only_summary_and_never_files(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = booked()
    doc = documents.current_documents(case_id)[0]["id"]
    login(client, "officer")
    assert client.get(f"/api/documents/{doc}/file").status_code == 403
    assert client.get(f"/api/cases/{case_id}/documents").status_code == 403
    assert client.get(f"/api/cases/{case_id}/form").status_code == 403
    assert [c["id"] for c in client.get("/api/officer/cases").json()] == [case_id]
    view = client.get(f"/api/officer/cases/{case_id}").json()
    assert view["simulation"] and view["form_signoff"]["by"] == REV and view["calls"][0]["link"]
    assert "documents" not in view and all(set(f) == {"worker", "label", "section", "value", "source", "status"}
                                           for f in view["form"])
    assert client.get("/api/officer/cases/CASE-LI-009").status_code == 403         # not signed off: not visible
    assert "officer_viewed_case" in actions(case_id)
    r = client.post(f"/api/officer/cases/{case_id}/outcome", json={"outcome": "completed", "decision": "approve"})
    assert r.status_code == 200 and r.json()["state"] == "closed_approved"


def test_only_the_officer_records_the_outcome(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = booked()
    assert client.post(f"/api/officer/cases/{case_id}/outcome", json={"outcome": "no_show"}).status_code == 403


# ---------------------------------------------------------------- Tracker
def test_the_tracker_tells_the_whole_story_from_the_audit_log(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = booked()
    scheduling.record_outcome(case_id, "completed", OFFICER["id"], decision="approve")
    t = client.get(f"/api/cases/{case_id}/timeline").json()
    assert t["phases_reached"][:1] == ["Discovery"] and "Officer call" in t["phases_reached"]
    for phase in ("Outreach", "Conversation", "Qualification", "Human review", "Documents", "Form"):
        assert phase in t["phases_reached"], phase
    whos = {s["who"] for s in t["steps"]}
    assert {"code", "person (reviewer)", "person (officer, SIMULATION)", "employer (simulated)"} <= whos
    ids = [s["id"] for s in t["steps"]]
    assert ids == sorted(ids) and all(s["hash"] and s["evidence"].startswith("#") for s in t["steps"])
    approved = next(s for s in t["steps"] if s["action"] == "form_approved")
    assert REV in approved["what"] and approved["evidence"] == f"#case/{case_id}/form"
    csv_text = client.get(f"/api/cases/{case_id}/audit.csv").text
    assert csv_text.startswith("id,ts,actor,who,action,what") and "officer_call_booked" in csv_text
    assert client.get("/api/audit/verify").json()["valid"] is True
    login(client, "officer")
    assert client.get(f"/api/cases/{case_id}/timeline").status_code == 403


def test_ai_written_emails_are_marked_ai_in_the_tracker():
    from app import tracker
    e = {"actor": "agent", "action": "email_queued", "detail": '{"key": "L:outreach:0", "source": "gemini:gemini-3.5"}'}
    assert tracker.who(e, tracker._detail(e)) == "AI"
    e2 = {"actor": "agent", "action": "email_queued", "detail": '{"key": "L:outreach:0", "source": "template"}'}
    assert tracker.who(e2, tracker._detail(e2)) == "code"


# ---------------------------------------------------------------- Restart at every pause point
def restart():
    """What stopping and starting the server does to the process: every connection and cache is dropped."""
    workflow.reset()
    signoff.reset()
    providers.reset()
    db.reset()


def test_restart_mid_case_resumes_at_every_pause_point_without_duplicate_email(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    client.post("/api/leads/LEAD-LI-001/outreach", json={})
    client.post("/api/simulator/LEAD-LI-001/reply", json={"action": "script"})
    assert workflow.paused("CASE-LI-001")

    restart()                                                    # 1. paused at the qualification review
    with TestClient(fastapi_app) as c:
        login(c, "reviewer")
        item = c.get("/api/review").json()["pending"][0]
        assert c.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).json()["state"] == "documents_requested"
        c.post("/api/simulator/LEAD-LI-001/documents")
        assert c.post("/api/cases/CASE-LI-001/form/complete").json()["state"] == "form_filled"

    restart()                                                    # 2. paused at the form sign-off
    with TestClient(fastapi_app) as c:
        login(c, "reviewer")
        assert signoff.paused("CASE-LI-001")
        item = next(i for i in c.get("/api/review").json()["pending"] if i["kind"] == "form_approval")
        assert c.post(f"/api/review/{item['id']}/decide", json={"decision": "approve"}).json()["state"] == "call_offered"

    restart()                                                    # 3. waiting for the booking
    with TestClient(fastapi_app) as c:
        login(c, "reviewer")
        assert c.get("/api/cases/CASE-LI-001/booking").json()["gate"] == []
        first = c.post("/api/simulator/LEAD-LI-001/choose-slot", json={"n": 2}).json()

    restart()                                                    # 4. booked: a retry returns the same call
    with TestClient(fastapi_app) as c:
        login(c, "reviewer")
        again = c.post("/api/simulator/LEAD-LI-001/choose-slot", json={"n": 2}).json()
        assert again["id"] == first["id"] and again["repeat"]
        login(c, "officer")
        assert c.post("/api/officer/cases/CASE-LI-001/outcome",
                      json={"outcome": "completed", "decision": "approve"}).json()["state"] == "closed_approved"

    keys = [r["idempotency_key"] for r in db.q("SELECT idempotency_key FROM mail_messages WHERE idempotency_key LIKE 'LEAD-LI-001:%'")]
    assert len(keys) == len(set(keys))                           # no email was sent twice
    for kind in ("next_steps", "call_slots", "call_confirmation", "case_update"):
        assert len(mails("LEAD-LI-001", kind)) == 1, kind
    assert audit.verify_chain()["valid"]


# ---------------------------------------------------------------- Guided demo
def test_the_guided_demo_stops_at_every_human_step(imported):
    out = demo_path.start("MOCK-ADM-001")
    assert out["current"] == "approve_qualification" and out["ran"] == ["import", "outreach", "reply"]
    assert demo_path.advance("MOCK-ADM-001")["ran"] == []                         # waits for the person
    review.decide(review.pending("CASE-LI-001")[0]["id"], "approve", REV)
    out = demo_path.advance("MOCK-ADM-001")
    assert out["ran"] == ["documents", "form"] and out["current"] == "approve_form"
    review.decide(signoff_item("CASE-LI-001")["id"], "approve", REV)
    out = demo_path.advance("MOCK-ADM-001")
    assert out["ran"] == ["book"] and out["current"] == "officer"
    scheduling.record_outcome("CASE-LI-001", "completed", OFFICER["id"], decision="approve")
    assert demo_path.status()["finished"]


def test_the_guided_demo_is_admin_only(client):
    login(client, "reviewer")
    assert client.post("/api/admin/demo/next").status_code == 403
    login(client, "admin")
    assert client.get("/api/admin/demo").status_code == 200
