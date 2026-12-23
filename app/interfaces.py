"""The replaceable interfaces. Every outside system sits behind one of these Protocols.

Code elsewhere depends only on these method signatures, never on a concrete class. The
implementation behind each one is chosen in app/config.py (PROVIDER_DEFAULTS / .env) and
built in app/providers.py. To connect a real system later (for example a CRM lead source or
an SMTP relay), write one new class with the same methods and change one config value.

Sandbox implementations:
    LeadSource    -> MockLinkedIn   (app/mocks/mock_linkedin.py)
    MailTransport -> MailCatcher    (app/mocks/mail_catcher.py)
    Calendar      -> MockCalendar   (app/mocks/mock_calendar.py)
    VideoBooking  -> MockVideo      (app/mocks/mock_video.py)
    LLMProvider   -> GeminiLLM, FakeLLM (app/llm.py)
    VectorStore   -> ChromaStore    (app/vector_store.py)
"""
from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class LeadSource(Protocol):
    name: str

    def fetch_profiles(self) -> list[dict[str, Any]]:
        """Return raw HR-contact profiles. May contain duplicates; lead intake removes them."""
        ...


@runtime_checkable
class MailTransport(Protocol):
    name: str

    def send(self, *, to: str, subject: str, body: str, idempotency_key: str,
             employer_id: str | None = None) -> int:
        """Deliver one email and return its message id. Sending the same idempotency_key twice
        must not deliver a second copy (it returns the first message's id)."""
        ...

    def receive(self, *, from_addr: str, subject: str, body: str, idempotency_key: str,
                employer_id: str | None = None) -> int:
        """Record an inbound email (in the sandbox, written by the employer simulator)."""
        ...

    def messages(self, employer_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        ...


@runtime_checkable
class Calendar(Protocol):
    name: str

    def free_slots(self, count: int = 3) -> list[str]:
        """Return the next `count` free slots as ISO 8601 strings."""
        ...

    def book(self, slot: str, attendee: str, case_id: str | None = None) -> dict[str, Any]:
        ...


@runtime_checkable
class VideoBooking(Protocol):
    name: str

    def book_call(self, case_id: str, slot: str) -> dict[str, Any]:
        """Return {"booking_id": ..., "link": ...}. Booking is allowed only after human approval;
        that rule is enforced by the workflow (M6), not by the transport."""
        ...


@runtime_checkable
class LLMProvider(Protocol):
    name: str
    offline: bool       # True for FakeLLM: callers then use deterministic template text

    def generate(self, system: str, prompt: str) -> str:
        ...

    def generate_json(self, system: str, prompt: str) -> dict[str, Any]:
        ...


@runtime_checkable
class VectorStore(Protocol):
    name: str

    def add_faq(self, items: list[dict[str, Any]]) -> int:
        ...

    def search_faq(self, query: str, k: int = 3) -> list[dict[str, Any]]:
        ...

    def add_client_memory(self, client_id: str, doc_id: str, text: str,
                          metadata: dict[str, Any] | None = None) -> None:
        ...

    def search_client_memory(self, client_id: str, query: str, k: int = 5) -> list[dict[str, Any]]:
        """client_id is mandatory: a missing or blank client_id raises MissingClientIdError."""
        ...

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts with the store's model, without storing them (offline opt-out check)."""
        ...
