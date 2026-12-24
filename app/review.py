"""The human reviewer's queue and decisions (F7). Every decision is made by a person and audited.

Item kinds and the decisions a reviewer can take:
  qualification     approve | reject | edit | confirm_facts
                                              - a paused LangGraph approval (app/workflow.py): the
                                                decision resumes the saved thread, even after a restart.
                                                While any fact is only AI-extracted (verify_facts), Approve
                                                is not offered: confirm or correct those facts first (D39, D54).
  possible_opt_out  resume | confirm_opt_out  - M3 hold: no automatic email until decided
  handover          resolve                   - the agent could not answer; a human replied or will reply
  tough_case        resolve                   - e.g. an injection attempt was ignored; a human looked at it
Only the reviewer role can decide (D51, check_decider; admin sees the queue read-only). A decided item cannot be
decided again, so a double click or a second reviewer cannot resume a workflow twice.
"""
from __future__ import annotations

from typing import Any

from . import audit, cases, db, optouts

DECISIONS = {
    "qualification": {"approve": "approved", "reject": "rejected", "edit": "edited", "confirm_facts": "edited"},  # status; the decision column says which
    "form_approval": {"approve": "approved", "send_back": "rejected"},      # M6 whole-form sign-off
    "possible_opt_out": {"resume": "approved", "confirm_opt_out": "rejected"},
    "handover": {"resolve": "approved"},
    "tough_case": {"resolve": "approved"},
}
EDITABLE_FACTS = ("destination_country", "registration_number", "roles", "workers", "hiring_evidence",
                  "start_date", "prior_visa_refusal")


class ReviewError(ValueError):
    """Unknown item, already decided, or a decision that does not fit the item."""


class NotAllowed(ReviewError):
    """D51: only the reviewer role decides review items. Admin (and officer) are refused, audited."""


DECIDER_ROLE = "reviewer"


def check_decider(actor: str, item_id: str = "", case_id: str = "") -> None:
    """Refuse a signed-in user whose role is not reviewer. Code actors (agent, tests) are not users."""
    user = db.q1("SELECT role FROM users WHERE id=?", (actor,))
    if user is not None and user["role"] != DECIDER_ROLE:
        audit.record(actor, "decision_refused", case_id=case_id,
                     detail={"item": item_id, "role": user["role"], "why": "only a reviewer can decide review items"})
        raise NotAllowed(f"only a reviewer can approve, reject or sign off; {user['role']} is read-only here")


def open_item(case_id: str, kind: str, payload: dict[str, Any], actor: str = "agent", thread_id: str | None = None) -> str:
    with db.tx() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM review_items").fetchone()["n"] + 1
        item_id = f"REV-{n:04d}"
        c.execute("INSERT INTO review_items(id, case_id, kind, payload, created_at, thread_id) VALUES (?, ?, ?, ?, ?, ?)",
                  (item_id, case_id, kind, db.dumps(payload), db.now(), thread_id))
        audit.record(actor, f"review_queued:{kind}", case_id=case_id, detail={"item": item_id})
    return item_id


def _row(r: dict[str, Any]) -> dict[str, Any]:
    r["payload"] = db.loads(r["payload"], {})
    r["decisions"] = available_decisions(r["kind"], r["payload"])
    r["summary"] = summary(r["kind"], r["payload"])
    return r


def summary(kind: str, p: dict[str, Any]) -> str:
    """One plain-English sentence for a review item (the UI shows the JSON only under Technical detail)."""
    if kind == "qualification":
        if p.get("verify_facts"):
            from .qualification import FACT_LABEL
            names = ", ".join(FACT_LABEL.get(f, f) for f in p["verify_facts"])
            if p.get("decided_by") in (None, "verify_fact"):
                return f"Verify the AI-extracted {names} before the rule decides (score {p.get('score')}/100)."
            return (f"Scored {p.get('score')}/100 in code ({str(p.get('outcome')).replace('_', ' ')}), partly on AI-extracted "
                    f"facts: confirm or correct the {names} (amber rows), then approve.")
        return f"Qualified in code with {p.get('score')}/100 ({p.get('outcome')}): approve before any visa work starts."
    if kind == "form_approval":
        return (f"The visa form is complete ({p.get('fields')} fields, {p.get('workers')} worker(s)): "
                "sign it off before anything goes to the officer.")
    if kind == "possible_opt_out":
        return f"Held for review: {str(p.get('why') or 'the reply may be an opt-out').rstrip('.')}. No email goes out until you decide."
    if kind == "handover":
        qs = p.get("questions") or []
        return f"The agent could not answer {len(qs)} question(s) safely; a person should reply." if qs else \
            "The agent handed this conversation to a person."
    if kind == "tough_case":
        return f"Tough case: {str(p.get('reason') or 'needs a person').rstrip('.')}. The instructions were ignored."
    return kind.replace("_", " ").capitalize() + "."


def available_decisions(kind: str, payload: dict[str, Any]) -> list[str]:
    """What a reviewer may do with this item. A qualification waiting for an AI-extracted fact to be
    verified (D39) cannot be approved; once nothing needs verifying, there is nothing to confirm."""
    out = list(DECISIONS.get(kind, {}))
    if kind == "qualification":
        out.remove("approve" if payload.get("verify_facts") else "confirm_facts")
    return out


def get(item_id: str) -> dict[str, Any] | None:
    r = db.q1("SELECT * FROM review_items WHERE id=?", (item_id,))
    return _row(r) if r else None


def pending(case_id: str | None = None) -> list[dict[str, Any]]:
    sql, params = "SELECT * FROM review_items WHERE status='pending'", ()
    if case_id:
        sql, params = sql + " AND case_id=?", (case_id,)
    return [_row(r) for r in db.q(sql + " ORDER BY created_at, id", params)]


def decided(limit: int = 50) -> list[dict[str, Any]]:
    return [_row(r) for r in db.q("SELECT * FROM review_items WHERE status!='pending' ORDER BY decided_at DESC, id DESC "
                                  "LIMIT ?", (limit,))]


def _clean_facts(facts: dict[str, Any] | None) -> dict[str, Any]:
    out = {}
    for k, v in (facts or {}).items():
        if k not in EDITABLE_FACTS:
            raise ReviewError(f"'{k}' cannot be edited")
        if k == "roles" and isinstance(v, str):
            v = [r.strip() for r in v.split(",") if r.strip()]
        if k == "workers" and v not in (None, ""):
            try:
                v = int(v)
            except (TypeError, ValueError):
                raise ReviewError("workers must be a whole number") from None
        if k in ("destination_country", "registration_number") and isinstance(v, str):
            v = v.strip().upper() or None
        out[k] = None if v == "" else v
    return out


def decide(item_id: str, decision: str, actor: str, note: str = "", facts: dict[str, Any] | None = None,
           confirm: list[str] | None = None) -> dict[str, Any]:
    item = get(item_id)
    if item is None:
        raise ReviewError("no such review item")
    if item["status"] != "pending":
        raise ReviewError(f"{item_id} was already decided ({item['decision']} by {item['decided_by']})")
    check_decider(actor, item_id, item["case_id"])
    allowed = DECISIONS.get(item["kind"], {})
    if decision not in allowed:
        raise ReviewError(f"'{decision}' is not a decision for a {item['kind']} item (use {', '.join(allowed)})")
    edited = _clean_facts(facts) if decision == "edit" else {}
    if decision == "edit":
        # Only real changes count as corrections: a field sent back unchanged keeps its source (code or AI),
        # so correcting one fact can never quietly "verify" the others (D54).
        current = item["payload"].get("facts") or {}
        edited = {k: v for k, v in edited.items() if v != current.get(k)}
        if not edited:
            raise ReviewError("an edit needs at least one changed fact")
    to_verify = list(item["payload"].get("verify_facts") or [])
    if to_verify and decision == "approve":
        if item["payload"].get("decided_by") == "verify_fact":
            # D39: the reviewer confirms or corrects the FACT; the rule decides. Approving would override it.
            raise ReviewError(f"verify the AI-extracted {', '.join(to_verify)} first (confirm or correct it); "
                              "a reviewer cannot approve past a hard rule")
        raise ReviewError(f"confirm or correct the AI-extracted {', '.join(to_verify)} first; "
                          "nothing is approved on an unchecked model reading (D54)")
    confirmed: list[str] = []
    if decision == "confirm_facts":
        confirmed = list(confirm or to_verify)
        bad = [k for k in confirmed if k not in to_verify]
        if bad:
            raise ReviewError(f"'{bad[0]}' is not waiting to be verified")
        if not confirmed:
            raise ReviewError("nothing to confirm")

    # Close the item first (as in INERA approvals.close): a second click finds it decided.
    with db.tx() as c:
        cur = c.execute("UPDATE review_items SET status=?, decision=?, decided_by=?, decision_note=?, decided_at=? "
                        "WHERE id=? AND status='pending'", (allowed[decision], decision, actor, note, db.now(), item_id))
        if not cur.rowcount:
            raise ReviewError(f"{item_id} was already decided")
        audit.record(actor, "review_decided", case_id=item["case_id"],
                     detail={"item": item_id, "kind": item["kind"], "decision": decision, "note": note[:300],
                             "edited_facts": sorted(edited), "confirmed_facts": sorted(confirmed)})

    case_id = item["case_id"]
    outcome: dict[str, Any] = {"item_id": item_id, "decision": decision}
    if item["kind"] == "qualification":
        from . import workflow                      # imported here: workflow itself uses open_item()
        run = workflow.resume(case_id, {"decision": decision, "by": actor, "note": note, "facts": edited,
                                        "confirm": confirmed})
        new_item = run.pop("item_id", None)
        outcome.update(run)
        if run["paused_for_review"]:                # an edit was re-scored: a fresh item waits for approval
            outcome["new_item_id"] = new_item
    elif item["kind"] == "form_approval":
        from . import signoff                       # imported here: signoff itself uses open_item()
        outcome.update(signoff.resume(case_id, item["payload"]["round"], {"decision": decision, "by": actor, "note": note}))
    elif item["kind"] == "possible_opt_out":
        if decision == "resume":
            cases.clear_flag(case_id, "possible_opt_out", actor=actor, detail={"item": item_id, "note": note})
        else:
            case = cases.get(case_id)
            lead = db.q1("SELECT email_norm FROM leads WHERE id=?", (case["lead_id"],))
            with db.tx() as c:
                optouts.record(lead["email_norm"], reason="confirmed by reviewer", case_id=case_id, actor=actor)
                c.execute("UPDATE outbox SET status='blocked', last_error='opt_out' WHERE to_addr=? AND status='pending'",
                          (lead["email_norm"],))
                cases.set_state(case_id, cases.OUTREACH_STOPPED, actor=actor, detail={"item": item_id})
    outcome["state"] = cases.get(case_id)["state"]
    return outcome
