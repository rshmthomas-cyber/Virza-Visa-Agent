"""F9 Form filling: the MOCK visa form (data/forms/visa_form.json), one per worker, filled ONLY
from verified documents and verified case facts. Nothing is ever guessed (D43).

For every field the template lists the sources that may fill it:
  passport.<field> / offer_letter.<field> / qualifications.<field> / photo.attached
      a value read from that worker's CURRENT document (app/documents.py), never from a document
      that failed its checks;
  case.<fact>
      a case fact from qualification: read by code or confirmed/corrected by a reviewer. An
      AI-extracted fact is used but always goes to the reviewer.

Each field records its value (encrypted at rest), the source (document id and how it was read,
or which fact), a confidence and a status:
  verified      from a verified source with confidence >= the threshold (documents.json)
  needs_review  low confidence, an AI-extracted fact, or a document still waiting for a person
  needs_info    no source has a value: the field stays BLANK and is asked for
  confirmed     a reviewer confirmed the value as shown
  corrected     a reviewer typed the right value (audited, with a note)
The form can only be marked complete when every required field has a value and is verified,
confirmed or corrected. Then the case moves to form_filled and a whole-form sign-off opens
(app/signoff.py): nothing goes to the officer until a reviewer clicks "Approve form" (D44).
Once the form is complete, fields can no longer be confirmed or corrected; a reviewer who
wants a change sends the form back first.
"""
from __future__ import annotations

import json
from typing import Any

from . import audit, cases, config, crypto, db, documents

TEMPLATE_FILE = config.ROOT / "data" / "forms" / "visa_form.json"
VERIFIED, REVIEW, INFO, CONFIRMED, CORRECTED = "verified", "needs_review", "needs_info", "confirmed", "corrected"
DONE = (VERIFIED, CONFIRMED, CORRECTED)
FACT_CONFIDENCE = {"code": 0.95, "reviewer": 1.0, "reviewer_confirmed": 1.0}


class FormError(ValueError):
    """A field cannot be changed that way, or the form is not ready to be completed."""


def template() -> dict[str, Any]:
    return json.loads(TEMPLATE_FILE.read_text(encoding="utf-8"))


def _enc(value: str | None) -> str | None:
    return crypto.encrypt_bytes(value.encode("utf-8")).decode("ascii") if value is not None else None


def _dec(token: str | None) -> str | None:
    return crypto.decrypt_bytes(token.encode("ascii")).decode("utf-8") if token else None


# ---------------------------------------------------------------- Where a value may come from
def _from_document(source: str, worker_id: str, docs: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    doc_type, name = source.split(".", 1)
    d = next((x for x in docs if x["worker_id"] == worker_id and x["doc_type"] == doc_type), None)
    if d is None:
        return {"why": f"{documents._label(doc_type).lower()} not received", "ask": False}
    if d["status"] == documents.FAIL:
        return {"why": f"{documents._label(doc_type).lower()} failed its checks (a new one is requested)", "ask": False}
    found = documents.fields_of(d).get(name)
    if not found or found.get("value") in (None, ""):
        return {"why": f"not found in the {documents._label(doc_type).lower()}", "ask": True}
    waiting = d["status"] == documents.HUMAN
    low = found["confidence"] < threshold
    return {"value": str(found["value"]), "confidence": found["confidence"], "document": d["id"],
            "source": f"{d['id']} {documents._label(doc_type).lower()}: {found['source']}",
            "status": REVIEW if (waiting or low or found["source"].startswith("AI")) else VERIFIED,
            "why": "document waiting for a person's check" if waiting else
                   f"confidence {found['confidence']} is under {threshold}" if low else
                   "extracted by AI" if found["source"].startswith("AI") else ""}


def _from_fact(source: str, facts: dict[str, Any], sources: dict[str, Any], threshold: float) -> dict[str, Any]:
    name = source.split(".", 1)[1]
    value = facts.get(name)
    if value in (None, "", []):
        return {"why": f"{name.replace('_', ' ')} not provided by the employer", "ask": True}
    meta = sources.get(name) or {"source": "code"}
    how = meta.get("source", "code")
    conf = FACT_CONFIDENCE.get(how, float(meta.get("confidence") or 0.5))
    label = {"code": "read by code from the employer's email", "reviewer": "corrected by a reviewer",
             "reviewer_confirmed": "confirmed by a reviewer"}.get(how, f"extracted by AI (confidence {conf})")
    return {"value": ", ".join(value) if isinstance(value, list) else str(value), "confidence": conf, "document": None,
            "source": f"case fact '{name}': {label}",
            "status": VERIFIED if how in FACT_CONFIDENCE and conf >= threshold else REVIEW,
            "why": "" if how in FACT_CONFIDENCE else "AI-extracted fact: a reviewer must confirm it"}


# ---------------------------------------------------------------- Build (idempotent)
def build(case_id: str) -> None:
    """Refresh every worker's form from the current documents and facts. Reviewer decisions are kept:
    a correction always; a confirmation as long as the value still comes from the same document."""
    if cases.get(case_id)["state"] not in documents.COLLECTING_STATES:
        return                                      # a completed / signed-off form is frozen
    threshold = documents.rules()["review_confidence_below"]
    docs = documents.current_documents(case_id)
    facts, sources = documents.verified_facts(case_id)
    existing = {(r["worker_id"], r["field"]): r for r in db.q("SELECT * FROM form_fields WHERE case_id=?", (case_id,))}
    with db.tx() as c:
        for w in documents.workers(case_id):
            for f in template()["fields"]:
                old = existing.get((w["id"], f["id"]))
                found: dict[str, Any] = {}
                for src in f["sources"]:
                    found = (_from_fact(src, facts, sources, threshold) if src.startswith("case.")
                             else _from_document(src, w["id"], docs, threshold))
                    if "value" in found:
                        break
                if old and old["status"] == CORRECTED:
                    continue
                if old and old["status"] == CONFIRMED and old["source_document"] == found.get("document") \
                        and _dec(old["value"]) == found.get("value"):
                    continue
                status = found.get("status", INFO)
                c.execute("INSERT INTO form_fields(case_id, worker_id, field, value, source_document, confidence, flagged, "
                          "status, source_detail, note, reviewed_by, reviewed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL) "
                          "ON CONFLICT(case_id, worker_id, field) DO UPDATE SET value=excluded.value, "
                          "source_document=excluded.source_document, confidence=excluded.confidence, flagged=excluded.flagged, "
                          "status=excluded.status, source_detail=excluded.source_detail, note=excluded.note, "
                          "reviewed_by=NULL, reviewed_at=NULL",
                          (case_id, w["id"], f["id"], _enc(found.get("value")), found.get("document"),
                           found.get("confidence"), int(status != VERIFIED), status, found.get("source"),
                           json.dumps({"why": found.get("why", ""), "ask": found.get("ask", False)})))


# ---------------------------------------------------------------- Reading the form
def _rows(case_id: str) -> list[dict[str, Any]]:
    labels = {f["id"]: f for f in template()["fields"]}
    names = {w["id"]: w["full_name"] for w in documents.workers(case_id)}
    out = []
    for r in db.q("SELECT * FROM form_fields WHERE case_id=? ORDER BY worker_id, id", (case_id,)):
        spec = labels.get(r["field"])
        if spec is None:
            continue
        note = json.loads(r["note"] or "{}")
        out.append({"worker_id": r["worker_id"], "worker": names.get(r["worker_id"], r["worker_id"]), "field": r["field"],
                    "label": spec["label"], "section": spec["section"], "required": spec["required"],
                    "status": r["status"], "source": r["source_detail"], "document": r["source_document"],
                    "confidence": r["confidence"], "why": note.get("why", ""), "ask": note.get("ask", False),
                    "reviewed_by": r["reviewed_by"], "_value": r["value"]})
    return out


def view(case_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """The form with decrypted values, for the reviewer and admin roles only (audited)."""
    if user["role"] not in documents.STAFF_VIEW_ROLES:
        raise PermissionError("form values can be seen by the reviewer and admin roles only")
    rows = _rows(case_id)
    for r in rows:
        r["value"] = _dec(r.pop("_value"))
    audit.record(user["id"], "form_viewed", case_id=case_id, detail={"fields": len(rows)})
    return {"case_id": case_id, "title": template()["title"], "fields": rows, "blockers": blockers(case_id),
            "state": cases.get(case_id)["state"]}


def needs_info(case_id: str) -> list[dict[str, Any]]:
    """Blank fields the employer can supply (not those waiting for a missing or failed document,
    which the checklist already asks for)."""
    return [{k: v for k, v in r.items() if k != "_value"} for r in _rows(case_id) if r["status"] == INFO and r["ask"]]


def blockers(case_id: str) -> list[str]:
    out = []
    for r in _rows(case_id):
        if r["required"] and (r["_value"] is None or r["status"] not in DONE):
            state = "blank" if r["_value"] is None else "not confirmed"
            out.append(f"{r['worker']}: {r['label']} is {state}" + (f" ({r['why']})" if r["why"] else ""))
    return out


# ---------------------------------------------------------------- Reviewer actions
def _field_row(case_id: str, worker_id: str, field: str) -> dict[str, Any]:
    row = db.q1("SELECT * FROM form_fields WHERE case_id=? AND worker_id=? AND field=?", (case_id, worker_id, field))
    if row is None:
        raise FormError("no such form field")
    return row


def _editable(case_id: str) -> None:
    state = cases.get(case_id)["state"]
    if state not in documents.COLLECTING_STATES:
        raise FormError(f"the form is locked in state '{state}': send it back from the sign-off item to change it")


def confirm(case_id: str, worker_id: str, field: str, actor: str, note: str = "") -> None:
    _editable(case_id)
    row = _field_row(case_id, worker_id, field)
    if row["value"] is None:
        raise FormError("a blank field cannot be confirmed: correct it with a value from a document, or request it")
    with db.tx() as c:
        c.execute("UPDATE form_fields SET status=?, flagged=0, reviewed_by=?, reviewed_at=? WHERE id=?",
                  (CONFIRMED, actor, db.now(), row["id"]))
        audit.record(actor, "form_field_confirmed", case_id=case_id,
                     detail={"worker": worker_id, "field": field, "was": row["status"], "note": note[:300]})


def correct(case_id: str, worker_id: str, field: str, value: str, actor: str, note: str) -> None:
    """A reviewer types the right value. The note (e.g. which document page) is required and audited;
    the value itself stays encrypted and out of the audit log."""
    _editable(case_id)
    row = _field_row(case_id, worker_id, field)
    value = (value or "").strip()
    if not value:
        raise FormError("a correction needs a value")
    if not (note or "").strip():
        raise FormError("a correction needs a note saying where the value comes from")
    with db.tx() as c:
        c.execute("UPDATE form_fields SET value=?, status=?, flagged=0, confidence=1.0, source_document=NULL, "
                  "source_detail=?, reviewed_by=?, reviewed_at=? WHERE id=?",
                  (_enc(value), CORRECTED, f"corrected by reviewer {actor}: {note[:120]}", actor, db.now(), row["id"]))
        audit.record(actor, "form_field_corrected", case_id=case_id,
                     detail={"worker": worker_id, "field": field, "was": row["status"],
                             "had_value": row["value"] is not None, "note": note[:300]})


def complete(case_id: str, actor: str) -> dict[str, Any]:
    case = cases.get(case_id)
    if case["state"] != "documents_checked":
        raise FormError(f"the form is completed after every document passes its checks; the case is '{case['state']}'")
    left = blockers(case_id)
    if left:
        raise FormError("the form cannot be completed yet: " + "; ".join(left[:10]) + (" …" if len(left) > 10 else ""))
    cases.set_state(case_id, "form_filled", actor=actor, detail={"fields": len(_rows(case_id))})
    audit.record(actor, "form_completed", case_id=case_id, detail={"workers": len(documents.workers(case_id))})
    from . import signoff                           # M6: the whole form now waits for a reviewer's sign-off
    started = signoff.start(case_id)
    return {"state": "form_filled", "signoff_item": started["item_id"]}
