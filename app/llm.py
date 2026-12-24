"""LLM providers behind the LLMProvider interface, plus the shared retry helper.

GeminiLLM  - Google Gemini over HTTPS using only the standard library. The HTTP call is
             adapted from Attenara app/llm.py (_gemini_call): the key goes in the
             x-goog-api-key header, never in the URL, and is never logged.
FakeLLM    - deterministic and offline. Used by every test and by offline demo mode, so the
             app runs end to end with no key and no network.

Rule for the whole project: the LLM only drafts text and EXTRACTS facts. It never decides
qualification, never approves anything, and has no tool that could.
"""
from __future__ import annotations

import json
import logging
import re
import urllib.request
from functools import partial
from typing import Any

from . import config
from .retry import with_retries as _with_retries

log = logging.getLogger("visa_agent.llm")


class LLMError(RuntimeError):
    """Raised when a model call still fails after all retries. Callers catch it, use a safe
    fallback and flag the case for the reviewer; the app never crashes on it."""


# Retries with backoff (app/retry.py); a final failure raises LLMError.
with_retries = partial(_with_retries, error=LLMError)


def parse_json(text: str) -> dict[str, Any]:
    """Take the first {...} object out of a model reply (models sometimes wrap JSON in prose)."""
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no JSON object in model reply")
    return json.loads(match.group(0))


# ---------------------------------------------------------------- Gemini
class GeminiLLM:
    name = "gemini"
    offline = False

    def __init__(self, api_key: str | None = None, model: str | None = None, timeout: float = 30):
        self._key = api_key or config.gemini_api_key()
        self.model = model or config.gemini_model()
        self.timeout = timeout
        if not self._key:
            raise LLMError("GEMINI_API_KEY is not set")

    def _call(self, system: str, prompt: str, json_mode: bool) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        gen_config: dict[str, Any] = {"temperature": 0.1}
        if json_mode:
            gen_config["responseMimeType"] = "application/json"
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": gen_config}
        req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "x-goog-api-key": self._key})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read())
        candidate = (data.get("candidates") or [{}])[0]
        # Gemini "thinking" parts are internal reasoning: keep only the answer text.
        text = "".join(p.get("text", "") for p in candidate.get("content", {}).get("parts", []) if not p.get("thought"))
        if not text:
            raise LLMError(f"Gemini returned no text (finishReason={candidate.get('finishReason')})")
        return text

    def generate(self, system: str, prompt: str) -> str:
        return with_retries(lambda: self._call(system, prompt, json_mode=False), what="gemini.generate")

    def generate_json(self, system: str, prompt: str) -> dict[str, Any]:
        return with_retries(lambda: parse_json(self._call(system, prompt, json_mode=True)),
                            what="gemini.generate_json")


# ---------------------------------------------------------------- Fake (offline, deterministic)
class FakeLLM:
    """Deterministic stand-in. Same input -> same output, no network.

    Tests can pre-load replies: FakeLLM(json_replies=[{...}]) returns them in order from
    generate_json(). When the list is empty, generate_json() looks in
    data/seed/fake_llm_extractions.json for a script whose marker text is in the prompt (the
    vague seeded reply of MOCK-EMP-013, so the AI-extraction path works offline, D54) and
    otherwise returns {}. generate() returns a fixed, clearly labelled text built from the
    prompt, so drafts are reproducible.
    """
    name = "fake"
    offline = True          # callers use their deterministic template text instead of a model draft

    def __init__(self, text_replies: list[str] | None = None, json_replies: list[dict[str, Any]] | None = None):
        self.text_replies = list(text_replies or [])
        self.json_replies = list(json_replies or [])
        self.calls: list[tuple[str, str, str]] = []       # (method, system, prompt): lets tests inspect prompts

    def generate(self, system: str, prompt: str) -> str:
        self.calls.append(("generate", system, prompt))
        if self.text_replies:
            return self.text_replies.pop(0)
        first_line = prompt.strip().splitlines()[0][:120] if prompt.strip() else ""
        return f"[FakeLLM draft] {first_line}"

    def generate_json(self, system: str, prompt: str) -> dict[str, Any]:
        self.calls.append(("generate_json", system, prompt))
        if self.json_replies:
            return self.json_replies.pop(0)
        for script in _extraction_scripts():
            if script["when_prompt_contains"] in prompt:
                return json.loads(json.dumps(script["reply"]))           # a copy: callers may change it
        return {}


def _extraction_scripts() -> list[dict[str, Any]]:
    path = config.SEED_DIR / "fake_llm_extractions.json"
    return json.loads(path.read_text(encoding="utf-8"))["scripts"] if path.exists() else []


def build_llm() -> GeminiLLM | FakeLLM:
    """LLM_PROVIDER: gemini | fake | auto (gemini when GEMINI_API_KEY is set, otherwise fake)."""
    choice = config.provider("LLM_PROVIDER")
    if choice == "fake" or (choice == "auto" and not config.gemini_api_key()):
        return FakeLLM()
    if choice in ("gemini", "auto"):
        return GeminiLLM()
    raise ValueError(f"Unknown LLM_PROVIDER '{choice}' (use auto, gemini or fake)")
