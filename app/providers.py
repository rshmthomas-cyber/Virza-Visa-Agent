"""Builds the implementation of each interface named in app/config.py, once, and caches it.

Code that needs an integration calls, for example, `providers.mail()` and gets a MailTransport,
without knowing which class it is. reset() drops the cache (tests use it to start clean).
"""
from __future__ import annotations

from typing import Any, Callable

from . import config
from .embeddings import build_embedding
from .interfaces import Calendar, LeadSource, LLMProvider, MailTransport, VectorStore, VideoBooking
from .llm import build_llm
from .mocks.mail_catcher import MailCatcher
from .mocks.mock_calendar import MockCalendar
from .mocks.mock_linkedin import MockLinkedIn
from .mocks.mock_video import MockVideo
from .vector_store import ChromaStore


def _chroma() -> ChromaStore:
    ef, ef_name = build_embedding()
    return ChromaStore(config.chroma_dir(), ef, ef_name)


# config key -> {implementation name -> factory}
REGISTRY: dict[str, dict[str, Callable[[], Any]]] = {
    "LEAD_SOURCE": {"mock_linkedin": MockLinkedIn},
    "MAIL_TRANSPORT": {"mail_catcher": MailCatcher},
    "CALENDAR": {"mock_calendar": MockCalendar},
    "VIDEO_BOOKING": {"mock_video": MockVideo},
    "VECTOR_STORE": {"chroma": _chroma},
}

_cache: dict[str, Any] = {}


def _get(key: str) -> Any:
    if key not in _cache:
        if key == "LLM_PROVIDER":
            _cache[key] = build_llm()                 # auto / gemini / fake: see app/llm.py
        else:
            choice = config.provider(key)
            try:
                factory = REGISTRY[key][choice]
            except KeyError:
                raise ValueError(f"{key}={choice} is not registered; options: {sorted(REGISTRY[key])}") from None
            _cache[key] = factory()
    return _cache[key]


def lead_source() -> LeadSource:
    return _get("LEAD_SOURCE")


def mail() -> MailTransport:
    return _get("MAIL_TRANSPORT")


def calendar() -> Calendar:
    return _get("CALENDAR")


def video() -> VideoBooking:
    return _get("VIDEO_BOOKING")


def llm() -> LLMProvider:
    return _get("LLM_PROVIDER")


def vector_store() -> VectorStore:
    return _get("VECTOR_STORE")


def set_provider(key: str, instance: Any) -> None:
    """Inject an implementation directly (tests use this, e.g. a FakeLLM with scripted replies)."""
    if key not in REGISTRY and key != "LLM_PROVIDER":
        raise KeyError(f"Unknown provider key '{key}'; use one of {sorted([*REGISTRY, 'LLM_PROVIDER'])}")
    _cache[key] = instance


def reset() -> None:
    """Forget every cached provider, closing any that hold resources (the Chroma store)."""
    for instance in list(_cache.values()):
        close = getattr(instance, "close", None)
        if callable(close):
            close()
    _cache.clear()


def describe() -> dict[str, str]:
    """Which implementation backs each interface (no secrets)."""
    out = {key: config.provider(key) for key in REGISTRY}
    out["LLM_PROVIDER"] = llm().name
    store = vector_store()
    out["EMBEDDING_PROVIDER"] = getattr(store, "embedding_name", "n/a")
    return out
