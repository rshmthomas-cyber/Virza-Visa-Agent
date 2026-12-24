"""Seed data: covers every test persona, stays synthetic, uses only values from rules.json, is idempotent."""
import json
import re
from datetime import date

from app import config, db, reference_data, seed


def _load(name, key):
    return json.loads((config.SEED_DIR / name).read_text(encoding="utf-8"))[key]


PROFILES = _load("linkedin_profiles.json", "profiles")
EMPLOYERS = _load("employers.json", "employers")
WORKERS = _load("workers.json", "workers")
RULES = reference_data.load_rules()
RESERVED_EMAIL = re.compile(r"@(example\.com|[a-z0-9-]+\.example|[a-z0-9-]+\.test)$")


def test_mock_linkedin_has_22_profiles_with_exactly_one_duplicate():
    assert len(PROFILES) == 22                     # 20 from the brief's personas, MOCK-LI-021 (D12), MOCK-LI-022 (D54)
    normalised = [p["email"].strip().lower() for p in PROFILES]
    assert len(set(normalised)) == 21
    assert normalised.count("hr@example.com") == 2
    assert PROFILES[0]["profile_id"] == "MOCK-LI-001" and PROFILES[0]["full_name"] == "Test HR Manager"


def test_everything_is_synthetic():
    for p in PROFILES:
        assert RESERVED_EMAIL.search(p["email"].strip().lower()), p["email"]
        assert "(fictional)" in p["company"] and p["full_name"].strip().startswith("Test")
    for e in EMPLOYERS:
        assert RESERVED_EMAIL.search(e["contact_email"]) and "(fictional)" in e["company"]
    for w in WORKERS:
        assert w["full_name"].startswith("Sample Worker") and w["nationality"] == "UTO"


def test_example_corp_persona_matches_the_brief():
    emp = next(e for e in EMPLOYERS if e["employer_id"] == "MOCK-EMP-001")
    assert emp["company"] == "Example Corp (fictional)" and emp["contact_email"] == "hr@example.com"


def test_seed_values_come_only_from_rules_json():
    supported = reference_data.supported_country_codes(RULES)
    approved = set(reference_data.approved_occupations(RULES))
    pattern = reference_data.registration_pattern(RULES)
    unsupported_codes = {"IN"}      # rules.json's own unsupported example (EMP-IN-...: "code not supported")
    for e in EMPLOYERS:
        f = e["facts"]
        assert f["destination_country"] in supported | unsupported_codes
        assert set(f["roles"]) <= approved | set(RULES["unapproved_examples"])
        assert pattern.match(f["registration_number"]) or f["registration_number"] in RULES["registration_number"]["invalid_examples"]
    for w in WORKERS:
        assert w["occupation"] in approved


def test_every_required_persona_is_present():
    facts = [e["facts"] for e in EMPLOYERS]
    pattern = reference_data.registration_pattern(RULES)
    assert {e["behaviour"] for e in EMPLOYERS} == {"keen", "doubtful", "ineligible", "vague"}
    assert any(f["prior_visa_refusal"] for f in facts)
    assert any((f["workers"] or 0) > RULES["batch"]["max_workers"] for f in facts)
    assert any(f["start_in_days"] is not None and f["start_in_days"] < RULES["timeline"]["min_days_to_start"] for f in facts)
    assert any(f["destination_country"] not in reference_data.supported_country_codes(RULES) for f in facts)
    assert any(f["registration_number"] == "EMP-AE-19-4821" and not pattern.match(f["registration_number"]) for f in facts)
    assert any(w["expiry_in_days"] < 0 for w in WORKERS)                      # expired passport
    assert any(len(w["documents_provided"]) < 4 for w in WORKERS)             # missing item


def test_two_similar_clients_for_the_isolation_gate():
    a, b = (next(e for e in EMPLOYERS if e["employer_id"] == i) for i in ("MOCK-EMP-004", "MOCK-EMP-005"))
    assert a["company"].split()[:3] == b["company"].split()[:3]
    assert a["facts"]["roles"] == b["facts"]["roles"]
    assert a["facts"]["destination_country"] == b["facts"]["destination_country"]
    assert a["private_marker"] != b["private_marker"]


def test_every_employer_contact_is_a_linkedin_profile():
    ids = {p["profile_id"] for p in PROFILES}
    assert all(e["contact_profile_id"] in ids for e in EMPLOYERS)


def test_seed_is_idempotent_and_dates_are_relative():
    first = seed.seed_all()
    second = seed.seed_all()
    assert first["users_added"] == 3 and first["employers_added"] == len(EMPLOYERS)
    assert second == {"users_added": 0, "employers_added": 0, "workers_added": 0, "faq_in_vector_db": 15}
    assert db.q1("SELECT COUNT(*) AS n FROM workers")["n"] == len(WORKERS)
    expired = db.q1("SELECT passport_expiry FROM workers WHERE id='MOCK-WK-005'")["passport_expiry"]
    assert date.fromisoformat(expired) < date.today()
