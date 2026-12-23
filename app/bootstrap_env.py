"""First-run setup of .env, called by run.ps1 / run.sh before anything else.

1. If .env does not exist, copy .env.example to .env.
2. If DOC_ENCRYPTION_KEY is empty, generate a Fernet key and write it into .env.

It never prints the contents of .env or the key, only what it did. Uses only the standard
library plus `cryptography`, and does not import app.config (which would read .env too early).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parent.parent


def ensure_env(root: Path = ROOT) -> list[str]:
    actions: list[str] = []
    env_file, example = root / ".env", root / ".env.example"
    if not env_file.exists():
        shutil.copyfile(example, env_file)
        actions.append("created .env from .env.example")

    text = env_file.read_text(encoding="utf-8")
    match = re.search(r"^DOC_ENCRYPTION_KEY=(.*)$", text, re.M)
    current = match.group(1).split(" #", 1)[0].strip() if match else ""
    if not current:
        key = Fernet.generate_key().decode("ascii")
        line = f"DOC_ENCRYPTION_KEY={key}"
        text = re.sub(r"^DOC_ENCRYPTION_KEY=.*$", line, text, flags=re.M) if match else text.rstrip("\n") + "\n" + line + "\n"
        env_file.write_text(text, encoding="utf-8")
        actions.append("generated DOC_ENCRYPTION_KEY (saved in .env, not shown)")
    return actions


if __name__ == "__main__":
    done = ensure_env()
    print("Environment:", "; ".join(done) if done else ".env already set up")
