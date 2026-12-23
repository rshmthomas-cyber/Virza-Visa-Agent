"""Configuration: the ONE place that decides paths and which implementation backs each interface.

Values come from environment variables, which are loaded from `.env` at import time
(the .env loader is copied from Attenara app/config.py). Paths and provider choices are read
through small functions instead of module constants, so tests can point the app at a temporary
folder with `monkeypatch.setenv(...)`.

Secrets (GEMINI_API_KEY, DOC_ENCRYPTION_KEY, demo passwords) live only in `.env`, which is
gitignored. Nothing in this module prints them.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Copied from Attenara app/config.py. Real environment variables win over .env values."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.split(" #", 1)[0]          # allow trailing "  # comment"
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()

# Chroma must never phone home: nothing leaves the sandbox.
os.environ.setdefault("ANONYMIZED_TELEMETRY", "False")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


# ---------------------------------------------------------------- Files and folders
RULES_FILE = ROOT / "data" / "rules" / "rules.json"
FAQ_FILE = ROOT / "data" / "faq" / "starter_faq.json"
FAQ_PARAPHRASES_FILE = ROOT / "data" / "faq" / "faq_paraphrases.json"
SEED_DIR = ROOT / "data" / "seed"
OPTOUT_ANCHORS_FILE = ROOT / "data" / "optouts" / "semantic_anchors.json"
OPTOUT_EVAL_FILE = ROOT / "data" / "optouts" / "eval_set.json"
STATIC_DIR = ROOT / "static"


def data_dir() -> Path:
    """Runtime data (SQLite, Chroma, encrypted documents). Gitignored. Tests override VISA_DATA_DIR."""
    path = Path(env("VISA_DATA_DIR", str(ROOT / "var")))
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "app.db"


def chroma_dir() -> Path:
    return data_dir() / "chroma"


def checkpoint_db_path() -> Path:
    """LangGraph SQLite checkpointer (used from M4)."""
    return data_dir() / "checkpoints.db"


# ---------------------------------------------------------------- Provider choices
# Each interface in app/interfaces.py is backed by the implementation named here.
# Change a value in .env to swap an implementation; no code changes needed.
PROVIDER_DEFAULTS = {
    "LEAD_SOURCE": "mock_linkedin",
    "MAIL_TRANSPORT": "mail_catcher",
    "CALENDAR": "mock_calendar",
    "VIDEO_BOOKING": "mock_video",
    "VECTOR_STORE": "chroma",
    "LLM_PROVIDER": "auto",          # auto | gemini | fake   (auto = gemini if a key is set, else fake)
    "EMBEDDING_PROVIDER": "auto",    # auto | onnx | gemini | hash   (see app/embeddings.py)
}


def provider(name: str) -> str:
    return env(name, PROVIDER_DEFAULTS[name]).strip().lower()


# ---------------------------------------------------------------- Model settings
def gemini_api_key() -> str:
    return env("GEMINI_API_KEY")


def gemini_model() -> str:
    return env("GEMINI_MODEL", "gemini-3.5-flash-lite")


def gemini_embed_model() -> str:
    return env("GEMINI_EMBED_MODEL", "gemini-embedding-001")


def doc_encryption_key() -> str:
    return env("DOC_ENCRYPTION_KEY")


# ---------------------------------------------------------------- Sandbox identities
AGENT_EMAIL = "agent@example.test"
SESSION_HOURS = 8
