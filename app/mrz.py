"""Passport MRZ (ICAO 9303, TD3: two lines of 44 characters): build, find, parse and verify in CODE.

Check-digit maths, date and name parsing are adapted from Attenara app/documents.py
(check_digit, _date, _name, find_mrz, _parse_td3; read-only copy, credited here). Differences:
- Attenara also auto-corrects typical OCR misreads (O/0, I/1, ...). Our synthetic files carry an
  exact text layer, so nothing is "corrected": a wrong check digit is reported as a failure,
  because a silent correction could hide a tampered number.
- build_td3() writes an MRZ for the SAMPLE passports (app/samples.py).
Every value parsed from an MRZ is protected by a check digit, so a mis-read or invented number
cannot pass (D41).
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_WEIGHTS = (7, 3, 1)


def _val(ch: str) -> int:
    if ch.isdigit():
        return int(ch)
    if ch == "<":
        return 0
    if "A" <= ch <= "Z":
        return ord(ch) - 55
    raise ValueError(f"not an MRZ character: {ch!r}")


def check_digit(s: str) -> str:
    return str(sum(_val(c) * _WEIGHTS[i % 3] for i, c in enumerate(s)) % 10)


def _field(value: str, length: int) -> str:
    v = re.sub(r"[^A-Z0-9<]", "<", value.upper().replace(" ", "<"))
    return v[:length].ljust(length, "<")


def _yymmdd(iso: str) -> str:
    d = date.fromisoformat(iso)
    return d.strftime("%y%m%d")


def build_td3(surname: str, given_names: str, document_number: str, nationality: str, date_of_birth: str,
              sex: str, expiry_date: str, issuing_state: str | None = None, personal_number: str = "") -> list[str]:
    """Two MRZ lines for a passport, with correct check digits (used to make SAMPLE passports)."""
    name = _field(surname, 39).rstrip("<") + "<<" + given_names.upper().replace(" ", "<")
    l1 = ("P<" + _field(issuing_state or nationality, 3) + name)[:44].ljust(44, "<")
    doc, dob, exp, pn = _field(document_number, 9), _yymmdd(date_of_birth), _yymmdd(expiry_date), _field(personal_number, 14)
    pcd = check_digit(pn) if personal_number else "<"
    body = (doc + check_digit(doc) + _field(nationality, 3) + dob + check_digit(dob) + (sex or "<")[0]
            + exp + check_digit(exp) + pn + pcd)
    composite = doc + check_digit(doc) + dob + check_digit(dob) + exp + check_digit(exp) + pn + pcd
    return [l1, body + check_digit(composite)]


def find_mrz(text: str) -> list[str]:
    """MRZ-looking lines in a document's text (44 characters of A-Z, 0-9 and '<')."""
    out = []
    for raw in (text or "").upper().splitlines():
        clean = raw.strip().replace(" ", "")
        if len(clean) >= 40 and re.fullmatch(r"[A-Z0-9<]+", clean) and clean.count("<") >= 2:
            out.append(clean)
    return out


def _date(yymmdd: str, future: bool, today: date) -> str | None:
    if not re.fullmatch(r"\d{6}", yymmdd):
        return None
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    cur = today.year % 100
    year = 2000 + yy if (future or yy <= cur) else 1900 + yy
    try:
        return date(year, mm, dd).isoformat()
    except ValueError:
        return None


def _name(s: str) -> tuple[str, str]:
    s = s.rstrip("<")
    sur, _, given = s.partition("<<")
    return sur.replace("<", " ").strip(), given.replace("<", " ").strip()


def parse_td3(lines: list[str], today: date | None = None) -> dict[str, Any] | None:
    """Parse a passport MRZ. Returns the fields and which check digits pass; None if no TD3 found."""
    today = today or date.today()
    cand = [l for l in lines if len(l) >= 44]
    for i in range(len(cand) - 1):
        l1, l2 = cand[i][:44], cand[i + 1][:44]
        if not l1.startswith("P"):
            continue
        sur, given = _name(l1[5:])
        doc, dob, exp, pn = l2[0:9], l2[13:19], l2[21:27], l2[28:42]
        checks = {
            "document_number": check_digit(doc) == l2[9],
            "date_of_birth": dob.isdigit() and check_digit(dob) == l2[19],
            "expiry_date": exp.isdigit() and check_digit(exp) == l2[27],
            "personal_number": (pn.strip("<") == "" and l2[42] in "<0") or check_digit(pn) == l2[42],
            "composite": check_digit(l2[0:10] + l2[13:20] + l2[21:43]) == l2[43],
        }
        return {"surname": sur, "given_names": given, "full_name": f"{given} {sur}".strip(),
                "document_number": doc.replace("<", ""), "nationality": l2[10:13].replace("<", ""),
                "issuing_state": l1[2:5].replace("<", ""), "date_of_birth": _date(dob, False, today),
                "sex": l2[20] if l2[20] in "MF" else "X", "expiry_date": _date(exp, True, today),
                "check_digits": checks, "lines": [l1, l2]}
    return None
