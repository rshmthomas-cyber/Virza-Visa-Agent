"""LLM layer: provider choice, FakeLLM determinism, retries with backoff."""
import pytest

from app import llm, providers


def test_no_key_means_fake_llm(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert isinstance(llm.build_llm(), llm.FakeLLM)


def test_key_with_auto_means_gemini(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-not-used")     # nothing is called in this test
    assert isinstance(llm.build_llm(), llm.GeminiLLM)


def test_fake_llm_is_deterministic():
    a, b = llm.FakeLLM(), llm.FakeLLM()
    assert a.generate("sys", "Draft an email\nmore") == b.generate("sys", "Draft an email\nmore")
    assert a.generate_json("sys", "x") == {}


def test_fake_llm_scripted_replies_and_call_log():
    fake = llm.FakeLLM(json_replies=[{"workers": 5}])
    providers.set_provider("LLM_PROVIDER", fake)
    assert providers.llm().generate_json("extract", "We need 5 workers") == {"workers": 5}
    assert fake.calls == [("generate_json", "extract", "We need 5 workers")]


def test_retries_then_succeeds_with_backoff():
    attempts, waits = [], []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise ConnectionError("network down")
        return "ok"

    assert llm.with_retries(flaky, attempts=3, base_delay=0.5, sleep=waits.append) == "ok"
    assert waits == [0.5, 1.0]


def test_final_failure_raises_llm_error_not_a_crash():
    with pytest.raises(llm.LLMError):
        llm.with_retries(lambda: 1 / 0, attempts=2, sleep=lambda s: None)


def test_parse_json_takes_the_object_out_of_prose():
    assert llm.parse_json('Sure! {"a": 1} hope that helps') == {"a": 1}
