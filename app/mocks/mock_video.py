"""MockVideo: the VideoBooking for the sandbox. Returns a placeholder link, never a real meeting.

Booking ids run MOCK-CALL-001, MOCK-CALL-002, ... Booking the same case and slot again returns the
existing booking (safe to retry after a restart); after a no-show the case books a new slot.
The "only after human approval" rule is enforced by the case workflow (M6), not here.
"""
from __future__ import annotations

from typing import Any

from .. import db

LINK_BASE = "https://video.example.test/"   # reserved .test domain: cannot resolve to a real service


class MockVideo:
    name = "mock_video"

    def book_call(self, case_id: str, slot: str) -> dict[str, Any]:
        with db.tx() as c:
            existing = c.execute("SELECT * FROM bookings WHERE kind='video' AND case_id=? AND slot=?",
                                 (case_id, slot)).fetchone()
            if existing:
                return {"booking_id": existing["id"], "link": existing["link"], "slot": existing["slot"]}
            n = c.execute("SELECT COUNT(*) AS n FROM bookings WHERE kind='video'").fetchone()["n"] + 1
            booking_id = f"MOCK-CALL-{n:03d}"
            link = LINK_BASE + booking_id
            c.execute("INSERT INTO bookings(id, kind, case_id, slot, attendee, link, created_at) "
                      "VALUES (?, 'video', ?, ?, 'MOCK-VO-001', ?, ?)", (booking_id, case_id, slot, link, db.now()))
        return {"booking_id": booking_id, "link": link, "slot": slot}
