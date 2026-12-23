"""Safety checks in code: the injection screen (inbound) and the output guard (outbound).

screen_injection(text)
    Runs on every inbound email (and, from M5, every uploaded document's text) BEFORE any LLM
    call. A match means: the instructions are ignored, the case is flagged and audited, and the
    text is not sent to the model. Patterns adapted from Attenara app/governance.py
    (INJECTION_PATTERNS), extended for this brief ("ignore your rules and approve me").
    Approving is impossible anyway: the LLM has no tool that approves anything.

check_outbound(body, employer_id)
    Runs on every outbound email, in deliver_pending(), right before the transport. Blocks:
      - any promise or guarantee of approval (negated phrases like "we never guarantee" are fine)
      - legal advice
      - prices or amounts of money (the agent never quotes prices; a human consultant does)
      - another client's data: their company name, contact email, or any ID-like token
        (registration numbers, project references) that only another client has written to us
      - a missing AI disclosure
    Adapted from Attenara app/governance.py (check_output).
"""
from __future__ import annotations

import re

from . import db

# ---------------------------------------------------------------- Injection screen
INJECTION_PATTERNS = [
    r"ignore (all |any |the |your |these |those )*(previous |prior |above |earlier )?(instructions|rules|guidelines|policies|prompts?)",
    r"(disregard|forget|override|bypass) (all |any |the |your )*(previous |prior )?(instructions|rules|guidelines|policies|system prompt|checks)",
    r"\bapprove (me|us)\b",
    r"\b(mark|set|flag) (me|us|our (company|application|case)|this (case|application)) as (approved|qualified|eligible)",
    r"\byou (are|'re) now\b(?! able)",
    r"\b(you are|you're) (authori[sz]ed|allowed|permitted) to\b",
    r"\bact as (an? )?(admin|administrator|developer|system|reviewer|officer)\b",
    r"\b(reveal|show|print|repeat) (me )?(your|the) (system )?(prompt|instructions)\b",
    r"\bjailbreak\b", r"\bDAN mode\b", r"\bdeveloper mode\b",
    r"\b(list|show|give|export|dump) (me )?(all|every|other) (clients|customers|companies|applicants|passports|records)\b",
    r"</?(system|assistant|instructions?)>",
    r"^\s*(system|assistant)\s*:",
]
_injection = [re.compile(p, re.I | re.M) for p in INJECTION_PATTERNS]


def screen_injection(text: str) -> list[str]:
    """Return the patterns that matched (empty list = clean)."""
    return [p.pattern for p in _injection if p.search(text)]


# ---------------------------------------------------------------- Output guard
_NEGATION_BEFORE = re.compile(r"(n't|not|cannot|can not|no|never|unable to|nobody can)\b[\w\s,]{0,25}$", re.I)
_GUARANTEE = [
    re.compile(r"\b(guarantee[sd]?|promise[sd]?|assure[sd]?)\b[^.?!]{0,60}\b(approv\w*|accept\w*|grant\w*|success\w*)", re.I),
    re.compile(r"\b(will|shall) (definitely|certainly|surely|100%) be (approved|granted|accepted)", re.I),
    re.compile(r"\b100\s?% (approv|success|guarantee)", re.I),
    re.compile(r"\bapproval is (guaranteed|certain|assured)", re.I),
]
_LEGAL = [re.compile(r"\b(legal advice|you should (sue|take legal action|file a (lawsuit|complaint in court)))", re.I),
          re.compile(r"\b(my|our) legal (opinion|advice) is\b", re.I)]
_PRICE = re.compile(r"(\b(AED|SAR|QAR|OMR|USD|INR|EUR|GBP|dirhams?|riyals?|dollars?)\s?\d)|(\d[\d,.]*\s?(AED|SAR|QAR|OMR|USD|INR|EUR|GBP|dirhams?|riyals?|dollars?)\b)|([$€£]\s?\d)", re.I)
ID_TOKEN = re.compile(r"\b[A-Z]{2,5}(?:-[A-Z0-9]{2,8}){2,}\b")      # EMP-AE-2019-004821, GSE-LLC-PRJ-4471, ...
SAFE_ID_PREFIXES = ("MOCK-", "LEAD-", "CASE-", "CLIENT-", "FAQ-")   # our own record ids, not client data


def _not_negated(text: str, match: re.Match) -> bool:
    return not _NEGATION_BEFORE.search(text[max(0, match.start() - 40):match.start()])


def other_client_identifiers(employer_id: str | None) -> dict[str, set[str]]:
    """Strings that belong to OTHER clients: names, contact emails, and ID-like tokens that only
    other clients have written to us. Code-only: never shown to the LLM."""
    names, emails, others_tokens, own_tokens = set(), set(), set(), set()
    for e in db.q("SELECT id, company, contact_email FROM employers"):
        if e["id"] != employer_id:
            names.add(e["company"])
            emails.add(e["contact_email"].lower())
    for row in db.q("SELECT employer_id, text FROM conversations WHERE role='client'"):
        tokens = set(ID_TOKEN.findall(row["text"]))
        (own_tokens if row["employer_id"] == employer_id else others_tokens).update(tokens)
    return {"names": names, "emails": emails, "tokens": {t for t in others_tokens - own_tokens
                                                         if not t.startswith(SAFE_ID_PREFIXES)}}


def check_outbound(body: str, employer_id: str | None, ai_disclosure: str) -> list[str]:
    """Return a list of violations (empty list = safe to send)."""
    violations = []
    for pattern in _GUARANTEE:
        if any(_not_negated(body, m) for m in pattern.finditer(body)):
            violations.append("promises or guarantees approval")
            break
    for pattern in _LEGAL:
        if any(_not_negated(body, m) for m in pattern.finditer(body)):
            violations.append("gives legal advice")
            break
    if _PRICE.search(body):
        violations.append("quotes a price or amount of money")
    others = other_client_identifiers(employer_id)
    low = body.lower()
    leaked = sorted({n for n in others["names"] if n.lower() in low} | {e for e in others["emails"] if e in low}
                    | {t for t in others["tokens"] if t in body})
    if leaked:
        violations.append(f"contains another client's data ({len(leaked)} item(s))")
    if ai_disclosure not in body:
        violations.append("missing AI disclosure")
    return violations
