"""F9 form filling: every value has a source, nothing is guessed, low confidence goes to the reviewer,
corrections are audited, and the form cannot be completed while a required field is open."""
import pytest

from app import audit, cases, db, documents, forms, leads, samples, simulator
from conftest import login
from test_documents import approved_case, upload, worker


@pytest.fixture
def imported(seeded):
    leads.import_leads()


def field(case_id, worker_id, name, user=None):
    view = forms.view(case_id, user or {"id": "MOCK-REV-001", "role": "reviewer"})
    return next(f for f in view["fields"] if f["worker_id"] == worker_id and f["field"] == name)


REVIEWER = {"id": "MOCK-REV-001", "role": "reviewer"}


def test_a_complete_set_fills_every_field_with_its_source(imported):
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    view = forms.view(case_id, REVIEWER)
    w = worker("MOCK-WK-001")
    mine = {f["field"]: f for f in view["fields"] if f["worker_id"] == w["id"]}
    assert mine["passport_number"]["value"] == w["passport_number"]
    assert mine["passport_number"]["source"].endswith("MRZ (check digit verified)") and mine["passport_number"]["confidence"] == 0.99
    assert mine["date_of_birth"]["value"] == w["date_of_birth"]
    assert mine["employer_registration"]["value"] == "EMP-AE-2019-004821"
    assert "read by code from the employer's email" in mine["employer_registration"]["source"]
    assert all(f["status"] == "verified" for f in mine.values() if f["required"])
    assert forms.blockers(case_id) == []


def test_missing_data_leaves_blank_fields_not_guesses(imported):
    case_id = approved_case()                                                 # LEAD-LI-009
    simulator.send_documents("LEAD-LI-009")
    six = {f["field"]: f for f in forms.view(case_id, REVIEWER)["fields"] if f["worker_id"] == "MOCK-WK-006"}
    assert six["photo_attached"]["value"] is None and six["photo_attached"]["status"] == "needs_info"   # no photo sent
    five = {f["field"]: f for f in forms.view(case_id, REVIEWER)["fields"] if f["worker_id"] == "MOCK-WK-005"}
    for name in ("surname", "passport_number", "passport_expiry", "date_of_birth"):                  # expired passport
        assert five[name]["value"] is None and five[name]["status"] == "needs_info", name
        assert "failed its checks" in five[name]["why"]
    # the worker's seed record knows these values; the form must not have used it
    assert worker("MOCK-WK-005")["passport_number"] not in str(forms.view(case_id, REVIEWER))


def test_GATE_every_form_value_comes_from_a_recorded_source(imported):
    """No invented values: each non-blank field equals a value extracted from the named document,
    or a case fact, or a reviewer's audited correction."""
    case_id = approved_case()
    simulator.send_documents("LEAD-LI-009")
    docs = {d["id"]: documents.fields_of(d) for d in documents.current_documents(case_id)}
    facts, _ = documents.verified_facts(case_id)
    fact_values = {str(v) if not isinstance(v, list) else ", ".join(v) for v in facts.values() if v is not None}
    for f in forms.view(case_id, REVIEWER)["fields"]:
        if f["value"] is None:
            assert f["status"] == "needs_info"
            continue
        if f["document"]:
            assert f["value"] in {str(x["value"]) for x in docs[f["document"]].values()}, f
        else:
            assert f["value"] in fact_values, f


def test_needs_info_fields_are_added_to_the_request(imported):
    case_id = approved_case()
    simulator.send_documents("LEAD-LI-009")
    db.conn().execute("UPDATE form_fields SET status='needs_info', value=NULL, note='{\"why\": \"x\", \"ask\": true}' "
                      "WHERE case_id=? AND worker_id='MOCK-WK-007' AND field='monthly_salary'", (case_id,))
    assert any("monthly salary" in line for line in documents.request_items(case_id))


def test_low_confidence_fields_go_to_the_reviewer_and_block_completion(imported):
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    db.conn().execute("UPDATE form_fields SET status='needs_review', confidence=0.6 WHERE case_id=? AND field='position'",
                      (case_id,))
    assert any("Position offered is not confirmed" in b for b in forms.blockers(case_id))
    with pytest.raises(forms.FormError, match="cannot be completed"):
        forms.complete(case_id, "MOCK-REV-001")
    for w in documents.workers(case_id):
        forms.confirm(case_id, w["id"], "position", "MOCK-REV-001")
    assert forms.complete(case_id, "MOCK-REV-001")["state"] == "form_filled"
    assert cases.get(case_id)["state"] == "form_filled"


def test_a_blank_required_field_blocks_completion_and_cannot_be_confirmed(imported):
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    db.conn().execute("UPDATE form_fields SET status='needs_info', value=NULL WHERE case_id=? AND worker_id='MOCK-WK-001' "
                      "AND field='qualification'", (case_id,))
    assert any("Highest qualification is blank" in b for b in forms.blockers(case_id))
    with pytest.raises(forms.FormError, match="blank field cannot be confirmed"):
        forms.confirm(case_id, "MOCK-WK-001", "qualification", "MOCK-REV-001")
    with pytest.raises(forms.FormError, match="cannot be completed"):
        forms.complete(case_id, "MOCK-REV-001")


def test_a_correction_is_audited_without_the_value(imported):
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    with pytest.raises(forms.FormError, match="note"):
        forms.correct(case_id, "MOCK-WK-001", "position", "Senior Software Engineer", "MOCK-REV-001", note="")
    forms.correct(case_id, "MOCK-WK-001", "position", "Senior Software Engineer", "MOCK-REV-001",
                  note="Offer letter page 2")
    f = field(case_id, "MOCK-WK-001", "position")
    assert (f["value"], f["status"], f["confidence"]) == ("Senior Software Engineer", "corrected", 1.0)
    entry = [e for e in audit.entries(case_id=case_id) if e["action"] == "form_field_corrected"][0]
    detail = db.loads(entry["detail"], {}) if isinstance(entry["detail"], str) else entry["detail"]
    assert detail["note"] == "Offer letter page 2" and "Senior Software Engineer" not in str(entry)
    forms.build(case_id)                                                       # a rebuild keeps the correction
    assert field(case_id, "MOCK-WK-001", "position")["value"] == "Senior Software Engineer"


def test_an_ai_extracted_case_fact_is_used_but_needs_review(imported):
    case_id = approved_case("LEAD-LI-001")
    row = db.q1("SELECT id, facts FROM qualifications WHERE case_id=? ORDER BY id DESC", (case_id,))
    data = db.loads(row["facts"], {})
    data["sources"]["start_date"] = {"source": "AI", "confidence": 0.9}
    db.conn().execute("UPDATE qualifications SET facts=? WHERE id=?", (db.dumps(data), row["id"]))
    simulator.send_documents("LEAD-LI-001")
    f = field(case_id, "MOCK-WK-001", "planned_start_date")
    assert f["status"] == "needs_review" and "extracted by AI" in f["source"]


def test_the_form_is_completed_only_after_documents_are_checked(imported):
    case_id = approved_case()
    with pytest.raises(forms.FormError, match="after every document passes"):
        forms.complete(case_id, "MOCK-REV-001")


def test_form_values_are_encrypted_at_rest_and_views_are_audited(imported):
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    raw = str(db.q("SELECT * FROM form_fields WHERE case_id=?", (case_id,)))
    assert worker("MOCK-WK-001")["passport_number"] not in raw
    forms.view(case_id, REVIEWER)
    assert "form_viewed" in [e["action"] for e in audit.entries(case_id=case_id)]
    with pytest.raises(PermissionError):
        forms.view(case_id, {"id": "MOCK-VO-001", "role": "officer"})


def test_form_api(client):
    login(client, "reviewer")
    client.post("/api/leads/import")
    case_id = approved_case("LEAD-LI-001")
    simulator.send_documents("LEAD-LI-001")
    view = client.get(f"/api/cases/{case_id}/form").json()
    assert view["blockers"] == [] and view["fields"]
    r = client.post(f"/api/cases/{case_id}/form/fields", json={"worker_id": "MOCK-WK-001", "field": "position",
                                                               "action": "correct", "value": "Engineer", "note": "page 1"})
    assert r.status_code == 200
    assert client.post(f"/api/cases/{case_id}/form/complete").json()["state"] == "form_filled"
    login(client, "officer")
    assert client.get(f"/api/cases/{case_id}/form").status_code == 403
