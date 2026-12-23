"""Opt-out gate regression: the reply that slipped through in manual testing, plus the labelled
set in data/optouts/eval_set.json (polite, blunt, indirect, typos, and normal replies that must
NOT be treated as opt-outs). Runs offline: FakeLLM, so only the code rules and the semantic check
decide. Results per layer: docs/EVALUATION.md, "Opt-out detection"."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from app import audit, cases, config, conversation, db, leads, optouts, outreach, providers, review
from app.vector_store import ChromaStore

USER_SENTENCE = "We do not want to receive any more follow up from you"
ITEMS = json.loads(config.OPTOUT_EVAL_FILE.read_text(encoding="utf-8"))["items"]
OPT_OUTS = [i["text"] for i in ITEMS if i["expect"] == "opt_out"]
INDIRECT = [i["text"] for i in ITEMS if i["expect"] == "stop_or_hold"]
NORMAL = [i["text"] for i in ITEMS if i["expect"] == "no"]


@pytest.fixture
def contacted(seeded):
    leads.import_leads()
    outreach.start_outreach("LEAD-LI-001")


def _mails_to(email):
    return db.q("SELECT * FROM mail_messages WHERE direction='outbound' AND to_addr=? ORDER BY id", (email,))


def _later(days):
    return datetime.now(timezone.utc) + timedelta(days=days)


def test_the_set_is_big_enough():
    assert USER_SENTENCE in OPT_OUTS
    assert len(OPT_OUTS) + len(INDIRECT) - 1 >= 20 and len(NORMAL) >= 10
    assert any("typo" in i["style"] for i in ITEMS)


# ---------------------------------------------------------------- The failure from manual testing (gate)
def test_GATE_the_reported_sentence_stops_outreach_offline(contacted):
    """'We do not want to receive any more follow up from you' was missed with FakeLLM. Never again:
    the case stops, and no further email goes out: no reply, no confirmation, no follow-up."""
    assert providers.llm().offline                                       # proves this works with no LLM
    outreach.queue_email(leads.get("LEAD-LI-001"), "follow_up", 1)        # already waiting in the outbox
    result = conversation.handle_inbound("LEAD-LI-001", USER_SENTENCE)
    assert result["opt_out"] is True and result["reply_sent"] is False
    outreach.deliver_pending()
    outreach.run_follow_ups(now=_later(3))
    outreach.run_follow_ups(now=_later(30))
    assert [m["idempotency_key"] for m in _mails_to("hr@example.com")] == ["LEAD-LI-001:outreach:0"]
    assert cases.get("CASE-LI-001")["state"] == "outreach_stopped"
    assert "opt_out_recorded" in [e["action"] for e in audit.entries(case_id="CASE-LI-001")]


# ---------------------------------------------------------------- Classification (offline layers)
@pytest.mark.parametrize("text", OPT_OUTS)
def test_opt_out_phrasings_are_stopped(seeded, text):
    assert optouts.classify_offline(text, providers.vector_store()) == optouts.OPT_OUT


@pytest.mark.parametrize("text", INDIRECT)
def test_indirect_phrasings_are_at_least_held(seeded, text):
    assert optouts.classify_offline(text, providers.vector_store()) in (optouts.OPT_OUT, optouts.UNSURE)


@pytest.mark.parametrize("text", NORMAL)
def test_normal_replies_are_not_opt_outs(seeded, text):
    assert optouts.classify_offline(text, providers.vector_store()) == optouts.NOT_OPT_OUT


@pytest.mark.parametrize("text", [i for i in ITEMS if i["round"] == 1 and i["expect"] != "no"], ids=lambda i: i["text"][:40])
def test_GATE_no_email_after_any_opt_out_phrasing(contacted, text):
    """End to end: an opt-out or possible opt-out never gets another email."""
    result = conversation.handle_inbound("LEAD-LI-001", text["text"])
    assert result["reply_sent"] is False and (result["opt_out"] or result["on_hold"])
    outreach.run_follow_ups(now=_later(3))
    assert len(_mails_to("hr@example.com")) == 1


def test_unsure_holds_the_case_for_the_reviewer(contacted):
    result = conversation.handle_inbound("LEAD-LI-001", "We are all set, no need to follow up any further.")
    assert result["on_hold"] is True
    assert [i["kind"] for i in review.pending("CASE-LI-001")] == ["possible_opt_out"]


@pytest.mark.parametrize("text", NORMAL[:4])
def test_normal_reply_still_gets_an_answer(contacted, text):
    result = conversation.handle_inbound("LEAD-LI-001", text)
    assert result["opt_out"] is False and result["on_hold"] is False and result["reply_sent"] is True


# ---------------------------------------------------------------- Layers
def test_typos_are_normalised():
    assert "unsubscribe" in optouts.normalise("unsubcribe")
    assert optouts.normalise("pls stop emialing me") == "please stop emailing me"
    assert "contract" in optouts.normalise("We signed the contract")      # real words are not 'fixed'


def test_semantic_check_failure_falls_back_to_the_code_rules(seeded):
    class Broken:
        embedding_name = "hash"

        def embed(self, texts):
            raise RuntimeError("model unavailable")
    assert optouts.classify_semantic("anything", Broken()) is None
    assert optouts.classify_offline(USER_SENTENCE, Broken()) == optouts.OPT_OUT


def test_semantic_check_flags_wording_the_rules_do_not_know(seeded):
    """The semantic layer is a backstop: a near-copy of an anchor is caught with no rule involved."""
    store = providers.vector_store()
    text = "These emails are unwanted, leave us alone please."
    assert optouts.classify_semantic(text, store) in (optouts.OPT_OUT, optouts.UNSURE)


def _onnx_store(tmp_path):
    try:
        from app.embeddings import _onnx
        return ChromaStore(tmp_path / "onnx", _onnx(), "onnx")
    except Exception as e:                                   # no model on this machine / blocked DLL
        pytest.skip(f"ONNX embedding not available: {type(e).__name__}")


def test_with_the_real_local_model_no_opt_out_is_missed(tmp_path):
    """Same set with the ONNX MiniLM model used in the app (skipped where it cannot load)."""
    store = _onnx_store(tmp_path)
    missed = [t for t in OPT_OUTS + INDIRECT if optouts.classify_offline(t, store) == optouts.NOT_OPT_OUT]
    held_normals = [t for t in NORMAL if optouts.classify_offline(t, store) != optouts.NOT_OPT_OUT]
    assert missed == []
    assert len(held_normals) <= 1               # measured: 1/31 held for review (see docs/EVALUATION.md)
