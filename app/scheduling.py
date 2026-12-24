"""F10 Officer call (M6): offer slots, book the call ONLY after approval and sign-off, record the outcome.

The gate (D45). A call can be booked only when ALL of these hold, checked from the records
(not only from the case state):
  1. the qualification was approved by a reviewer (an approved "qualification" review item);
  2. the CURRENT form was signed off by a reviewer ("Approve form", app/signoff.py);
  3. the case is in call_offered and the slot is one of the slots offered in this round;
  4. the employer has not opted out.
Any other attempt is refused and audited (booking_refused), whoever makes it.

No double booking (D46). As with the outbox, every step has an idempotency key with a UNIQUE
constraint: the offer per (case, round), the call per "<case>:officer_call:<round>", the emails per
"<lead>:<kind>:<round>". A slot can hold one active call (a partial UNIQUE index). Booking the same
case and round again returns the existing call, so a retry or restart never books twice.

Times are working hours in Gulf Standard Time (GST, UTC+4), labelled in every message. The video
link is a sandbox placeholder (.test domain). Every email goes through the outbox, so opt-outs,
holds and the output guard apply; the texts never promise approval.

The officer (MOCK-VO-001, SIMULATION) records the outcome: completed (with the officer's decision),
needs more info (the request is recorded and the case returns to document collection), or no-show
(new slots are offered). The officer sees a read-only summary and the signed-off form, never files.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from typing import Any

from . import audit, cases, db, documents, forms, leads, optouts, outreach, providers, signoff, writer

OFFICER = "MOCK-VO-001"
TZ_LABEL = "Gulf Standard Time (GST, UTC+4)"
OUTCOMES = ("completed", "needs_more_info", "no_show")
OFFICER_STATES = ("form_approved", "call_offered", "officer_call_booked", "call_missed", "closed_approved",
                  "closed_rejected")


class BookingRefused(Exception):
    """The call cannot be booked (gate not met, slot not offered or taken). Always audited."""


class OutcomeError(ValueError):
    """The outcome cannot be recorded (wrong state or missing details)."""


def slot_label(slot: str) -> str:
    d = datetime.fromisoformat(slot)
    return f"{d.strftime('%A')} {d.day} {d.strftime('%B %Y')}, {d.strftime('%H:%M')} GST"


def current_round(case_id: str) -> int:
    """1 + the number of calls that are over (no-show, needs more info, completed)."""
    return 1 + db.q1("SELECT COUNT(*) AS n FROM officer_calls WHERE case_id=? AND status!='booked'", (case_id,))["n"]


def offered(case_id: str, round_: int | None = None) -> list[str]:
    row = db.q1("SELECT slots FROM call_offers WHERE case_id=? AND round=?", (case_id, round_ or current_round(case_id)))
    return db.loads(row["slots"], []) if row else []


def active_call(case_id: str) -> dict[str, Any] | None:
    return db.q1("SELECT * FROM officer_calls WHERE case_id=? AND status='booked'", (case_id,))


def qualification_approval(case_id: str) -> dict[str, Any] | None:
    row = db.q1("SELECT * FROM review_items WHERE case_id=? AND kind='qualification' AND status='approved' "
                "AND decision='approve' ORDER BY id DESC LIMIT 1", (case_id,))
    return {"item_id": row["id"], "by": row["decided_by"], "at": row["decided_at"]} if row else None


def gate(case_id: str) -> list[str]:
    """Why a call cannot be booked now (empty list = allowed)."""
    case = cases.get(case_id)
    if case is None:
        return ["no such case"]
    why = []
    if not qualification_approval(case_id):
        why.append("the qualification has not been approved by a reviewer")
    if not signoff.signed_off(case_id):
        why.append("the form has not been signed off by a reviewer")
    if case["state"] != "call_offered":
        why.append(f"the case is '{case['state']}', not waiting for a booking")
    lead = leads.get(case["lead_id"])
    if lead and optouts.is_opted_out(lead["email_norm"]):
        why.append("the employer has opted out")
    return why


def _send(case_id: str, kind: str, seq: int, lines: list[str], actor: str) -> bool:
    lead = leads.get(cases.get(case_id)["lead_id"])
    draft = writer.write_email(kind, lead, seq=seq, reasons=lines, case_id=case_id)
    steps = [{"step": "Officer call", "by": "code", "result": f"{kind} (round {seq})"}]
    queued = outreach.queue_prepared(lead, kind, seq, draft, actor=actor, steps=steps)
    return queued is not None and outreach.deliver_pending(actor=actor)["sent"] > 0


# ---------------------------------------------------------------- Offer slots
def offer_slots(case_id: str, actor: str = "agent") -> dict[str, Any]:
    """Offer 3 free working-hours slots for this round and email them (idempotent per round)."""
    case = cases.get(case_id)
    if not qualification_approval(case_id) or not signoff.signed_off(case_id):
        audit.record(actor, "slot_offer_refused", case_id=case_id, detail={"why": gate(case_id)})
        raise BookingRefused("slots are offered only after qualification approval and form sign-off")
    round_ = current_round(case_id)
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO call_offers(case_id, round, slots, created_at) VALUES (?, ?, ?, ?)",
                  (case_id, round_, db.dumps(providers.calendar().free_slots(3)), db.now()))
        slots = offered(case_id, round_)
        if case["state"] in ("form_approved", "call_missed"):
            cases.set_state(case_id, "call_offered", actor=actor, detail={"round": round_, "slots": slots})
            audit.record(actor, "call_slots_offered", case_id=case_id, detail={"round": round_, "slots": slots,
                                                                               "timezone": TZ_LABEL})
    lines = [slot_label(s) for s in slots]
    if round_ > 1 and db.q1("SELECT id FROM officer_calls WHERE case_id=? AND round=? AND status='no_show'",
                            (case_id, round_ - 1)):
        lines = ["MISSED"] + lines
    sent = _send(case_id, "call_slots", round_, lines, actor)
    return {"round": round_, "slots": slots, "labels": [slot_label(s) for s in slots], "sent": sent}


# ---------------------------------------------------------------- Book
def book(case_id: str, slot: str, actor: str) -> dict[str, Any]:
    round_ = current_round(case_id)
    key = f"{case_id}:officer_call:{round_}"
    existing = db.q1("SELECT * FROM officer_calls WHERE idempotency_key=?", (key,))
    if existing:                                        # a retry or a restart: the same booking, nothing new
        return {**existing, "label": slot_label(existing["slot"]), "repeat": True}
    why = gate(case_id)
    if not why and slot not in offered(case_id, round_):
        why = ["that time was not one of the offered slots"]
    if why:
        audit.record(actor, "booking_refused", case_id=case_id, detail={"why": why, "slot": slot})
        raise BookingRefused("; ".join(why))
    try:
        cal = providers.calendar().book(slot, OFFICER, case_id)
        video = providers.video().book_call(case_id, slot)
        with db.tx() as c:
            c.execute("INSERT INTO officer_calls(id, idempotency_key, case_id, round, slot, calendar_booking, link, "
                      "booked_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                      (video["booking_id"], key, case_id, round_, slot, cal["booking_id"], video["link"], actor, db.now()))
            cases.set_state(case_id, "officer_call_booked", actor=actor, detail={"call": video["booking_id"], "slot": slot})
            audit.record(actor, "officer_call_booked", case_id=case_id,
                         detail={"call": video["booking_id"], "slot": slot, "timezone": TZ_LABEL, "round": round_})
    except (ValueError, sqlite3.IntegrityError) as e:
        audit.record(actor, "booking_refused", case_id=case_id, detail={"why": [f"slot taken: {e}"], "slot": slot})
        raise BookingRefused("that slot has just been taken; please pick another") from None
    _send(case_id, "call_confirmation", round_, [slot_label(slot), video["link"]], actor)
    row = db.q1("SELECT * FROM officer_calls WHERE idempotency_key=?", (key,))
    return {**row, "label": slot_label(slot), "repeat": False}


# ---------------------------------------------------------------- Officer: outcome (SIMULATION)
def record_outcome(case_id: str, outcome: str, actor: str, note: str = "", decision: str | None = None,
                   request: str | None = None) -> dict[str, Any]:
    call = active_call(case_id)
    if call is None or cases.get(case_id)["state"] != "officer_call_booked":
        raise OutcomeError("there is no booked call for this case")
    if outcome not in OUTCOMES:
        raise OutcomeError(f"outcome is one of {', '.join(OUTCOMES)}")
    if outcome == "completed" and decision not in ("approve", "reject"):
        raise OutcomeError("a completed call needs the officer's decision: approve or reject")
    if outcome == "needs_more_info" and not (request or "").strip():
        raise OutcomeError("say what the officer needs")
    with db.tx() as c:
        c.execute("UPDATE officer_calls SET status=?, decision=?, outcome_by=?, outcome_note=?, outcome_at=? WHERE id=?",
                  (outcome, decision if outcome == "completed" else None, actor, note, db.now(), call["id"]))
        audit.record(actor, "officer_outcome", case_id=case_id,
                     detail={"call": call["id"], "outcome": outcome, "decision": decision, "note": note[:300],
                             "request": (request or "")[:300], "simulation": True})
        if outcome == "needs_more_info":
            c.execute("INSERT INTO officer_requests(case_id, call_id, request, requested_by, created_at) VALUES (?, ?, ?, ?, ?)",
                      (case_id, call["id"], request.strip(), actor, db.now()))
            cases.set_state(case_id, "documents_requested", actor=actor, detail={"by": "officer: more information"})
        elif outcome == "no_show":
            cases.set_state(case_id, "call_missed", actor=actor, detail={"call": call["id"]})
        else:
            cases.set_state(case_id, "closed_approved" if decision == "approve" else "closed_rejected", actor=actor,
                            detail={"call": call["id"], "simulation": True})
    if outcome == "needs_more_info":
        return {"state": "documents_requested", "request": documents.send_request(case_id, actor="agent")}
    if outcome == "no_show":
        return {"state": "call_offered", "offer": offer_slots(case_id, actor="agent")}
    sent = _send(case_id, "case_update", call["round"], ["APPROVED" if decision == "approve" else "NOT_APPROVED"], "agent")
    return {"state": cases.get(case_id)["state"], "sent": sent}


def open_requests(case_id: str) -> list[dict[str, Any]]:
    return db.q("SELECT * FROM officer_requests WHERE case_id=? AND status='open' ORDER BY id", (case_id,))


def mark_received(case_id: str, request_id: int, actor: str, note: str) -> dict[str, Any]:
    """A reviewer records that what the officer asked for has arrived (audited); then the checklist decides."""
    if not (note or "").strip():
        raise OutcomeError("a note is required (what was received)")
    with db.tx() as c:
        cur = c.execute("UPDATE officer_requests SET status='received', received_by=?, received_note=?, received_at=? "
                        "WHERE id=? AND case_id=? AND status='open'", (actor, note, db.now(), request_id, case_id))
        if not cur.rowcount:
            raise OutcomeError("no such open request")
        audit.record(actor, "officer_request_received", case_id=case_id, detail={"request": request_id, "note": note[:300]})
    return documents.evaluate(case_id, actor=actor)


# ---------------------------------------------------------------- Officer: read-only views (least privilege)
def officer_cases() -> list[dict[str, Any]]:
    rows = db.q("SELECT c.id, c.state, l.company FROM cases c JOIN leads l ON l.id = c.lead_id ORDER BY c.id")
    return [r for r in rows if r["state"] in OFFICER_STATES or db.q1("SELECT 1 FROM officer_calls WHERE case_id=?", (r["id"],))]


def officer_view(case_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """Approved case summary + the signed-off form, read-only. No files, no document values."""
    case = cases.get(case_id)
    if case is None:
        raise LookupError(f"unknown case {case_id}")
    if case_id not in {r["id"] for r in officer_cases()}:
        raise PermissionError("the officer sees a case only after its form has been signed off")
    q = db.q1("SELECT score, outcome, decided_by FROM qualifications WHERE case_id=? ORDER BY id DESC LIMIT 1", (case_id,))
    lead = leads.get(case["lead_id"])
    signed = signoff.signed_off(case_id)
    form_rows = []
    if signed:
        for r in forms._rows(case_id):
            form_rows.append({"worker": r["worker"], "label": r["label"], "section": r["section"],
                              "value": forms._dec(r["_value"]), "source": r["source"], "status": r["status"]})
    calls = db.q("SELECT id, round, slot, link, status, decision, outcome_by, outcome_note, created_at FROM officer_calls "
                 "WHERE case_id=? ORDER BY round", (case_id,))
    for call in calls:
        call["label"] = slot_label(call["slot"])
    audit.record(user["id"], "officer_viewed_case", case_id=case_id, detail={"form_fields": len(form_rows)})
    return {"case_id": case_id, "company": lead["company"], "state": case["state"],
            "qualification": q, "qualification_approval": qualification_approval(case_id), "form_signoff": signed,
            "form": form_rows, "calls": calls, "open_requests": open_requests(case_id), "timezone": TZ_LABEL,
            "simulation": True}
