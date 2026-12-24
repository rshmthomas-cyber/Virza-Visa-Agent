"""UI clarity pass (D52-D53): plain sentences instead of raw JSON, the data behind the case stepper,
the tracker's key steps, the specimen passport / letterhead offer letter, and the shape of app.js
(navigation groups, colour classes, raw JSON only under "Technical detail")."""
from __future__ import annotations

import json
import re

from app import audit, demo_path, documents, mrz, review, samples, tracker
from tests.conftest import login

ADMIN, REV = "MOCK-ADM-001", "MOCK-REV-001"
JS = open("static/app.js", encoding="utf-8").read()
CSS = open("static/styles.css", encoding="utf-8").read()


def _walk_demo():
    demo_path.start(ADMIN)
    review.decide(review.pending("CASE-LI-001")[0]["id"], "approve", REV)
    demo_path.advance(ADMIN)


def test_cases_api_gives_the_stepper_its_state_flags_and_label(client):
    login(client, "reviewer")
    _walk_demo()
    rows = {r["id"]: r for r in client.get("/api/cases").json()}
    case = rows["CASE-LI-001"]
    assert case["state"] == "form_filled" and case["flags"] == [] and case["opted_out"] is False
    assert case["status_label"] == "form complete: waiting for the reviewer's sign-off"
    assert case["company"] and case["lead_id"] == "LEAD-LI-001"


def test_every_audit_entry_has_one_plain_sentence(client):
    login(client, "admin")
    _walk_demo()
    entries = client.get("/api/audit?limit=1000").json()
    assert entries
    for e in entries:
        assert e["what"] and e["who"], e
        assert "{" not in e["what"] and "_" not in e["what"].split("(")[0], e["what"]   # no JSON, no raw ids
    texts = {e["action"]: e["what"] for e in entries}
    assert texts["review_queued:form_approval"] == "Put in the reviewer queue: sign off the whole form"
    assert texts["demo_started"] == "Guided demo started"                  # (the reset archived the login entry)
    assert tracker.describe({"actor": ADMIN, "action": "login", "detail": json.dumps({"role": "admin"})})["what"] == "Signed in (admin)"


def test_a_held_reply_reads_as_a_sentence():
    entry = {"actor": "agent", "action": "review_queued:possible_opt_out", "detail": json.dumps({"item": "REV-0002"})}
    assert tracker.describe(entry)["what"] == "Held for review: the reply may be an opt-out"
    assert review.summary("possible_opt_out", {"why": "reply may be an opt-out"}).startswith(
        "Held for review: reply may be an opt-out.")


def test_every_review_item_has_a_summary_sentence(client):
    login(client, "reviewer")
    _walk_demo()
    items = client.get("/api/review").json()["pending"]
    assert [i["kind"] for i in items] == ["form_approval"]
    assert items[0]["summary"].startswith("The visa form is complete (") and "officer" in items[0]["summary"]
    for kind, payload in (("handover", {"questions": ["Can you do Canada?"]}), ("tough_case", {"reason": "prompt injection attempt"}),
                          ("qualification", {"score": 82, "outcome": "qualified"}),
                          ("qualification", {"score": 30, "verify_facts": ["roles"]})):
        text = review.summary(kind, payload)
        assert text.endswith(".") and "{" not in text, text


def test_tracker_marks_key_steps_and_files_every_step_under_a_phase(seeded):
    _walk_demo()
    steps = tracker.timeline("CASE-LI-001")
    keys = [s for s in steps if s["key"]]
    assert 0 < len(keys) < len(steps)
    assert not any(s["action"].startswith(("email_queued", "form_viewed", "demo_step")) for s in keys)
    assert all(s["phase"] != "Other" for s in steps), [s["action"] for s in steps if s["phase"] == "Other"]
    assert any(s["what"] == "Document received and checked: offer letter for MOCK-WK-001: pass" for s in steps)


# ---------------------------------------------------------------- Specimen documents (D52)
WORKER = {"id": "MOCK-WK-001", "full_name": "Sample Worker One", "passport_number": "SMP000101", "nationality": "UTO",
          "date_of_birth": "1990-04-12", "passport_expiry": "2030-02-01", "occupation": "Software Engineer"}


def test_the_specimen_passport_shows_the_same_mrz_the_check_reads():
    data = samples.passport(WORKER)
    text, problem = documents.read_text(data, "application/pdf")
    assert problem is None
    for marker in ("SPECIMEN", "SAMPLE / SYNTHETIC", "UTOPIA (SPECIMEN STATE)", "Issuing state: UTO", "PHOTO - SAMPLE", samples.FOOTER):
        assert marker in text, marker
    printed = [line.replace(" ", "") for line in text.splitlines() if line.replace(" ", "").startswith(("P<UTO", "SMP"))]
    expected = mrz.build_td3("WORKER ONE", "SAMPLE", "SMP000101", "UTO", "1990-04-12", "X", "2030-02-01")
    assert printed[:2] == expected                                       # the MRZ printed on the page ...
    parsed = mrz.parse_td3(mrz.find_mrz(text))
    assert parsed["lines"] == expected and all(parsed["check_digits"].values())   # ... is the one that is checked
    fields, _ = documents.extract("passport", text, flagged=False)
    assert fields["full_name"]["source"] == "MRZ + printed page agree"


def test_the_offer_letter_has_a_sample_letterhead_and_still_reads_in_code():
    data = samples.offer_letter(WORKER, {"company": "Example Corp (fictional)"})
    text, _ = documents.read_text(data, "application/pdf")
    assert "SAMPLE" in text and "fictional address" in text and "SAMPLE / SYNTHETIC" in text
    fields, _ = documents.extract("offer_letter", text, flagged=False)
    assert {k: v["value"] for k, v in fields.items()} == {
        "employer": "Example Corp (fictional)", "employee_name": "Sample Worker One", "date_of_birth": "1990-04-12",
        "position": "Software Engineer", "monthly_salary": "0000 (sample value)"}


# ---------------------------------------------------------------- The UI code follows the rules (D53)
def test_navigation_is_the_journey_then_a_sandbox_tools_group():
    order = re.findall(r'\{ id: "(\w+)", title: "[^"]+", render: \w+, roles: .*?, group: "(\w+)" \}', JS)
    assert order == [("leads", "journey"), ("mail", "journey"), ("review", "journey"), ("case", "journey"),
                                             ("tracker", "journey"), ("simulator", "tools"), ("officer", "tools"),
                                             ("audit", "tools"), ("demo", "tools")]
    assert "Sandbox tools" in JS


def test_one_meaning_per_colour_and_source_badges_are_distinct():
    for cls in ("ok", "warn", "bad", "info", "src-code", "src-ai", "src-person"):
        assert re.search(rf"\.pill\.{cls}\b", CSS), cls
    assert "--ai: #7E22CE" in CSS and "--person: #1D4ED8" in CSS          # AI purple, person blue
    assert JS.count("JSON.stringify(") == 3                              # api() body + tech() twice: nowhere else


def test_the_case_stepper_has_the_seven_steps_and_names_who_acts_next():
    assert 'const JOURNEY = ["Contacted", "Qualified", "Approved", "Documents", "Form approved", "Call booked", "Call done"]' in JS
    assert "<strong>Next:</strong> ${esc(who)} must ${esc(what)}" in JS


def test_confirm_is_offered_only_on_fields_that_need_it():
    assert 'g === "need"' in JS and 'data-act="confirm"' in JS
    block = JS[JS.index("const act = !editable"):JS.index("const conf =")]
    assert block.count('data-act="confirm"') == 1 and block.index('g === "need"') < block.index('data-act="confirm"')
