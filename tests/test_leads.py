"""F1 lead intake: import, de-duplicate, score with reasons, rank."""
import pytest

from app import audit, cases, conversation, db, leads, outreach


@pytest.fixture
def imported(seeded):
    return leads.import_leads()


def test_import_reads_22_profiles_and_keeps_21_leads(imported):
    assert imported == {"imported": 21, "duplicates": 1, "profiles_read": 22}
    assert db.q1("SELECT COUNT(*) AS n FROM leads")["n"] == 21
    assert db.q1("SELECT COUNT(*) AS n FROM cases WHERE state='lead_imported'")["n"] == 21


def test_duplicate_lead_in_import_one_record_and_one_email(imported):
    """Brief test case: duplicate lead in the import -> only one lead record and one email sent."""
    rows = db.q("SELECT * FROM leads WHERE email_norm='hr@example.com'")
    assert len(rows) == 1 and rows[0]["profile_id"] == "MOCK-LI-001"
    skipped = [e for e in audit.entries() if e["action"] == "lead_duplicate_skipped"]
    assert len(skipped) == 1 and "MOCK-LI-020" in skipped[0]["detail"]

    outreach.run_outreach()
    outreach.start_outreach("LEAD-LI-001")                      # a second attempt changes nothing
    mails = db.q("SELECT * FROM mail_messages WHERE lower(to_addr)='hr@example.com'")
    assert len(mails) == 1


def test_reimport_is_idempotent(imported):
    again = leads.import_leads()
    assert again["imported"] == 0 and again["duplicates"] == 22
    assert db.q1("SELECT COUNT(*) AS n FROM leads")["n"] == 21


def test_leads_link_to_seeded_employers_or_get_their_own_client(imported):
    assert leads.get("LEAD-LI-001")["employer_id"] == "MOCK-EMP-001"
    assert leads.get("LEAD-LI-005")["employer_id"] == "MOCK-EMP-005"
    assert leads.get("LEAD-LI-012")["employer_id"] == "CLIENT-MOCK-LI-012"
    assert db.q1("SELECT company FROM employers WHERE id='CLIENT-MOCK-LI-012'")["company"] == "Sample Finance House (fictional)"
    assert cases.get("CASE-LI-001")["lead_id"] == "LEAD-LI-001"


def test_score_has_a_reason_for_every_check(imported):
    lead = next(l for l in leads.ranked_leads() if l["id"] == "LEAD-LI-001")
    assert lead["score"] == 100
    assert {c["check"] for c in lead["score_reasons"]} == set(leads.LEAD_WEIGHTS)
    assert sum(c["points"] for c in lead["score_reasons"]) == lead["score"]
    assert any("Software Engineer" in c["reason"] for c in lead["score_reasons"])


def test_unapproved_roles_earn_no_role_points():
    profile = {"headline": "Recruiter at X", "location": "Dubai, United Arab Emirates",
               "hiring_signal": "Hiring 40 taxi drivers", "posted_days_ago": 5}
    score, checks = leads.score_lead(profile)
    role = next(c for c in checks if c["check"] == "approved_role_in_signal")
    assert role["points"] == 0 and "Taxi Driver" in role["reason"]
    assert score == 20 + 20 + 10 + 15


def test_ranking_is_by_score_then_id(imported):
    ranked = leads.ranked_leads()
    assert [r["rank"] for r in ranked] == list(range(1, 22))
    assert all(a["score"] >= b["score"] for a, b in zip(ranked, ranked[1:]))
    assert ranked[-1]["id"] == "LEAD-LI-019"                   # student, no hiring signal: score 0
    assert ranked[-1]["score"] == 0


def test_status_label_explains_low_priority_skips(imported):
    outreach.run_outreach()
    rows = {r["id"]: r for r in leads.ranked_leads()}
    assert rows["LEAD-LI-015"]["status_label"] == "skipped – low priority (score 20 < 30)"
    assert rows["LEAD-LI-015"]["low_priority"] is True
    assert rows["LEAD-LI-001"]["status_label"] == "first email sent" and rows["LEAD-LI-001"]["low_priority"] is False
    conversation.handle_inbound("LEAD-LI-001", "STOP")
    assert leads.ranked_leads()[0]["status_label"] == "opted out: all outreach stopped"


def test_roles_in_text_handles_plurals():
    approved, unapproved = leads.roles_in_text("Hiring 6 HVAC technicians and 4 electricians, not domestic workers")
    assert approved == ["Electrician", "HVAC Technician"] and unapproved == ["Domestic Worker"]


def test_leads_api_returns_ranked_rows(client):
    from conftest import login
    login(client, "reviewer")
    assert client.post("/api/leads/import").json()["imported"] == 21
    rows = client.get("/api/leads").json()
    assert rows[0]["rank"] == 1 and rows[0]["state"] == "lead_imported" and rows[0]["opted_out"] is False
