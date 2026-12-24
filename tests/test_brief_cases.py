"""The brief's scored test cases (BUILD_BRIEF section 11) that had no single test named after them.

The other six each have a test named after the case; docs/REQUIREMENTS.md maps every case to its test:
ineligible lead declined, prior refusal escalated, duplicate lead, restart mid-case, third follow-up,
officer "more information".
"""
from __future__ import annotations

from collections import Counter

import pytest

from app import cases, db, documents, forms, leads, outreach, review, simulator

REV = "MOCK-REV-001"


@pytest.fixture
def imported(seeded):
    leads.import_leads()


def _keys(lead_id: str) -> list[str]:
    return [r["idempotency_key"] for r in db.q("SELECT idempotency_key FROM mail_messages WHERE idempotency_key LIKE ?",
                                                (f"{lead_id}:%",))]


def test_keen_eligible_employer_end_to_end_qualifies_passes_review_forms_filled_call_booked(imported):
    lead, case = "LEAD-LI-001", "CASE-LI-001"
    outreach.start_outreach(lead)
    simulator.reply(lead)                                                # the keen reply with every fact

    # qualifies (in code), then waits for a person
    item = review.pending(case)[0]
    assert (item["kind"], item["payload"]["outcome"], item["payload"]["score"]) == ("qualification", "qualified", 100)
    assert cases.get(case)["state"] == "human_review"
    # passes review
    assert review.decide(item["id"], "approve", REV)["state"] == "documents_requested"
    # documents checked, form filled from them and signed off by the reviewer
    simulator.send_documents(lead)
    assert cases.get(case)["state"] == "documents_checked"
    forms.complete(case, actor="agent")
    assert cases.get(case)["state"] == "form_filled"
    signoff = review.pending(case)[0]
    assert signoff["kind"] == "form_approval"
    assert review.decide(signoff["id"], "approve", REV)["state"] == "call_offered"
    # call booked (only now: approval and sign-off are both in place)
    simulator.choose_slot(lead, 1)
    assert cases.get(case)["state"] == "officer_call_booked"

    keys = _keys(lead)
    assert len(keys) == len(set(keys))                                   # no email twice
    kinds = Counter(k.split(":")[1] for k in keys)
    assert (kinds["outreach"], kinds["next_steps"], kinds["call_slots"], kinds["call_confirmation"]) == (1, 1, 1, 1), kinds


def test_expired_passport_flagged_and_replacement_requested(imported):
    lead, case = "LEAD-LI-009", "CASE-LI-009"                            # Harbor HVAC: MOCK-WK-005's passport expired
    outreach.start_outreach(lead)
    simulator.reply(lead)
    review.decide(review.pending(case)[0]["id"], "approve", REV)
    simulator.send_documents(lead)

    # flagged: the passport fails its validity check and the case cannot move on
    problem = next(p for p in documents.checklist(case)["problems"]
                   if p["worker_id"] == "MOCK-WK-005" and p["type"] == "passport")
    assert problem["status"] == "failed" and "expired" in problem["reason"].lower()
    assert cases.get(case)["state"] == "documents_requested"

    # replacement requested: one email naming the worker and the expired passport
    assert documents.send_request(case)["sent"]
    body = db.q1("SELECT body FROM mail_messages WHERE idempotency_key=?", (f"{lead}:documents_request:1",))["body"]
    assert "Sample Worker Five" in body and "expired" in body

    # a renewed passport passes
    simulator.send_documents(lead, fixed=True)
    assert not [p for p in documents.checklist(case)["problems"]
                if p["worker_id"] == "MOCK-WK-005" and p["type"] == "passport"]
