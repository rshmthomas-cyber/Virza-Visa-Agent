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

The LLM writes at most one personalised opening sentence. In offline mode (FakeLLM), or if the
model fails or the sentence breaks a rule, a deterministic template sentence is used instead.
Inbound replies are handled in app/conversation.py.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from . import audit, cases, db, leads, memory, optouts, providers, reference_data, safety
from .llm import LLMError
from .retry import RetryExhausted, with_retries

MAX_FOLLOW_UPS = 2
FOLLOW_UP_AFTER_DAYS = 3
OUTREACH_MIN_SCORE = leads.OUTREACH_MIN_SCORE     # batch outreach skips leads below this priority score
SEND_ATTEMPTS = 3                # transport retries per email (with backoff)
FOLLOW_UP_STATES = ("outreach_sent", "follow_up_1")   # a follow-up is only sent while no reply has come

AI_DISCLOSURE = ("About this message: it was written and sent by an AI assistant for BVS Global, "
                 "not by a person. A human consultant reviews every qualified enquiry before any visa work starts.")
OPT_OUT_LINE = "Reply STOP or ask to be removed, and all emails from us stop straight away."
SANDBOX_FOOTER = "SANDBOX: synthetic test message delivered to a local mail catcher. Nothing left this machine."
SUBJECT_PREFIX = "[SANDBOX] "


class FollowUpLimitReached(Exception):
    """A third (or later) follow-up was requested."""


def idempotency_key(lead_id: str, email_type: str, sequence_number: int) -> str:
    return f"{lead_id}:{email_type}:{sequence_number}"


# ---------------------------------------------------------------- Drafting
def _roles_phrase(roles: list[str]) -> str:
    plural = [r + "s" for r in roles]
    return plural[0] if len(plural) == 1 else ", ".join(plural[:-1]) + " and " + plural[-1]


def template_opening(lead: dict[str, Any], profile: dict[str, Any]) -> str:
    roles, _ = leads.roles_in_text(profile.get("hiring_signal") or "")
    if roles:
        return f"I noticed that {lead['company']} is hiring {_roles_phrase(roles)}, so I thought a short note might help."
    if profile.get("hiring_signal"):
        return f"I came across a recent hiring update from {lead['company']}."
    return f"I came across your profile at {lead['company']}."


_BANNED_IN_OPENING = ("guarantee", "promise", "100%", "price", "cost", "fee", "$", "aed", "sar", "qar", "omr")


def personal_opening(lead: dict[str, Any], profile: dict[str, Any]) -> tuple[str, str]:
    """Return (sentence, source) where source is 'llm' or 'template'."""
    fallback = template_opening(lead, profile)
    model = providers.llm()
    if model.offline:
        return fallback, "template"
    system = ("You write ONE friendly, professional opening sentence (max 35 words) for a first B2B email "
              "from BVS Global's AI assistant to an HR contact. Mention their company and hiring need if given. "
              "Do not mention prices, do not promise or guarantee anything, do not invent facts. "
              "Return only the sentence.")
    prompt = (f"Company: {lead['company']}\nContact name: {lead['full_name']}\n"
              f"Public hiring signal: {profile.get('hiring_signal') or 'none'}")
    try:
        line = " ".join(model.generate(system, prompt).split())
    except LLMError:
        return fallback, "template"
    if not line or len(line) > 300 or any(b in line.lower() for b in _BANNED_IN_OPENING):
        return fallback, "template"
    return line, "llm"


def _services_paragraph() -> str:
    faq = {f["id"]: f["answer"] for f in reference_data.load_faq()}
    countries = [("the " + c["name"]) if c["name"].startswith("United") else c["name"]
                 for c in reference_data.load_rules()["supported_countries"]]
    country_list = ", ".join(countries[:-1]) + " and " + countries[-1]
    return f"{faq['FAQ-01']} We currently support {country_list}."


def compose(lead: dict[str, Any], profile: dict[str, Any], email_type: str, seq: int) -> tuple[str, str, str]:
    """Return (subject, body, opening_source). The disclosure and opt-out lines are always added here."""
    name = lead["full_name"]
    if email_type == "outreach":
        opening, source = personal_opening(lead, profile)
        subject = f"Work-visa support for {lead['company']}"
        middle = (f"{opening}\n\n{_services_paragraph()}\n\n"
                  "Would a short call be useful? Reply with a convenient time, or with any questions, "
                  "and I will answer or pass you to a human consultant.")
    elif email_type == "follow_up" and seq == 1:
        source = "template"
        subject = f"Following up: work-visa support for {lead['company']}"
        middle = ("I am following up on my earlier email about preparing work-visa applications for your team. "
                  "If it would help, reply with a convenient time for a short call, or with any questions.")
    elif email_type == "follow_up" and seq == 2:
        source = "template"
        subject = f"Last follow-up: work-visa support for {lead['company']}"
        middle = ("This is my last follow-up, and I will not email again unless you reply. "
                  "If work visas become a priority for your team later, just reply to this email.")
    else:
        raise ValueError(f"unknown email {email_type}#{seq}")
    return SUBJECT_PREFIX + subject, wrap_body(name, middle), source


def wrap_body(name: str, middle: str) -> str:
    """Greeting + text + signature + the fixed footer (AI disclosure, opt-out line, sandbox note).
    Every outbound email, outreach or reply, is built with this."""
    return (f"Hello {name},\n\n{middle}\n\nKind regards,\nBVS Global visa team (AI assistant)\n\n"
            f"--\n{AI_DISCLOSURE}\n{OPT_OUT_LINE}\n{SANDBOX_FOOTER}")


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
    subject, body, source = compose(lead, _profile_for(lead), email_type, seq)
    return queue_prepared(lead, email_type, seq, subject, body, actor=actor, note={"opening": source})


HOLD_FLAG = "possible_opt_out"     # case flag: no automatic emails at all until a reviewer decides


def _blocked_at_queue(lead: dict[str, Any], key: str, actor: str) -> bool:
    case = cases.for_lead(lead["id"])
    if optouts.is_opted_out(lead["email_norm"]):
        audit.record(actor, "email_blocked_opt_out", case_id=case["id"], detail={"key": key, "stage": "queue"})
        return True
    if HOLD_FLAG in case["flags"]:
        audit.record(actor, "email_blocked_on_hold", case_id=case["id"], detail={"key": key, "stage": "queue"})
        return True
    return False


def queue_prepared(lead: dict[str, Any], email_type: str, seq: int, subject: str, body: str,
                   actor: str = "agent", note: dict[str, Any] | None = None) -> int | None:
    """Put an already-written email (e.g. a conversation reply) in the outbox, with the same
    idempotency, opt-out and hold checks as outreach."""
    key = idempotency_key(lead["id"], email_type, seq)
    if _blocked_at_queue(lead, key, actor):
        return None
    case = cases.for_lead(lead["id"])
    with db.tx() as c:
        cur = c.execute("INSERT OR IGNORE INTO outbox(idempotency_key, lead_id, employer_id, email_type, "
                        "sequence_number, to_addr, subject, body, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (key, lead["id"], lead["employer_id"], email_type, seq, lead["email_norm"], subject, body, db.now()))
        if cur.rowcount:
            audit.record(actor, "email_queued", case_id=case["id"], detail={"key": key, **(note or {})})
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
        elif HOLD_FLAG in case["flags"]:
            reason = "on_hold"                       # possible opt-out: a reviewer must decide first
        elif row["email_type"] == "follow_up" and case["state"] not in FOLLOW_UP_STATES:
            reason = "lead_replied"                  # a reply arrived after this follow-up was queued
        else:
            violations = safety.check_outbound(row["body"], row["employer_id"], AI_DISCLOSURE)
            if violations:
                reason = "output_guard"
        if reason:
            with db.tx() as c:
                c.execute("UPDATE outbox SET status='blocked', last_error=? WHERE id=?", (reason, row["id"]))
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
            c.execute("UPDATE outbox SET status='sent', sent_at=?, attempts=attempts+1 WHERE id=?", (db.now(), row["id"]))
            audit.record(actor, "email_sent", case_id=case["id"],
                         detail={"key": row["idempotency_key"], "to": row["to_addr"], "subject": row["subject"]})
            if new_state and case["state"] != cases.OUTREACH_STOPPED and cases.can_move(case["state"], new_state):
                counter = {"follow_ups_sent": row["sequence_number"]} if row["email_type"] == "follow_up" else {}
                cases.set_state(case["id"], new_state, actor=actor, **counter)
        if row["employer_id"]:                                   # F5: the client's memory keeps every email
            memory.remember(row["employer_id"], case["id"], "agent", row["body"], ref=f"mail-{message_id}")
        result["sent"] += 1
    return result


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
        last = db.q1("SELECT MAX(sent_at) AS t FROM outbox WHERE lead_id=? AND status='sent'", (case["lead_id"],))
        if not last["t"] or now < _parse(last["t"]) + timedelta(days=FOLLOW_UP_AFTER_DAYS):
            continue
        lead = leads.get(case["lead_id"])
        if queue_email(lead, "follow_up", case["follow_ups_sent"] + 1, actor=actor) is not None:
            queued += 1
    return {"queued": queued, **deliver_pending(actor=actor)}
