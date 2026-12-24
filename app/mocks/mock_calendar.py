"""MockCalendar: the Calendar for the sandbox. Fixed slots, bookings stored in SQLite.

Slots are fixed times (10:00 and 14:00 Gulf Standard Time, UTC+4) on the next weekdays
(Monday to Friday) after `today`, minus any slot already booked. Passing `today` makes the
result deterministic for tests. A slot is booked once; booking it again for the same case returns
the same booking (safe after a restart). M6 uses it for the officer call; employer scheduling
(F4) is a bonus milestone (M8).
"""
from __future__ import annotations

import itertools
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from .. import db

GULF_TIME = timezone(timedelta(hours=4))
SLOT_TIMES = (time(10, 0), time(14, 0))


class MockCalendar:
    name = "mock_calendar"

    def __init__(self, today: date | None = None):
        self._today = today

    def _all_slots(self):
        day = (self._today or datetime.now(GULF_TIME).date()) + timedelta(days=1)
        while True:
            if day.weekday() < 5:
                for t in SLOT_TIMES:
                    yield datetime.combine(day, t, tzinfo=GULF_TIME).isoformat()
            day += timedelta(days=1)

    def free_slots(self, count: int = 3) -> list[str]:
        booked = {r["slot"] for r in db.q("SELECT slot FROM bookings WHERE kind='calendar'")}
        return list(itertools.islice((s for s in self._all_slots() if s not in booked), count))

    def book(self, slot: str, attendee: str, case_id: str | None = None) -> dict[str, Any]:
        existing = db.q1("SELECT * FROM bookings WHERE kind='calendar' AND slot=?", (slot,))
        if existing and case_id and existing["case_id"] == case_id:      # a retry by the same case: same booking
            return {"booking_id": existing["id"], "slot": slot, "attendee": existing["attendee"]}
        if existing:
            raise ValueError(f"Slot {slot} is already booked")
        with db.tx() as c:
            n = c.execute("SELECT COUNT(*) AS n FROM bookings WHERE kind='calendar'").fetchone()["n"] + 1
            booking_id = f"MOCK-CAL-{n:03d}"
            c.execute("INSERT INTO bookings(id, kind, case_id, slot, attendee, created_at) "
                      "VALUES (?, 'calendar', ?, ?, ?, ?)", (booking_id, case_id, slot, attendee, db.now()))
        return {"booking_id": booking_id, "slot": slot, "attendee": attendee}
