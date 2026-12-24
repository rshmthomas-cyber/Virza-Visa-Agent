"""Read-side of provenance: who wrote each message and how it was handled, for the staff UI.

Nothing is recomputed here. Outbound messages read what app/writer.py and app/outreach.py stored
with the outbox row (source, model, SHA-256 hashes, parts, steps). Inbound messages read the
`inbound_handled` audit entry written by app/conversation.py.
"""
from __future__ import annotations

from typing import Any

from . import db


def pretty_model(model: str | None) -> str:
    """'gemini-3.5-flash-lite' -> 'Gemini 3.5 Flash-Lite'."""
    if not model:
        return "unknown model"
    if model.startswith("gemini-"):
        version, *rest = model[len("gemini-"):].split("-")
        return f"Gemini {version} " + "-".join(w.capitalize() for w in rest)
    return model


def badge(source: str | None, model: str | None) -> dict[str, str]:
    """kind is used for the badge colour: ai | template | fallback | unknown."""
    if not source:
        return {"kind": "unknown", "text": "Unknown · sent before provenance tracking"}
    if source == "template":
        return {"kind": "template", "text": "Template · no AI"}
    if source.startswith("fallback:"):
        return {"kind": "fallback", "text": f"Fallback · template used ({source.split(':', 1)[1].replace('_', ' ')})"}
    provider = source.split(":", 1)[0]
    if provider == "fake":
        return {"kind": "ai", "text": "AI-written · test model (FakeLLM)"}
    return {"kind": "ai", "text": f"AI-written · {pretty_model(model)}"}


def for_message(msg: dict[str, Any]) -> dict[str, Any]:
    if msg.get("direction") == "inbound":
        entry = db.q1("SELECT detail FROM audit_log WHERE action='inbound_handled' "
                      "AND json_extract(detail, '$.inbound_key') = ? ORDER BY id DESC LIMIT 1",
                      (msg["idempotency_key"],))
        detail = db.loads(entry["detail"], {}) if entry else {}
        return {"badge": {"kind": "inbound", "text": "From the employer (simulated)"},
                "outcome": detail.get("outcome"), "steps": detail.get("steps", []), "parts": []}
    row = db.q1("SELECT source, model, prompt_sha256, output_sha256, parts, steps, status FROM outbox "
                "WHERE idempotency_key=?", (msg["idempotency_key"],)) or {}
    return {"badge": badge(row.get("source"), row.get("model")), "source": row.get("source"),
            "model": row.get("model"), "prompt_sha256": row.get("prompt_sha256"),
            "output_sha256": row.get("output_sha256"), "parts": db.loads(row.get("parts"), []),
            "steps": db.loads(row.get("steps"), [])}


def annotate(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**m, "made": for_message(m)} for m in messages]
