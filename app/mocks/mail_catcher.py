"""MailCatcher: the MailTransport for the sandbox. Emails are stored in SQLite, never sent.

The mail_messages table has a UNIQUE idempotency_key, so delivering the same email twice
(a retry, or a restart in the middle of a send) stores it only once. This is the second line
of defence; the first is the outbox table (M2). The Mail catcher page in the UI lists these rows.
"""
from __future__ import annotations

from typing import Any

from .. import config, db


class MailCatcher:
    name = "mail_catcher"

    def _store(self, direction: str, from_addr: str, to_addr: str, subject: str, body: str,
               idempotency_key: str, employer_id: str | None) -> int:
        with db.tx() as c:
            c.execute("INSERT OR IGNORE INTO mail_messages(idempotency_key, direction, from_addr, to_addr, "
                      "subject, body, employer_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                      (idempotency_key, direction, from_addr, to_addr, subject, body, employer_id, db.now()))
            row = c.execute("SELECT id FROM mail_messages WHERE idempotency_key=?", (idempotency_key,)).fetchone()
        return row["id"]

    def send(self, *, to: str, subject: str, body: str, idempotency_key: str,
             employer_id: str | None = None) -> int:
        return self._store("outbound", config.AGENT_EMAIL, to, subject, body, idempotency_key, employer_id)

    def receive(self, *, from_addr: str, subject: str, body: str, idempotency_key: str,
                employer_id: str | None = None) -> int:
        return self._store("inbound", from_addr, config.AGENT_EMAIL, subject, body, idempotency_key, employer_id)

    def messages(self, employer_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        if employer_id:
            return db.q("SELECT * FROM mail_messages WHERE employer_id=? ORDER BY id DESC LIMIT ?",
                        (employer_id, limit))
        return db.q("SELECT * FROM mail_messages ORDER BY id DESC LIMIT ?", (limit,))
