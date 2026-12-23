"""Retries with exponential backoff, shared by LLM calls and email delivery.

with_retries(fn) runs fn(); on an exception it waits base_delay, then 2x, 4x ... and tries again.
After the last attempt it raises `error` (RetryExhausted by default) with the original exception
chained. Callers catch that, use a safe fallback and flag the case for the reviewer, so a flaky
model or mail server never crashes the agent.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, TypeVar

log = logging.getLogger("visa_agent.retry")
T = TypeVar("T")


class RetryExhausted(RuntimeError):
    """Every attempt failed."""


def with_retries(fn: Callable[[], T], *, attempts: int = 3, base_delay: float = 0.5,
                 sleep: Callable[[float], None] = time.sleep, what: str = "call",
                 error: type[Exception] = RetryExhausted) -> T:
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as e:                     # network, HTTP 429/5xx, bad JSON, locked file ...
            last = e
            log.warning("%s failed (attempt %d/%d): %s", what, attempt, attempts, type(e).__name__)
            if attempt < attempts:
                sleep(base_delay * (2 ** (attempt - 1)))
    raise error(f"{what} failed after {attempts} attempts") from last
