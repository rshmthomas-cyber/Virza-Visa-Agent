"""PII tokenisation before LLM calls.

Copied from Attenara app/governance.py (redact_pii) with the Attenara-specific exceptions
removed. Personal data (emails, phone numbers, passport numbers, card and IBAN numbers,
Emirates ID numbers) is replaced by stable tokens such as [EMAIL_1] before text is sent to
the model. The vault (token -> original value) stays on the server and is used to put the
real values back into the model's reply, so the model never sees them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("EMIRATES_ID", re.compile(r"\b784[- ]?\d{4}[- ]?\d{7}[- ]?\d\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    ("PHONE", re.compile(r"(?<!\w)(?:\+|00)\d{1,3}[\s-]?\d{2,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b|\b0\d{1,2}[\s-]?\d{3}[\s-]?\d{4}\b")),
    ("PASSPORT", re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{8,9}\b")),
]


@dataclass
class Redaction:
    text: str
    vault: dict[str, str] = field(default_factory=dict)   # token -> original (never sent to the LLM)
    found: list[str] = field(default_factory=list)        # entity types found


def redact(text: str, vault: dict[str, str] | None = None) -> Redaction:
    vault = dict(vault or {})
    reverse = {v: k for k, v in vault.items()}
    found: list[str] = []
    out = text
    for kind, pattern in PII_PATTERNS:
        def replace(m: re.Match) -> str:
            value = m.group(0)
            if kind == "CARD":
                digits = re.sub(r"\D", "", value)
                if not (13 <= len(digits) <= 19 and _luhn_ok(digits)) or digits.startswith("784"):
                    return value
            if value in reverse:
                return reverse[value]
            n = sum(1 for k in vault if k.startswith(f"[{kind}_")) + 1
            token = f"[{kind}_{n}]"
            vault[token] = value
            reverse[value] = token
            found.append(kind)
            return token
        out = pattern.sub(replace, out)
    return Redaction(out, vault, found)


def restore(text: str, vault: dict[str, str]) -> str:
    """Put the real values back into a model reply."""
    for token, value in vault.items():
        text = text.replace(token, value)
    return text
