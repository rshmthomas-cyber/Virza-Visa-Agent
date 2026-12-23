"""MockLinkedIn: the LeadSource for the sandbox.

Serves the 20 synthetic HR profiles in data/seed/linkedin_profiles.json (MOCK-LI-001..020).
No real LinkedIn account or API is used. The file deliberately contains one duplicate person
(same email, different capitalisation and spacing) so lead intake can prove it de-duplicates.
The same profiles are exposed over HTTP at GET /mock/linkedin/profiles (app/main.py).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import config


class MockLinkedIn:
    name = "mock_linkedin"

    def __init__(self, path: Path | None = None):
        self.path = path or (config.SEED_DIR / "linkedin_profiles.json")

    def fetch_profiles(self) -> list[dict[str, Any]]:
        return json.loads(self.path.read_text(encoding="utf-8"))["profiles"]
