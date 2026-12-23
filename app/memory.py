"""F5 memory: every email and conversation turn, stored and retrieved PER CLIENT.

Each message is written twice:
  - SQLite `conversations` (employer_id, case_id, role, text): the exact record, for the UI and audit.
  - Chroma, in that client's own collection (vector_store.add_client_memory), for semantic recall.
Recall always goes through vector_store.search_client_memory(client_id, ...), which refuses a
missing client_id and only ever opens that client's collection. There is no cross-client query.
"""
from __future__ import annotations

from typing import Any

from . import db, providers


def remember(employer_id: str, case_id: str, role: str, text: str, ref: str) -> None:
    """Store one message. `ref` is a stable id (e.g. "mail-12"), so storing it twice is harmless."""
    with db.tx() as c:
        exists = c.execute("SELECT 1 FROM conversations WHERE employer_id=? AND case_id=? AND role=? AND text=?",
                           (employer_id, case_id, role, text)).fetchone()
        if not exists:
            c.execute("INSERT INTO conversations(employer_id, case_id, role, text, created_at) VALUES (?, ?, ?, ?, ?)",
                      (employer_id, case_id, role, text, db.now()))
    providers.vector_store().add_client_memory(employer_id, ref, text, metadata={"role": role, "case_id": case_id})


def recall(employer_id: str, query: str, k: int = 3) -> list[dict[str, Any]]:
    """The k most relevant earlier messages of THIS client only."""
    return providers.vector_store().search_client_memory(employer_id, query, k=k)


def thread(employer_id: str) -> list[dict[str, Any]]:
    """The client's conversation in order (for the UI)."""
    return db.q("SELECT role, text, created_at FROM conversations WHERE employer_id=? ORDER BY id", (employer_id,))
