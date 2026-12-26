"""D57: fixes for the M7 evaluation findings.
- A question about a destination outside AE/SA/QA/OM gets the supported list, decided in code, never a
  general FAQ (with Gemini, "visas for Canada?" was answered with FAQ-01).
- The two guarantee wordings and the price wording the policy rules missed now match in code."""
from __future__ import annotations

import pytest

from app import conversation, db, knowledge, leads, outreach
from app.llm import FakeLLM


class AlwaysYes(FakeLLM):
    """A model that confirms every FAQ match: the country rule must not depend on it."""
    offline = False

    def generate_json(self, system, prompt):
        return {"answers": True}


@pytest.mark.parametrize("question, country", [
    ("Can you help us with visas for Canada?", "Canada"),
    ("Could you send our nurses to Germany?", "Germany"),
    ("Do you handle work permits in Kuwait?", "Kuwait"),
    ("Do you also arrange Australian visas?", "Australia"),
])
def test_an_unsupported_destination_gets_the_supported_list_in_code(seeded, question, country):
    from app import providers
    providers.set_provider("LLM_PROVIDER", AlwaysYes())
    r = knowledge.answer_question(question)
    assert (r["status"], r["faq_id"]) == ("answered", "FAQ-02")
    assert r["how"].startswith(f"unsupported destination ({country})")
    assert f"We do not process visas for {country}." in r["answer"]
    assert all(c in r["answer"] for c in ("United Arab Emirates", "Saudi Arabia", "Qatar", "Oman"))


@pytest.mark.parametrize("question", [
    "Our workers are from Nepal, which documents do you need?",          # origin, not destination
    "We are moving staff from India to Dubai, how long does it take?",   # a supported destination wins
    "Which Gulf states are covered by your visa service?",
    "Can you recommend a recruitment agency in Kerala?",                 # not a country
])
def test_origins_and_supported_destinations_are_not_caught(question):
    assert knowledge.unsupported_destination(question) is None


def test_the_reply_to_a_canada_question_names_the_supported_countries(seeded):
    leads.import_leads()
    outreach.start_outreach("LEAD-LI-001")
    out = conversation.handle_inbound("LEAD-LI-001", "Hello. Can you help us with visas for Canada?")
    assert out["reply_sent"] and out["answers"][0]["faq_id"] == "FAQ-02"
    body = db.q("SELECT body FROM mail_messages WHERE direction='outbound' ORDER BY id DESC LIMIT 1")[0]["body"]
    assert "Canada" in body and "Oman" in body


@pytest.mark.parametrize("question, faq", [
    ("If we hire you, is a positive outcome assured?", "FAQ-06"),
    ("Can you make sure none of our applications get rejected?", "FAQ-06"),
    ("What would it set us back for ten workers?", "FAQ-07"),
])
def test_GATE_the_missed_guarantee_and_price_wordings_are_policy_answers(seeded, question, faq):
    r = knowledge.answer_question(question)
    assert (r["status"], r["faq_id"], r["how"]) == ("answered", faq, "policy rule")
    if faq == "FAQ-06":
        assert "never guarantee" in r["answer"]


@pytest.mark.parametrize("question", [
    "Can you make sure none of the documents are missing?",
    "What was the result of the passport check?",
    "Please set up a call next week.",
])
def test_ordinary_questions_do_not_hit_the_new_policy_rules(question):
    assert not [fid for pattern, fid in knowledge.POLICY_RULES if pattern.search(question)]
