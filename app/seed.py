"""Seeds the sandbox: demo users, client employers, their workers, and the FAQ in the vector DB.

Run with `python -m app.seed` (run.ps1 / run.sh do this on every start). Safe to run again:
nothing is duplicated (INSERT OR IGNORE / upsert). The source files are:
    data/seed/users.json             demo logins (passwords come from .env, stored hashed)
    data/seed/employers.json         client employers incl. the edge-case personas
    data/seed/workers.json           synthetic workers (one expired passport, one missing photo)
    data/seed/linkedin_profiles.json read live by MockLinkedIn, not copied here (lead intake is M2)
    data/faq/starter_faq.json        the 15 BVS FAQs -> Chroma collection faq_shared
"""
from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any

from . import audit, auth, config, db, providers, reference_data

log = logging.getLogger("visa_agent.seed")


def _read(name: str, key: str) -> list[dict[str, Any]]:
    return json.loads((config.SEED_DIR / name).read_text(encoding="utf-8"))[key]


def seed_users() -> int:
    added = 0
    for u in _read("users.json", "users"):
        password = config.env(u["password_env"])
        if not password:
            raise RuntimeError(f"{u['password_env']} is not set in .env (see .env.example)")
        existing = db.q1("SELECT password_hash FROM users WHERE id=?", (u["id"],))
        if existing and auth.verify_password(password, existing["password_hash"]):
            continue
        with db.tx() as c:
            c.execute("INSERT INTO users(id, username, display_name, role, password_hash, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                      "username=excluded.username, display_name=excluded.display_name, role=excluded.role, "
                      "password_hash=excluded.password_hash",
                      (u["id"], u["username"], u["display_name"], u["role"], auth.hash_password(password), db.now()))
        added += 1
    return added


def seed_employers() -> int:
    added = 0
    for e in _read("employers.json", "employers"):
        with db.tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO employers(id, company, domain, contact_profile_id, contact_email, "
                            "created_at) VALUES (?, ?, ?, ?, ?, ?)",
                            (e["employer_id"], e["company"], e["domain"], e["contact_profile_id"],
                             e["contact_email"], db.now()))
            added += cur.rowcount
    return added


def seed_workers(today: date | None = None) -> int:
    today = today or date.today()
    added = 0
    for w in _read("workers.json", "workers"):
        expiry = (today + timedelta(days=w["expiry_in_days"])).isoformat()
        with db.tx() as c:
            cur = c.execute("INSERT OR IGNORE INTO workers(id, employer_id, full_name, nationality, occupation, "
                            "passport_number, date_of_birth, passport_expiry, documents_provided, created_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (w["worker_id"], w["employer_id"], w["full_name"], w["nationality"], w["occupation"],
                             w["passport_number"], w["date_of_birth"], expiry, db.dumps(w["documents_provided"]),
                             db.now()))
            added += cur.rowcount
    return added


def seed_faq() -> int:
    """Upsert the FAQ into the shared collection. Returns the collection size."""
    return providers.vector_store().add_faq(reference_data.load_faq(), reference_data.load_faq_paraphrases())


def seed_all() -> dict[str, int]:
    summary = {"users_added": seed_users(), "employers_added": seed_employers(),
               "workers_added": seed_workers(), "faq_in_vector_db": seed_faq()}
    audit.record(actor="system", action="seed", detail=summary)
    return summary


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    result = seed_all()
    print("Seed complete:", result, "| embedding:", providers.vector_store().embedding_name)
