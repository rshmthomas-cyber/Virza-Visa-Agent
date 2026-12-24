"""Admin-only "Reset demo data": clear the sandbox and reseed it, so the flow can be rerun.

What it does, in order:
  1. Archives the whole audit log to var/audit_archive/audit_<timestamp>.csv (with hashes, so
     the old chain can still be verified) and records whether that chain was intact.
  2. Deletes every row of demo data (leads, cases, emails, opt-outs, ... and the seeded
     employers and workers) in one transaction. Users and their sessions are kept, so the
     admin stays signed in.
  3. Drops all per-client vector memory (the shared FAQ is re-loaded by the seed).
  4. Starts the new audit chain with a `demo_reset` entry that names the archive, then reseeds.

Only allowed when DEMO_RESET_ENABLED=true (the default in this sandbox) and only for the admin
role; the API also requires the confirmation word RESET. Later milestones add their own data
(e.g. LangGraph checkpoints, encrypted document files) to this list.

One at a time: a reset and every guided-demo action take the same lock (`exclusive()`). A second
click while one is still running is refused at once (Busy -> HTTP 409) instead of wiping the
data under a request that is half-way through an employer reply (the M6 guided-demo 500).
"""
from __future__ import annotations

import shutil
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any

from . import audit, config, db, providers, seed, workflow

CONFIRM_WORD = "RESET"

# Children before parents (foreign keys are on).
DEMO_TABLES = ["officer_requests", "officer_calls", "call_offers", "check_overrides", "form_fields", "documents", "review_items", "qualifications", "conversations", "bookings",
               "outbox", "mail_messages", "opt_outs", "cases", "leads", "workers", "employers", "audit_log"]


class ResetDisabled(Exception):
    pass


class Busy(RuntimeError):
    """A reset or a guided-demo step is already running."""


_busy = threading.Lock()


@contextmanager
def exclusive():
    """Run a reset / guided-demo action alone. Never waits: a second caller gets Busy at once."""
    if not _busy.acquire(blocking=False):
        raise Busy("A reset or guided-demo step is still running. Wait for it to finish, then try again.")
    try:
        yield
    finally:
        _busy.release()


def enabled() -> bool:
    return config.env("DEMO_RESET_ENABLED", "true").strip().lower() == "true"


def reset_demo(actor: str) -> dict[str, Any]:
    with exclusive():
        return reset_unlocked(actor)


def reset_unlocked(actor: str) -> dict[str, Any]:
    """The reset itself. Callers hold `exclusive()` (reset_demo, or the guided demo's start)."""
    if not enabled():
        raise ResetDisabled("Demo reset is disabled (DEMO_RESET_ENABLED is not true)")

    # 1. Archive the old audit chain before it is cleared.
    previous = audit.verify_chain()
    archive_dir = config.data_dir() / "audit_archive"
    archive_dir.mkdir(exist_ok=True)
    archive = archive_dir / f"audit_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.csv"
    archive.write_text(audit.export_csv(), encoding="utf-8")

    # 2. Clear the demo tables in one transaction.
    with db.tx() as c:
        deleted = {t: c.execute(f"DELETE FROM {t}").rowcount for t in DEMO_TABLES}
        c.execute("DELETE FROM sqlite_sequence WHERE name IN ('outbox', 'mail_messages', 'audit_log', "
                  "'conversations', 'qualifications', 'form_fields')")
    documents_dir = config.data_dir() / "documents"          # encrypted uploads (M5)
    if documents_dir.exists():
        shutil.rmtree(documents_dir)

    # 3. Client memory in the vector store.
    collections = providers.vector_store().drop_all_client_memory()
    workflow.clear_checkpoints()                 # paused LangGraph approvals belong to the old cases

    # 4. The new chain starts with the reset itself, then the reseed (which audits itself).
    summary = {"archived_audit_to": archive.name, "previous_chain": previous,
               "rows_deleted": sum(deleted.values()), "client_memory_collections_dropped": collections}
    audit.record(actor, "demo_reset", detail=summary)
    summary["reseeded"] = seed.seed_all()
    return summary
