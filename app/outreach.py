"""F2 Outreach: personalised emails with AI disclosure, at most two follow-ups, opt-outs honoured.

How an email goes out (the outbox pattern):
  1. queue_email() drafts the email and INSERTs it into `outbox` with an idempotency key
     "<lead_id>:<email_type>:<sequence_number>". The key is UNIQUE, so queuing the same email
     twice (a retry, a double click, a restart) stores it once.
  2. deliver_pending() sends every pending row through the MailTransport, with retries.
     The transport is idempotent on the same key, so a crash after sending but before marking
     the row "sent" re-sends harmlessly: the mail catcher keeps one copy.
  3. Marking the row sent, moving the case state and the audit entry happen in ONE transaction.

Rules enforced in code (not by the LLM), for EVERY outbound email (outreach and replies):
  - the body is built by wrap_body(), which adds the AI disclosure and the opt-out line
  - opt-out is checked when queuing AND right before delivery
  - a case on hold (possible opt-out, flag HOLD_FLAG) gets no automatic email at all
  - the output guard (app/safety.py) runs right before the transport: no guarantees, no legal
    advice, no prices, no other client's data, disclosure present; a violation blocks the email
    and flags the case
  - follow-up sequence numbers above MAX_FOLLOW_UPS raise FollowUpLimitReached, and the database
    has CHECK (follow_ups_sent BETWEEN 0 AND 2), so a third follow-up is impossible
  - on final delivery failure: row marked failed, case flagged for the reviewer, no crash
  - every sent email is stored in that client's memory (F5)

All text is written by app/writer.py (write_email): the LLM writes at most one personalised
opening sentence here, and the writer records who wrote what (source, model, prompt/output hashes,
parts). That provenance is stored with every outbox row and in the email_queued / email_sent
audit entries. Inbound replies are handled in app/conversation.py.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import audit, cases, db, leads, memory, optouts, providers, safety, writer
from .retry import RetryExhausted, with_retries

MAX_FOLLOW_UPS = 2
FOLLOW_UP_AFTER_DAYS = 3
OUTREACH_MIN_SCORE = leads.OUTREACH_MIN_SCORE     # batch outreach skips leads below this priority score
SEND_ATTEMPTS = 3                # transport retries per email (with backoff)
FOLLOW_UP_STATES = ("outreach_sent", "follow_up_1")   # a follow-up is only sent while no reply has come

# The fixed texts live in app/writer.py; re-exported here for existing callers.
AI_DISCLOSURE = writer.AI_DISCLOSURE
OPT_OUT_LINE = writer.OPT_OUT_LINE
SANDBOX_FOOTER = writer.SANDBOX_FOOTER
SUBJECT_PREFIX = writer.SUBJECT_PREFIX
wrap_body = writer.wrap_body


class FollowUpLimitReached(Exception):
    """A third (or later) follow-up was requested."""


def idempotency_key(lead_id: str, email_type: str, sequence_number: int) -> str:
    return f"{lead_id}:{email_type}:{sequence_number}"


# ---------------------------------------------------------------- Drafting (all in app/writer.py)
def compose(lead: dict[str, Any], profile: dict[str, Any], email_type: str, seq: int) -> writer.Draft:
    """Outreach and follow-up emails: written by writer.write_email (the only writer)."""
    return writer.write_email(email_type, lead, seq=seq, profile=profile, case_id=cases.for_lead(lead["id"])["id"])


def _profile_for(lead: dict[str, Any]) -> dict[str, Any]:
    profiles = providers.lead_source().fetch_profiles()
    return next((p for p in profiles if p["profile_id"] == lead["profile_id"]), {})


# ---------------------------------------------------------------- Outbox
def queue_email(lead: dict[str, Any], email_type: str, seq: int, actor: str = "agent") -> int | None:
    """Put one email in the outbox. Returns the outbox id, or None when blocked by an opt-out.
    Queuing an email that is already in the outbox returns the existing id (no duplicate)."""
    if email_type == "follow_up" and not 1 <= seq <= MAX_FOLLOW_UPS:
        raise FollowUpLimitReached(f"follow-up #{seq} refused: at most {MAX_FOLLOW_UPS} follow-ups")
    key = idempotency_key(lead["id"], email_type, seq)
    if _blocked_at_queue(lead, key, actor):
        return None
    existing = db.q1("SELECT id FROM outbox WHERE idempotency_key=?", (key,))
    if existing:
        return existing["id"]
    draft = compose(lead, _profile_for(lead), email_type, seq)
    steps = [{"step": "Lead priority score", "by": "code", "result": f"score {lead['score']} (threshold {OUTREACH_MIN_SCORE})"},
             {"step": "Opt-out and hold check before writing", "by": "code", "result": "may email this address"}]
    return queue_prepared(lead, email_type, seq, draft, actor=actor, steps=steps)


HOLD_FLAG = "possible_opt_out"     # case flag: no automatic emails at all until a reviewer decides


def on_hold(email_norm: str, employer_id: str | None = None) -> bool:
    """D56: a hold pauses ALL outreach to the employer, not just one case: true when any case of a
    lead with this address (or this employer) carries HOLD_FLAG."""
    rows = db.q("SELECT c.flags FROM cases c JOIN leads l ON l.id = c.lead_id WHERE l.email_norm=? OR l.employer_id=?",
                (email_norm, employer_id or "\x00"))
    return any(HOLD_FLAG in db.loads(r["flags"], []) for r in rows)


def _blocked_at_queue(lead: dict[str, Any], key: str, actor: str) -> bool:
    case = cases.for_lead(lead["id"])
    if optouts.is_opted_out(lead["email_norm"]):
        audit.record(actor, "email_blocked_opt_out", case_id=case["id"], detail={"key": key, "stage": "queue"})
        return True
    if on_hold(lead["email_norm"], lead["employer_id"]):
        audit.record(actor, "email_blocked_on_hold", case_id=case["id"], detail={"key": key, "stage": "queue"})
        return True
    return False


def queue_prepared(lead: dict[str, Any], email_type: str, seq: int, draft: writer.Draft,
                   actor: str = "agent", note: dict[str, Any] | None = None,
                   steps: list[dict[str, Any]] | None = None) -> int | None:
    """Put a Draft from writer.write_email in the outbox, with the same idempotency, opt-out and
    hold checks for every kind of email. Its provenance (source, model, prompt/output hashes, parts,
    and the steps so far) is stored with the row and in the audit entry."""
    key = idempotency_key(lead["id"], email_type, seq)
    if _blocked_at_queue(lead, key, actor):
        return None
    case = cases.for_lead(lead["id"])
    with db.tx() as c:
        all_steps = list(steps or []) + draft.steps
        cur = c.execute("INSERT OR IGNORE INTO outbox(idempotency_key, lead_id, employer_id, email_type, "
                        "sequence_number, to_addr, subject, body, created_at, source, model, prompt_sha256, "
                        "output_sha256, parts, steps) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (key, lead["id"], lead["employer_id"], email_type, seq, lead["email_norm"], draft.subject,
                         draft.body, db.now(), draft.source, draft.model, draft.prompt_sha256, draft.output_sha256,
                         db.dumps(draft.parts_dicts()), db.dumps(all_steps)))
        if cur.rowcount:
            audit.record(actor, "email_queued", case_id=case["id"],
                         detail={"key": key, **draft.provenance(), **(note or {})})
        row = c.execute("SELECT id FROM outbox WHERE idempotency_key=?", (key,)).fetchone()
    return row["id"]


def deliver_pending(actor: str = "agent") -> dict[str, int]:
    """Send every pending outbox row. Safe to call any number of times."""
    result = {"sent": 0, "blocked": 0, "failed": 0}
    transport = providers.mail()
    for row in db.q("SELECT * FROM outbox WHERE status='pending' ORDER BY id"):
        case = cases.for_lead(row["lead_id"])
        reason, violations = None, []
        if optouts.is_opted_out(row["to_addr"]):
            reason = "opt_out"
        elif on_hold(row["to_addr"], row["employer_id"]):
            reason = "on_hold"                       # possible opt-out: a reviewer must decide first
        elif row["email_type"] == "follow_up" and case["state"] not in FOLLOW_UP_STATES:
            reason = "lead_replied"                  # a reply arrived after this follow-up was queued
        else:
            violations = safety.check_outbound(row["body"], row["employer_id"], AI_DISCLOSURE)
            if violations:
                reason = "output_guard"
        guard_step = ({"step": "Output guard", "by": "code",
                       "result": "blocked: " + "; ".join(violations) if violations else "passed"}
                      if reason in (None, "output_guard") else
                      {"step": "Delivery check", "by": "code", "result": f"blocked: {reason}"})
        if reason:
            with db.tx() as c:
                c.execute("UPDATE outbox SET status='blocked', last_error=?, steps=? WHERE id=?",
                          (reason, _with_step(row, guard_step), row["id"]))
                audit.record(actor, "email_blocked_" + reason, case_id=case["id"],
                             detail={"key": row["idempotency_key"], "stage": "deliver", "violations": violations})
            if reason == "output_guard":
                cases.add_flag(case["id"], "output_guard_blocked", detail={"violations": violations})
            result["blocked"] += 1
            continue
        try:
            message_id = with_retries(
                lambda: transport.send(to=row["to_addr"], subject=row["subject"], body=row["body"],
                                       idempotency_key=row["idempotency_key"], employer_id=row["employer_id"]),
                attempts=SEND_ATTEMPTS, what="mail.send")
        except RetryExhausted:
            with db.tx() as c:
                c.execute("UPDATE outbox SET status='failed', attempts=attempts+?, last_error='transport unavailable' "
                          "WHERE id=?", (SEND_ATTEMPTS, row["id"]))
            cases.add_flag(case["id"], "email_delivery_failed", detail={"key": row["idempotency_key"]})
            result["failed"] += 1
            continue
        new_state = cases.STATE_AFTER_EMAIL.get((row["email_type"], row["sequence_number"]))   # replies: no change
        with db.tx() as c:
            sent_step = {"step": "Sent", "by": "code", "result": f"delivered to the mail catcher (message {message_id})"}
            c.execute("UPDATE outbox SET status='sent', sent_at=?, attempts=attempts+1, steps=? WHERE id=?",
                      (db.now(), _with_step(row, guard_step, sent_step), row["id"]))
            audit.record(actor, "email_sent", case_id=case["id"],
                         detail={"key": row["idempotency_key"], "to": row["to_addr"], "subject": row["subject"],
                                 "source": row["source"], "model": row["model"],
                                 "prompt_sha256": row["prompt_sha256"], "output_sha256": row["output_sha256"]})
            if new_state and case["state"] != cases.OUTREACH_STOPPED and cases.can_move(case["state"], new_state):
                counter = {"follow_ups_sent": row["sequence_number"]} if row["email_type"] == "follow_up" else {}
                cases.set_state(case["id"], new_state, actor=actor, **counter)
        if row["employer_id"]:                                   # F5: the client's memory keeps every email
            memory.remember(row["employer_id"], case["id"], "agent", row["body"], ref=f"mail-{message_id}")
        result["sent"] += 1
    return result


def _with_step(row: dict[str, Any], *new: dict[str, Any]) -> str:
    return db.dumps(db.loads(row.get("steps"), []) + list(new))


# ---------------------------------------------------------------- Use cases
class LowPriorityLead(Exception):
    """A lead below OUTREACH_MIN_SCORE was contacted without an explicit override."""


def is_low_priority(lead: dict[str, Any]) -> bool:
    return lead["score"] < OUTREACH_MIN_SCORE


def start_outreach(lead_id: str, actor: str = "agent", override: bool = False) -> dict[str, Any]:
    """Send the first email to one lead. Repeating it never sends a second copy.
    A low-priority lead (score below OUTREACH_MIN_SCORE) needs override=True, which is audited."""
    lead = leads.get(lead_id)
    if lead is None:
        raise KeyError(lead_id)
    if is_low_priority(lead):
        if not override:
            raise LowPriorityLead(f"{lead_id} scores {lead['score']} < {OUTREACH_MIN_SCORE}: send needs an explicit override")
        audit.record(actor, "outreach_override_low_priority", case_id=cases.case_id_for(lead["profile_id"]),
                     detail={"score": lead["score"], "min_score": OUTREACH_MIN_SCORE})
    outbox_id = queue_email(lead, "outreach", 0, actor=actor)
    return {"lead_id": lead_id, "queued": outbox_id is not None, **deliver_pending(actor=actor)}


def run_outreach(min_score: int = OUTREACH_MIN_SCORE, actor: str = "agent") -> dict[str, Any]:
    """First email to every imported lead with score >= min_score that has not been contacted yet."""
    queued, skipped = 0, []
    for lead in db.q("SELECT l.* FROM leads l JOIN cases c ON c.lead_id = l.id "
                     "WHERE c.state='lead_imported' ORDER BY l.score DESC, l.id"):
        if lead["score"] < min_score:
            skipped.append(lead["id"])
            continue
        if queue_email(lead, "outreach", 0, actor=actor) is not None:
            queued += 1
    if skipped:
        audit.record(actor, "outreach_skipped_low_score", detail={"min_score": min_score, "leads": skipped})
    return {"queued": queued, "skipped_low_score": len(skipped), **deliver_pending(actor=actor)}


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts)


def run_follow_ups(now: datetime | None = None, actor: str = "agent") -> dict[str, Any]:
    """Queue the next follow-up for every case that has had no reply FOLLOW_UP_AFTER_DAYS after
    the last email. `now` lets the demo and tests simulate time passing."""
    now = now or datetime.now(timezone.utc)
    queued = 0
    for case in db.q("SELECT * FROM cases WHERE state IN (?, ?)", FOLLOW_UP_STATES):
        if case["follow_ups_sent"] >= MAX_FOLLOW_UPS:
            continue
        if HOLD_FLAG in db.loads(case["flags"], []):
            continue                                 # D56: paused until the reviewer decides (queue would block it too)
        last = db.q1("SELECT MAX(sent_at) AS t FROM outbox WHERE lead_id=? AND status='sent'", (case["lead_id"],))
        if not last["t"] or now < _parse(last["t"]) + timedelta(days=FOLLOW_UP_AFTER_DAYS):
            continue
        lead = leads.get(case["lead_id"])
        if queue_email(lead, "follow_up", case["follow_ups_sent"] + 1, actor=actor) is not None:
            queued += 1
    return {"queued": queued, **deliver_pending(actor=actor)}
