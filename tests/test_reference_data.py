"""The starter pack is read from the JSON files, not hard-coded."""
import json

import pytest

from app import config, reference_data


def test_rules_file_values():
    rules = reference_data.load_rules()
    assert reference_data.supported_country_codes(rules) == {"AE", "SA", "QA", "OM"}
    occupations = reference_data.approved_occupations(rules)
    assert len(occupations) == 12 and "Software Engineer" in occupations and "Taxi Driver" not in occupations
    assert sum(rules["score_weights"].values()) == 100


def test_registration_regex_matches_the_files_own_examples():
    rules = reference_data.load_rules()
    pattern = reference_data.registration_pattern(rules)
    for good in rules["registration_number"]["valid_examples"]:
        assert pattern.match(good), good
    for bad in rules["registration_number"]["invalid_examples"]:
        assert not pattern.match(bad), bad


def test_loader_follows_the_file_not_python(tmp_path):
    """Change the JSON and the loader follows: proves the lists are not hard-coded."""
    rules = json.loads(config.RULES_FILE.read_text(encoding="utf-8"))
    rules["supported_countries"].append({"name": "Testland", "code": "TL"})
    edited = tmp_path / "rules.json"
    edited.write_text(json.dumps(rules), encoding="utf-8")
    assert "TL" in reference_data.supported_country_codes(reference_data.load_rules(edited))


def test_faq_has_the_15_starter_entries_unchanged():
    faq = reference_data.load_faq()
    starters = [f for f in faq if f["origin"] == "bvs_starter"]
    assert [f["id"] for f in starters] == reference_data.STARTER_FAQ_IDS
    assert next(f for f in faq if f["id"] == "FAQ-06")["answer"].startswith("No. The decision belongs to the authority.")


def test_faq_loader_rejects_a_file_missing_a_starter_entry(tmp_path):
    data = json.loads(config.FAQ_FILE.read_text(encoding="utf-8"))
    data["faq"] = [f for f in data["faq"] if f["id"] != "FAQ-07"]
    broken = tmp_path / "faq.json"
    broken.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="FAQ-07"):
        reference_data.load_faq(broken)
