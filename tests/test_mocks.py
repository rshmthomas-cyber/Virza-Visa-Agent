"""Each mock implements its interface and behaves as the sandbox needs."""
from datetime import date

import pytest

from app import db, providers
from app.interfaces import Calendar, LeadSource, LLMProvider, MailTransport, VectorStore, VideoBooking
from app.mocks.mock_calendar import MockCalendar


def test_each_configured_provider_implements_its_interface():
    assert isinstance(providers.lead_source(), LeadSource)
    assert isinstance(providers.mail(), MailTransport)
    assert isinstance(providers.calendar(), Calendar)
    assert isinstance(providers.video(), VideoBooking)
    assert isinstance(providers.llm(), LLMProvider)
    assert isinstance(providers.vector_store(), VectorStore)


def test_unknown_provider_name_fails_clearly(monkeypatch):
    monkeypatch.setenv("MAIL_TRANSPORT", "smtp_live")
    with pytest.raises(ValueError, match="not registered"):
        providers.mail()


def test_mail_catcher_same_idempotency_key_is_stored_once():
    mail = providers.mail()
    first = mail.send(to="hr@example.com", subject="Hello", body="AI disclosure...", idempotency_key="L1:outreach:0")
    again = mail.send(to="hr@example.com", subject="Hello", body="AI disclosure...", idempotency_key="L1:outreach:0")
    assert first == again
    assert db.q1("SELECT COUNT(*) AS n FROM mail_messages")["n"] == 1
    assert mail.messages()[0]["from_addr"] == "agent@example.test"


def test_mail_catcher_filters_by_employer():
    mail = providers.mail()
    mail.send(to="a@x.example", subject="A", body="a", idempotency_key="k1", employer_id="MOCK-EMP-004")
    mail.receive(from_addr="b@x.example", subject="B", body="b", idempotency_key="k2", employer_id="MOCK-EMP-005")
    assert [m["subject"] for m in mail.messages(employer_id="MOCK-EMP-004")] == ["A"]


def test_calendar_slots_are_fixed_weekdays_and_booked_slots_disappear():
    cal = MockCalendar(today=date(2027, 1, 1))          # a Friday
    slots = cal.free_slots(3)
    assert slots == ["2027-01-04T10:00:00+04:00", "2027-01-04T14:00:00+04:00", "2027-01-05T10:00:00+04:00"]
    cal.book(slots[0], "hr@example.com")
    assert cal.free_slots(1) == [slots[1]]
    with pytest.raises(ValueError):
        cal.book(slots[0], "someone@example.com")


def test_video_booking_returns_placeholder_link_once_per_case():
    video = providers.video()
    first = video.book_call("CASE-1", "2027-01-04T10:00:00+04:00")
    assert first["booking_id"] == "MOCK-CALL-001"
    assert first["link"] == "https://video.example.test/MOCK-CALL-001"
    assert video.book_call("CASE-1", "2027-01-04T10:00:00+04:00") == first      # retry-safe
    assert video.book_call("CASE-2", "2027-01-05T10:00:00+04:00")["booking_id"] == "MOCK-CALL-002"


def test_mock_linkedin_endpoint_serves_the_profiles(client):
    from conftest import login
    login(client, "reviewer")
    body = client.get("/mock/linkedin/profiles").json()
    assert body["count"] == 21 and body["profiles"][0]["profile_id"] == "MOCK-LI-001"
