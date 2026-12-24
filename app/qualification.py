"""F6 Qualification: decided in deterministic CODE from data/rules/rules.json. No model is involved.

qualify(facts) -> {score, outcome, decided_by, checks, reasons, ...}

Score (BVS suggested split, total 100; weights read from rules.json):
  hiring_need 20 · number_of_workers 15 · destination_country 20 · eligibility_occupation 20 ·
  eligibility_registration 15 · timeline 10. A fact that is not known earns 0 points and its
  reason says "not provided".

Decision order (BUILD_BRIEF section 6, docs/DECISIONS.md D12, D35 and D39):
  1. HARD DECLINE whatever the score: unsupported destination country; invalid registration
     number; ALL requested roles unapproved (D12). A hard decline fires only on a VERIFIED fact:
     read by code, or confirmed / corrected by a reviewer. When the deciding fact was only
     AI-extracted, the outcome is human review with decided_by "verify_fact": a reviewer must
     confirm or correct that fact, then qualification runs again and the rule decides (D39).
  2. ESCALATE to the human reviewer whatever the score: prior visa refusal; more than 50
     workers; planned start date under 30 days away; SOME requested roles unapproved (D12,
     tough case, the unapproved roles are listed).
  3. Otherwise by score: >= 70 qualified (still reviewed by a human before visa work starts);
     40-69 human reviewer; < 40 declined with reasons.
  Whenever the case goes to a person, every fact that is still only AI-extracted is listed in
  verify_facts: the reviewer confirms or corrects it before Approve is possible (D54).
Every outcome keeps the score, each check's points and result, and plain-English reasons.

`facts` (what we know about the employer; each may be None when not provided):
  destination_country "AE" · registration_number "EMP-AE-2019-004821" · roles ["Electrician", ...]
  workers 12 · hiring_evidence "offer_letter" | "approved_headcount" · start_date "2027-02-20"
  prior_visa_refusal True/False
`sources` (optional, from app/facts.py): field -> {"source": "code" | "AI" | "reviewer" | "reviewer_confirmed"}.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from . import reference_data

DECLINED, HUMAN_REVIEW, QUALIFIED = "declined", "human_review", "qualified"
VERIFY_FACT = "verify_fact"
# Which fact each hard-decline rule rests on, and which sources count as verified (D39).
HARD_RULE_FACT = {"unsupported_destination_country": "destination_country",
                  "invalid_registration_number": "registration_number",
                  "all_roles_unapproved": "roles"}
VERIFIED_SOURCES = {"code", "reviewer", "reviewer_confirmed"}
# Which fact each scored check rests on (for score-based declines, D39).
CHECK_FACT = {"hiring_need": "hiring_evidence", "number_of_workers": "workers", "destination_country": "destination_country",
              "eligibility_occupation": "roles", "eligibility_registration": "registration_number", "timeline": "start_date"}
FACT_LABEL = {"destination_country": "destination country", "registration_number": "registration number",
              "roles": "roles", "hiring_evidence": "hiring evidence", "workers": "number of workers",
              "start_date": "planned start date", "prior_visa_refusal": "prior visa refusal"}
AI_CHECKED_FACTS = ("destination_country", "registration_number", "roles", "workers", "hiring_evidence", "start_date",
                    "prior_visa_refusal")


def is_verified(field: str, sources: dict[str, Any] | None) -> bool:
    """A fact is verified unless its recorded source says otherwise (e.g. "AI").
    Facts passed without sources come from code callers (tests, seed) and count as verified."""
    src = ((sources or {}).get(field) or {}).get("source")
    return src is None or src in VERIFIED_SOURCES
EVIDENCE = {"offer_letter": "an offer letter", "approved_headcount": "an approved headcount"}
OTHER_COUNTRY_NAMES = {"IN": "India", "KW": "Kuwait", "BH": "Bahrain", "EG": "Egypt", "PK": "Pakistan"}


def country_label(code: str, rules: dict[str, Any]) -> str:
    return reference_data.country_name(code, rules) or OTHER_COUNTRY_NAMES.get(code, code)


def band(score: int, rules: dict[str, Any] | None = None) -> str:
    """Score band only (step 3): >= 70 qualified, 40-69 human review, < 40 declined."""
    bands = (rules or reference_data.load_rules())["outcome_bands"]
    if score >= bands["qualifies_min"]:
        return QUALIFIED
    if score >= bands["review_min"]:
        return HUMAN_REVIEW
    return DECLINED


def days_until(start_date: str | None, today: date) -> int | None:
    if not start_date:
        return None
    return (date.fromisoformat(start_date) - today).days


def _check(name: str, points: int, maximum: int, result: str, reason: str) -> dict[str, Any]:
    return {"check": name, "points": points, "max": maximum, "result": result, "reason": reason}


def score_checks(facts: dict[str, Any], rules: dict[str, Any], today: date) -> list[dict[str, Any]]:
    w = rules["score_weights"]
    approved = set(reference_data.approved_occupations(rules))
    supported = set(reference_data.supported_country_codes(rules))
    checks = []

    ev = facts.get("hiring_evidence")
    checks.append(_check("hiring_need", w["hiring_need"] if ev in EVIDENCE else 0, w["hiring_need"],
                         "pass" if ev in EVIDENCE else "not provided" if not ev else "fail",
                         f"Hiring need confirmed by {EVIDENCE[ev]}." if ev in EVIDENCE else
                         "Hiring need not provided (no offer letter or approved headcount)." if not ev else
                         f"Hiring need not confirmed ({ev})."))

    n, lo, hi = facts.get("workers"), rules["batch"]["min_workers"], rules["batch"]["max_workers"]
    ok = n is not None and lo <= n <= hi
    checks.append(_check("number_of_workers", w["number_of_workers"] if ok else 0, w["number_of_workers"],
                         "pass" if ok else "not provided" if n is None else "fail",
                         f"{n} workers in one batch (allowed {lo} to {hi})." if ok else
                         "Number of workers not provided." if n is None else
                         f"{n} workers is outside {lo} to {hi} in one batch."))

    cc = facts.get("destination_country")
    ok = cc in supported
    checks.append(_check("destination_country", w["destination_country"] if ok else 0, w["destination_country"],
                         "pass" if ok else "not provided" if not cc else "fail",
                         f"{country_label(cc, rules)} is a supported destination." if ok else
                         "Destination country not provided." if not cc else
                         f"{country_label(cc, rules)} is not a supported destination."))

    roles = list(facts.get("roles") or [])
    unapproved = [r for r in roles if r not in approved]
    ok = bool(roles) and not unapproved
    checks.append(_check("eligibility_occupation", w["eligibility_occupation"] if ok else 0, w["eligibility_occupation"],
                         "pass" if ok else "not provided" if not roles else "fail",
                         f"All requested roles are approved ({', '.join(roles)})." if ok else
                         "Roles not provided." if not roles else
                         f"Not on the approved occupation list: {', '.join(unapproved)}."))

    reg = facts.get("registration_number")
    ok = bool(reg) and re.match(reference_data.registration_pattern(rules), reg) is not None
    checks.append(_check("eligibility_registration", w["eligibility_registration"] if ok else 0,
                         w["eligibility_registration"], "pass" if ok else "not provided" if not reg else "fail",
                         f"Registration number {reg} has the required format." if ok else
                         "Registration number not provided." if not reg else
                         f"Registration number {reg} does not match {rules['registration_number']['pattern']}."))

    days, need = days_until(facts.get("start_date"), today), rules["timeline"]["min_days_to_start"]
    ok = days is not None and days >= need
    checks.append(_check("timeline", w["timeline"] if ok else 0, w["timeline"],
                         "pass" if ok else "not provided" if days is None else "fail",
                         f"Planned start in {days} days (at least {need})." if ok else
                         "Planned start date not provided." if days is None else
                         f"Planned start in {days} days, under {need}."))
    return checks


def qualify(facts: dict[str, Any], today: date | None = None, rules: dict[str, Any] | None = None,
            sources: dict[str, Any] | None = None) -> dict[str, Any]:
    rules = rules or reference_data.load_rules()
    today = today or date.today()
    checks = score_checks(facts, rules, today)
    by = {c["check"]: c for c in checks}
    score = sum(c["points"] for c in checks)
    approved = set(reference_data.approved_occupations(rules))
    roles = list(facts.get("roles") or [])
    unapproved = [r for r in roles if r not in approved]

    # 1. Hard declines (only on facts we know: an unknown fact is "not provided", never a decline)
    hard = []
    if by["destination_country"]["result"] == "fail":
        hard.append("unsupported_destination_country")
    if by["eligibility_registration"]["result"] == "fail":
        hard.append("invalid_registration_number")
    if roles and len(unapproved) == len(roles):
        hard.append("all_roles_unapproved")                                   # D12

    # 2. Escalations
    escalate = []
    if facts.get("prior_visa_refusal") is True:
        escalate.append("prior_visa_refusal")
    if facts.get("workers") is not None and facts["workers"] > rules["batch"]["max_workers"]:
        escalate.append("more_than_50_workers")
    days = days_until(facts.get("start_date"), today)
    if days is not None and days < rules["timeline"]["min_days_to_start"]:
        escalate.append("start_date_under_30_days")
    if unapproved and len(unapproved) < len(roles):
        escalate.append("some_roles_unapproved")                              # D12 tough case

    explain = {
        "unsupported_destination_country": by["destination_country"]["reason"],
        "invalid_registration_number": by["eligibility_registration"]["reason"],
        "all_roles_unapproved": f"None of the requested roles is on the approved occupation list ({', '.join(unapproved)}).",
        "prior_visa_refusal": "A worker had a visa refused before: a human reviewer must look at this case.",
        "more_than_50_workers": f"{facts.get('workers')} workers is more than 50 in one batch: a human reviewer must look at this case.",
        "start_date_under_30_days": f"The planned start is in {days} days, under 30: a human reviewer must look at this case.",
        "some_roles_unapproved": f"Some requested roles are not on the approved list ({', '.join(unapproved)}): "
                                 "a human reviewer decides (tough case).",
    }
    # D39: a hard rule may only fire on a verified fact. If every triggered rule rests on an
    # AI-extracted fact, a reviewer must confirm or correct that FACT first; the rule then decides.
    verify = [h for h in hard if not is_verified(HARD_RULE_FACT[h], sources)]
    hard = [h for h in hard if h not in verify]
    verify_facts = [HARD_RULE_FACT[h] for h in verify]
    if hard:
        outcome, decided_by, lead = DECLINED, "hard_decline", [explain[h] for h in hard]
    elif verify:
        outcome, decided_by = HUMAN_REVIEW, VERIFY_FACT
        lead = [f"{explain[h]} The {FACT_LABEL[HARD_RULE_FACT[h]]} was extracted by AI: a reviewer must confirm or "
                "correct it before the rule can decide." for h in verify]
    elif escalate:
        outcome, decided_by, lead = HUMAN_REVIEW, "escalation", [explain[e] for e in escalate]
    else:
        outcome, decided_by = band(score, rules), "score"
        # D39 also for a score decline: a check that FAILED (cost points) on an AI-extracted fact must be
        # verified by a reviewer before the case is declined. Unknown facts earn 0 but are not AI.
        if outcome == DECLINED:
            verify_facts = [CHECK_FACT[c["check"]] for c in checks
                            if c["result"] == "fail" and not is_verified(CHECK_FACT[c["check"]], sources)]
        if outcome == DECLINED and verify_facts:
            outcome, decided_by = HUMAN_REVIEW, VERIFY_FACT
            lead = [f"Score {score}/100 is under 40, but it rests on AI-extracted facts ("
                    f"{', '.join(FACT_LABEL[f] for f in verify_facts)}): a reviewer must confirm or correct them "
                    "before the case can be declined."]
        else:
            lead = [{QUALIFIED: f"Score {score}/100 is 70 or more: qualifies, subject to human review.",
                 HUMAN_REVIEW: f"Score {score}/100 is between 40 and 69: a human reviewer decides.",
                 DECLINED: f"Score {score}/100 is under 40: declined."}[outcome]]

    # D54: nothing is approved on an unchecked model reading. Whatever the route to a person, every fact
    # that is still only AI-extracted must be confirmed or corrected by the reviewer before Approve.
    # (A D39 "verify_fact" item keeps only the deciding fact: once the rule has run, the next item lists the rest.)
    if outcome != DECLINED and decided_by != VERIFY_FACT:
        verify_facts = [f for f in AI_CHECKED_FACTS if facts.get(f) is not None and not is_verified(f, sources)]
        if verify_facts:
            lead = lead + [f"Before approving, a reviewer must confirm or correct the AI-extracted "
                           f"{', '.join(FACT_LABEL[f] for f in verify_facts)}."]

    return {"score": score, "outcome": outcome, "decided_by": decided_by, "hard_decline": hard,
            "verify_facts": verify_facts, "escalations": escalate, "unapproved_roles": unapproved, "checks": checks,
            "reasons": lead + [c["reason"] for c in checks], "needs_human": outcome != DECLINED}
