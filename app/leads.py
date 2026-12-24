"""F1 Lead intake: import mock LinkedIn profiles, remove duplicates, score and rank leads.

- Duplicates: the key is the normalised email (trimmed, lower-case). leads.email_norm is
  UNIQUE in SQLite, so even a buggy caller cannot store the same person twice. Each skipped
  duplicate is audited with the profile it duplicated.
- Every lead belongs to a client (employer) so that per-client memory works from day one.
  A lead whose email matches a seeded employer's contact gets that employer id; any other
  lead gets a new client record "CLIENT-<profile id>".
- Each lead gets a case ("CASE-LI-001") in state lead_imported.
- Lead score (0-100) is a PRIORITY for outreach, computed in code from the public profile.
  It is NOT the F6 qualification score, which needs facts from the conversation (M4).
  Approved occupations and supported countries are read from rules.json.
"""
from __future__ import annotations

import re
from typing import Any

from . import audit, cases, db, providers, reference_data
from .retry import RetryExhausted, with_retries

# Lead-priority weights (our own design, documented in docs/DECISIONS.md D14). Total 100.
LEAD_WEIGHTS = {
    "approved_role_in_signal": 35,   # hiring signal names a role on the approved list
    "hr_contact": 20,                # the contact works in HR / talent / recruitment
    "supported_country": 20,         # the contact is based in a supported country
    "hiring_signal": 10,             # there is any public hiring signal at all
    "recent_signal": 15,             # posted in the last 14 days (8 points up to 30 days)
}
OUTREACH_MIN_SCORE = 30   # leads below this are "low priority": not emailed unless a reviewer overrides
HR_TITLE = re.compile(r"\b(hr|human resources|talent|recruit\w*|people)\b", re.I)


def normalise_email(email: str) -> str:
    return email.strip().lower()


def lead_id_for(profile_id: str) -> str:
    return "LEAD-" + profile_id.removeprefix("MOCK-")


def roles_in_text(text: str, rules: dict[str, Any] | None = None) -> tuple[list[str], list[str]]:
    """Return (approved roles, unapproved example roles) mentioned in free text, plural-tolerant."""
    rules = rules or reference_data.load_rules()
    low = text.lower()

    def mentioned(role: str) -> bool:
        return re.search(r"\b" + re.escape(role.lower()) + r"s?\b", low) is not None

    approved = [r for r in reference_data.approved_occupations(rules) if mentioned(r)]
    unapproved = [r for r in rules["unapproved_examples"] if mentioned(r)]
    return approved, unapproved


def score_lead(profile: dict[str, Any], rules: dict[str, Any] | None = None) -> tuple[int, list[dict[str, Any]]]:
    """Return (score, checks). Each check: {check, points, max, reason} in plain English."""
    rules = rules or reference_data.load_rules()
    w = LEAD_WEIGHTS
    signal = profile.get("hiring_signal") or ""
    checks = []

    approved, unapproved = roles_in_text(signal, rules)
    if approved:
        checks.append(("approved_role_in_signal", w["approved_role_in_signal"], f"Hiring for approved role(s): {', '.join(approved)}"))
    elif unapproved:
        checks.append(("approved_role_in_signal", 0, f"Hiring signal names only roles not on the approved list: {', '.join(unapproved)}"))
    else:
        checks.append(("approved_role_in_signal", 0, "No approved role mentioned in the hiring signal"))

    is_hr = bool(HR_TITLE.search(profile.get("headline", "")))
    checks.append(("hr_contact", w["hr_contact"] if is_hr else 0,
                   "Contact works in HR or recruitment" if is_hr else "Contact does not appear to work in HR"))

    country = profile.get("location", "").rsplit(",", 1)[-1].strip()
    supported = {c["name"] for c in rules["supported_countries"]}
    in_supported = country in supported
    checks.append(("supported_country", w["supported_country"] if in_supported else 0,
                   f"Based in a supported country ({country})" if in_supported else f"Based outside the supported countries ({country or 'unknown'})"))

    checks.append(("hiring_signal", w["hiring_signal"] if signal else 0,
                   "Has a public hiring signal" if signal else "No public hiring signal"))

    days = profile.get("posted_days_ago")
    if days is not None and days <= 14:
        checks.append(("recent_signal", w["recent_signal"], f"Posted {days} days ago"))
    elif days is not None and days <= 30:
        checks.append(("recent_signal", 8, f"Posted {days} days ago (older than 2 weeks)"))
    else:
        checks.append(("recent_signal", 0, "No recent activity" if days is None else f"Posted {days} days ago (stale)"))

    out = [{"check": name, "points": pts, "max": w[name], "reason": why} for name, pts, why in checks]
    return sum(c["points"] for c in out), out


def _employer_for(profile: dict[str, Any], email_norm: str) -> str:
    """Seeded employer whose contact email matches, else a new client record for this lead."""
    row = db.q1("SELECT id FROM employers WHERE lower(contact_email)=?", (email_norm,))
    if row:
        return row["id"]
    client_id = "CLIENT-" + profile["profile_id"]
    with db.tx() as c:
        c.execute("INSERT OR IGNORE INTO employers(id, company, domain, contact_profile_id, contact_email, created_at) "
                  "VALUES (?, ?, ?, ?, ?, ?)", (client_id, profile["company"], profile.get("company_domain", ""),
                                                profile["profile_id"], email_norm, db.now()))
    return client_id


def import_leads(actor: str = "agent") -> dict[str, Any]:
    """Fetch profiles from the configured LeadSource and store new, de-duplicated leads."""
    try:
        profiles = with_retries(providers.lead_source().fetch_profiles, what="lead_source.fetch")
    except RetryExhausted:
        audit.record(actor, "lead_import_failed")
        return {"imported": 0, "duplicates": 0, "error": "lead source unavailable, try again later"}

    rules = reference_data.load_rules()
    imported, duplicates = [], []
    for p in profiles:
        email_norm = normalise_email(p["email"])
        existing = db.q1("SELECT id, profile_id FROM leads WHERE email_norm=?", (email_norm,))
        if existing:
            duplicates.append(p["profile_id"])
            if existing["profile_id"] != p["profile_id"]:
                audit.record(actor, "lead_duplicate_skipped", case_id=cases.case_id_for(existing["profile_id"]),
                             detail={"profile_id": p["profile_id"], "kept_lead": existing["id"]})
            continue
        score, checks = score_lead(p, rules)
        lead_id = lead_id_for(p["profile_id"])
        employer_id = _employer_for(p, email_norm)
        with db.tx() as c:
            c.execute("INSERT INTO leads(id, profile_id, full_name, company, email, email_norm, employer_id, score, "
                      "score_reasons, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'imported', ?)",
                      (lead_id, p["profile_id"], " ".join(p["full_name"].split()), p["company"], email_norm,
                       email_norm, employer_id, score, db.dumps(checks), db.now()))
            case_id = cases.case_id_for(p["profile_id"])
            cases.create(case_id, lead_id, employer_id)
            audit.record(actor, "lead_imported", case_id=case_id, detail={"lead_id": lead_id, "score": score})
        imported.append(lead_id)
    summary = {"imported": len(imported), "duplicates": len(duplicates), "profiles_read": len(profiles)}
    audit.record(actor, "lead_import_finished", detail=summary)
    return summary


def ranked_leads() -> list[dict[str, Any]]:
    """All leads, best first (score, then id for a stable order), with their case state and opt-out flag."""
    rows = db.q("SELECT l.*, c.id AS case_id, c.state, c.follow_ups_sent, c.flags, "
                "(o.email_norm IS NOT NULL) AS opted_out FROM leads l "
                "LEFT JOIN cases c ON c.lead_id = l.id LEFT JOIN opt_outs o ON o.email_norm = l.email_norm "
                "ORDER BY l.score DESC, l.id")
    for rank, r in enumerate(rows, start=1):
        r["rank"] = rank
        r["score_reasons"] = db.loads(r["score_reasons"], [])
        r["flags"] = db.loads(r["flags"], [])
        r["opted_out"] = bool(r["opted_out"])
        r["low_priority"] = r["score"] < OUTREACH_MIN_SCORE
        r["status_label"] = status_label(r)
    return rows


def status_label(row: dict[str, Any], min_score: int = OUTREACH_MIN_SCORE) -> str:
    """Plain-English status for the Leads page."""
    if row["opted_out"]:
        return "opted out: all outreach stopped"
    if row["state"] == "lead_imported" and row["score"] < min_score:
        return f"skipped – low priority (score {row['score']} < {min_score})"
    return {"lead_imported": "imported, not contacted yet", "outreach_sent": "first email sent",
            "follow_up_1": "follow-up 1 sent", "follow_up_2": "follow-up 2 sent (no more follow-ups)",
            "conversation": "replied: in conversation", "outreach_stopped": "outreach stopped",
            "qualification": "being qualified", "declined": "declined (reasons sent)",
            "human_review": "waiting for the human reviewer", "documents_requested": "approved: documents requested",
            "documents_checked": "documents checked: form in progress",
            "form_filled": "form complete: waiting for the reviewer's sign-off", "form_approved": "form signed off",
            "call_offered": "officer call: slots offered", "officer_call_booked": "officer call booked",
            "call_missed": "officer call missed: new slots coming", "closed_approved": "closed: approved by the officer (SIMULATION)",
            "closed_rejected": "closed: not approved by the officer (SIMULATION)",
            }.get(row["state"], row["state"])


def get(lead_id: str) -> dict[str, Any] | None:
    return db.q1("SELECT * FROM leads WHERE id=?", (lead_id,))
