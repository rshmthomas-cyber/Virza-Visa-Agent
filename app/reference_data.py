"""Loads the BVS starter pack: data/rules/rules.json and data/faq/starter_faq.json.

These files are the single source for countries, occupations, the registration-number
format, score weights, outcome bands and the FAQ. Nothing here hard-codes those lists:
change the JSON and the app follows. The 15 original FAQs (FAQ-01..FAQ-15, origin
"bvs_starter") must stay present and unchanged; load_faq() checks they are all there.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import config

STARTER_FAQ_IDS = [f"FAQ-{n:02d}" for n in range(1, 16)]


def load_rules(path: Path | None = None) -> dict[str, Any]:
    return json.loads((path or config.RULES_FILE).read_text(encoding="utf-8"))


def supported_country_codes(rules: dict[str, Any] | None = None) -> set[str]:
    rules = rules or load_rules()
    return {c["code"] for c in rules["supported_countries"]}


def country_name(code: str, rules: dict[str, Any] | None = None) -> str | None:
    rules = rules or load_rules()
    return next((c["name"] for c in rules["supported_countries"] if c["code"] == code), None)


def approved_occupations(rules: dict[str, Any] | None = None) -> list[str]:
    """Flattened list in file order (the JSON groups them by sector)."""
    rules = rules or load_rules()
    return [occ for group in rules["approved_occupations"].values() for occ in group]


def registration_pattern(rules: dict[str, Any] | None = None) -> re.Pattern[str]:
    rules = rules or load_rules()
    return re.compile(rules["registration_number"]["regex"])


def load_faq_paraphrases(path: Path | None = None) -> dict[str, list[str]]:
    """Extra wordings per FAQ id (our extension, data/faq/faq_paraphrases.json). Optional file."""
    path = path or config.FAQ_PARAPHRASES_FILE
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))["paraphrases"]


def load_faq(path: Path | None = None) -> list[dict[str, Any]]:
    """Return the FAQ entries. Raises ValueError if any of the 15 starter FAQs is missing."""
    data = json.loads((path or config.FAQ_FILE).read_text(encoding="utf-8"))
    items = data["faq"]
    ids = {item["id"] for item in items}
    missing = [i for i in STARTER_FAQ_IDS if i not in ids]
    if missing:
        raise ValueError(f"Starter FAQ entries missing from {path or config.FAQ_FILE}: {missing}")
    for item in items:
        for key in ("id", "question", "answer", "origin"):
            if not item.get(key):
                raise ValueError(f"FAQ entry {item.get('id')} has no '{key}'")
    return items
