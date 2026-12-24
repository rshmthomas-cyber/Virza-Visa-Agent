"""F11 Tracking (M6): one timeline per case, built ONLY from the hash-chained audit log.

Each step says when it happened, who did it, what happened in plain English, and where the
evidence is:
  who   code      the agent's deterministic code (rules, checks, templates)
        AI        a language model wrote the text (an email whose recorded source is a model)
        person    a reviewer, admin or the officer (SIMULATION), with their id
        employer  the fictional employer (simulator)
  evidence  a link to the page holding it (mail catcher, review queue, documents, form, officer)
            plus the audit entry id and the first characters of its hash, so any step can be
            checked against the chain (verify) and the CSV export.
Nothing here is stored separately: the timeline is a view of the audit log, so it cannot disagree
with it. Values that are personal stay out (the audit log carries none, see D40).
"""
from __future__ import annotations

import csv
import io
import json
from typing import Any

from . import audit, db

PHASES = [  # (phase, actions or action prefixes)
    ("Discovery", ("lead_imported", "case_created", "lead_override", "lead_duplicate")),
    ("Outreach", ("email_queued:outreach", "email_queued:follow_up", "email_sent:outreach", "email_sent:follow_up",
                  "opt_out", "email_blocked")),
    ("Conversation", ("email_received", "inbound_handled", "questions_answered", "injection", "email_queued:reply",
                      "email_sent:reply", "handover")),
    ("Qualification", ("qualification", "facts")),
    ("Human review", ("review_", "flag")),
    ("Documents", ("document", "employer_sent_documents", "email_queued:documents_request", "email_sent:documents_request",
                   "email_queued:next_steps", "email_sent:next_steps",
                   "documents_requested_by_email", "officer_request_received")),
    ("Form", ("form_",)),
    ("Officer call", ("call_", "slot_", "booking_", "officer_", "email_queued:call", "email_sent:call",
                      "email_queued:case_update", "email_sent:case_update")),
]

TEXT = {
    "lead_imported": "Lead imported from the mock LinkedIn source and scored",
    "case_created": "Case opened",
    "email_queued": "Email written and queued ({kind})",
    "email_sent": "Email delivered to the local mail catcher ({kind})",
    "email_received": "Employer's email received",
    "inbound_handled": "Employer's email checked (opt-out, injection screen, FAQ) and answered",
    "questions_answered": "Questions answered from the verified FAQ",
    "qualification_started": "Qualification started",
    "qualification_scored": "Qualified in code: score {score}/100, {outcome} ({decided_by})",
    "review_queued": "Put in the reviewer queue ({kind})",
    "review_decided": "Reviewer decision: {decision} ({kind})",
    "document_received": "Document received and checked: {type} for {worker}: {status}",
    "document_check_resolved": "A person resolved a document check: {check} -> {result}",
    "document_viewed": "Document file opened (decrypted)",
    "document_injection_flagged": "Instructions found inside a document: ignored and flagged",
    "employer_sent_documents": "Employer sent documents ({files} file(s))",
    "documents_requested_by_email": "Missing or failed items requested by email ({items} item(s))",
    "form_completed": "Visa form completed from verified documents and facts",
    "form_field_confirmed": "Form field confirmed by a reviewer: {field}",
    "form_field_corrected": "Form field corrected by a reviewer: {field}",
    "form_approved": "Whole form signed off (Approve form) by {reviewer}",
    "form_sent_back": "Form sent back for changes",
    "form_viewed": "Form viewed",
    "call_slots_offered": "Officer call: 3 slots offered (Gulf Standard Time)",
    "officer_call_booked": "Officer call booked: {call}",
    "booking_refused": "Booking refused: {why}",
    "officer_outcome": "Officer (SIMULATION) recorded the call: {outcome}",
    "officer_viewed_case": "Officer opened the signed-off case summary",
    "officer_request_received": "What the officer asked for was recorded as received",
    # Audit-log page (UI clarity pass): every other action also gets one plain sentence.
    "login": "Signed in ({role})",
    "login_failed": "Sign-in failed (wrong password)",
    "logout": "Signed out",
    "access_denied": "Refused: this role may not do that ({path})",
    "decision_refused": "Refused: only a reviewer can decide review items ({role} is read-only)",
    "seed": "Sandbox seeded with synthetic employers, workers and FAQ",
    "demo_reset": "Demo data reset; the old audit log was archived ({archived_audit_to})",
    "demo_started": "Guided demo started",
    "demo_step": "Guided demo ran a step: {step}",
    "demo_step_failed": "Guided demo step failed: {step} ({error})",
    "lead_import_finished": "Leads imported: {imported} new, {duplicates} duplicate(s) skipped",
    "lead_import_failed": "Lead import failed",
    "lead_duplicate_skipped": "Duplicate profile skipped ({profile_id})",
    "outreach_skipped_low_score": "Outreach skipped for low-priority leads (score below {min_score})",
    "outreach_override_low_priority": "A person sent outreach to a low-priority lead anyway (override)",
    "email_blocked_opt_out": "Email NOT sent: the employer opted out",
    "email_blocked_on_hold": "Email NOT sent: the case is on hold for a reviewer",
    "opt_out_recorded": "Opt-out recorded: all outreach to this employer stopped",
    "injection_ignored": "Instructions inside the employer's email were ignored",
    "llm_reply_rejected_by_guard": "An AI draft was rejected by the output guard; a safe template was used",
    "output_guard": "Output guard blocked an email",
    "review_edit_rescored": "Reviewer edited the facts; re-scored in code: {score}/100, {outcome}",
    "document_values_viewed": "Extracted document values viewed (decrypted)",
    "slot_offer_refused": "Call slots NOT offered: {why}",
    "audit_exported": "Audit log exported as CSV",
    "audit_verified": "Hash chain checked: {valid}",
}

QUEUE_TEXT = {  # review_queued:<kind>
    "qualification": "Put in the reviewer queue: approve the qualification",
    "form_approval": "Put in the reviewer queue: sign off the whole form",
    "possible_opt_out": "Held for review: the reply may be an opt-out",
    "handover": "Handed to a person: a question the agent could not answer",
    "tough_case": "Tough case for a person",
    "verify_fact": "Held for review: an AI-extracted fact must be verified",
}
FLAG_TEXT = {
    "possible_opt_out": "Case on hold: the reply may be an opt-out",
    "injection_attempt": "Case flagged: someone tried to give the agent instructions",
    "output_guard_blocked": "Case flagged: the output guard blocked an email",
    "email_delivery_failed": "Case flagged: an email could not be delivered",
    "document_injection": "Case flagged: a document contained instructions",
}

EVIDENCE = [  # (action prefix, link template)
    ("email_", "#mail"), ("review_", "#review"), ("document", "#case/{case}/documents"),
    ("employer_sent_documents", "#case/{case}/documents"), ("form_", "#case/{case}/form"),
    ("qualification", "#review"), ("officer_", "#officer"), ("call_", "#officer"), ("booking_", "#tracker/{case}"),
]


def _detail(entry: dict[str, Any]) -> dict[str, Any]:
    try:
        d = json.loads(entry["detail"]) if isinstance(entry["detail"], str) else (entry["detail"] or {})
    except (TypeError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {"value": d}


def _kind(entry: dict[str, Any], d: dict[str, Any]) -> str:
    key = d.get("key") or ""
    return key.split(":")[1] if key.count(":") >= 2 else d.get("kind", "")


def who(entry: dict[str, Any], d: dict[str, Any]) -> str:
    actor, action = entry["actor"], entry["action"]
    if actor.startswith("MOCK-VO"):
        return "person (officer, SIMULATION)"
    if actor.startswith("MOCK-REV"):
        return "person (reviewer)"
    if actor.startswith("MOCK-ADM"):
        return "person (admin)"
    if action in ("email_received", "employer_sent_documents") or (action == "document_received" and actor.startswith("simulator")):
        return "employer (simulated)"
    source = str(d.get("source") or "")
    if action.startswith("email_") and source and not source.startswith(("template", "fallback")):
        return "AI"
    return "code"


def _phase(action: str, kind: str) -> str:
    probe = f"{action}:{kind}" if action.startswith("email_") else action
    for phase, prefixes in PHASES:
        if any(probe.startswith(p) for p in prefixes):
            return phase
    if action.startswith("state:"):
        return "Case state"
    if action.startswith("demo_"):
        return "Guided demo"
    return "Other"


# Not "key steps": views, and the queued half of every queued -> delivered pair. The tracker shows key
# steps by default; "Show every audit entry" shows all (the audit log itself is never filtered).
NOT_KEY = ("form_viewed", "document_viewed", "document_values_viewed", "officer_viewed_case", "email_queued",
           "demo_step", "audit_exported", "audit_verified")
PRETTY = ("type", "kind", "outcome", "decision", "status", "step")


def _what(action: str, d: dict[str, Any], kind: str) -> str:
    if action.startswith("state:"):
        return f"Case moved to '{action.split(':', 1)[1].replace('_', ' ')}'"
    if action.startswith("flag:"):
        flag = action.split(':', 1)[1]
        return FLAG_TEXT.get(flag, f"Case flagged: {flag.replace('_', ' ')}")
    if action.startswith("flag_cleared:"):
        return f"Flag cleared by a person: {action.split(':', 1)[1].replace('_', ' ')}"
    if action.startswith("review_queued:"):
        k = action.split(":", 1)[1]
        return QUEUE_TEXT.get(k, f"Put in the reviewer queue ({k.replace('_', ' ')})")
    template = TEXT.get(action)
    if not template:
        return action.replace("_", " ")
    values = {k: (", ".join(map(str, v)) if isinstance(v, list) else v) for k, v in d.items()}
    values["kind"] = kind or "email"
    for k in PRETTY:                                     # offer_letter -> offer letter, next_steps -> next steps
        if isinstance(values.get(k), str):
            values[k] = values[k].replace("_", " ")
    try:
        return template.format(**values)
    except (KeyError, IndexError, ValueError):
        return template.split(":")[0].split("(")[0].strip()


def describe(entry: dict[str, Any]) -> dict[str, str]:
    """One plain-English sentence and the 'who' for any audit entry (Audit log page, tracker)."""
    d = _detail(entry)
    kind = _kind(entry, d)
    return {"what": _what(entry["action"], d, kind), "who": who(entry, d)}


def _evidence(action: str, case_id: str) -> str:
    for prefix, link in EVIDENCE:
        if action.startswith(prefix):
            return link.format(case=case_id)
    return f"#tracker/{case_id}"


def timeline(case_id: str) -> list[dict[str, Any]]:
    steps = []
    for e in sorted(audit.entries(case_id=case_id, limit=5000), key=lambda r: r["id"]):
        d = _detail(e)
        kind = _kind(e, d)
        steps.append({"id": e["id"], "time": e["ts"], "phase": _phase(e["action"], kind), "who": who(e, d),
                      "actor": e["actor"], "action": e["action"], "what": _what(e["action"], d, kind),
                      "evidence": _evidence(e["action"], case_id), "hash": e["hash"][:12],
                      "key": not e["action"].startswith(NOT_KEY)})
    return steps


def summary(case_id: str) -> dict[str, Any]:
    steps = timeline(case_id)
    phases = []
    for s in steps:
        if s["phase"] not in ("Case state", "Other", "Guided demo") and s["phase"] not in phases:
            phases.append(s["phase"])
    row = db.q1("SELECT c.state, c.flags, l.company, l.id AS lead_id FROM cases c JOIN leads l ON l.id = c.lead_id "
                "WHERE c.id=?", (case_id,))
    return {"case_id": case_id, **(row or {}), "flags": db.loads((row or {}).get("flags"), []),
            "phases_reached": phases, "steps": steps,
            "by_who": {k: sum(1 for s in steps if s["who"].startswith(k)) for k in ("code", "AI", "person", "employer")}}


def export_csv(case_id: str) -> str:
    """This case's audit entries, oldest first, with hashes (check them against the full chain)."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "ts", "actor", "who", "action", "what", "case_id", "detail", "prev_hash", "hash"])
    for e in sorted(audit.entries(case_id=case_id, limit=100000), key=lambda r: r["id"]):
        d = _detail(e)
        writer.writerow([e["id"], e["ts"], e["actor"], who(e, d), e["action"], _what(e["action"], d, _kind(e, d)),
                         e["case_id"], e["detail"], e["prev_hash"], e["hash"]])
    return out.getvalue()
