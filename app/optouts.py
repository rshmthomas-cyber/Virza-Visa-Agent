"""Opt-outs: detect them in replies, record them, and answer "may we email this address?".

is_opted_out() is called in code before EVERY outbound email (when it is queued AND again
right before it is delivered), so an opt-out that arrives in between still stops the email.
Detection is deliberately conservative on single words: the word STOP must be in capitals or
the reply must start with it, so "we can't stop hiring" is not an opt-out, while phrases
such as "unsubscribe" or "remove me" always are.
"""
from __future__ import annotations

import re

from . import audit, db

_PHRASES = re.compile(
    r"\b(unsubscribe|opt[ -]?out|remove me|take me off|stop (emailing|contacting|sending|writing)|"
    r"(do not|don't|dont) (contact|email|e-mail|write to) (me|us)|no more emails)\b", re.I)
_STOP_FIRST = re.compile(r"^\W*stop\b", re.I)
_STOP_CAPS = re.compile(r"\bSTOP\b")


def is_opt_out_request(text: str) -> bool:
    return bool(_PHRASES.search(text) or _STOP_FIRST.search(text) or _STOP_CAPS.search(text))


def is_opted_out(email: str) -> bool:
    return db.q1("SELECT 1 FROM opt_outs WHERE email_norm=?", (email.strip().lower(),)) is not None


def record(email: str, reason: str, case_id: str = "", actor: str = "agent") -> bool:
    """Store the opt-out (idempotent). Returns True when it is new."""
    email_norm = email.strip().lower()
    with db.tx() as c:
        cur = c.execute("INSERT OR IGNORE INTO opt_outs(email_norm, reason, created_at) VALUES (?, ?, ?)",
                        (email_norm, reason, db.now()))
        if cur.rowcount:
            audit.record(actor, "opt_out_recorded", case_id=case_id, detail={"reason": reason})
    return bool(cur.rowcount)
