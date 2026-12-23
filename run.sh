#!/usr/bin/env bash
# One-command setup and run (macOS / Linux / Git Bash):   ./run.sh
# Creates .venv (Python 3.12, else 3.11), installs requirements, creates .env with a generated
# encryption key, seeds the sandbox and starts the app on http://127.0.0.1:8000
# Options:  --setup-only  (everything except starting the server)   --test  (run the test suite)
set -euo pipefail
cd "$(dirname "$0")"

if [ -x .venv/bin/python ]; then PY=.venv/bin/python
elif [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe
else
  BASE=""
  for candidate in python3.12 python3.11 "py -3.12" "py -3.11"; do
    if $candidate -c "import sys" >/dev/null 2>&1; then BASE="$candidate"; break; fi
  done
  [ -n "$BASE" ] || { echo "Python 3.12 or 3.11 is required." >&2; exit 1; }
  echo "Creating .venv with $BASE"
  $BASE -m venv .venv
  if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=.venv/Scripts/python.exe; fi
fi

# Install requirements only when requirements.txt changed since the last install.
STAMP=.venv/requirements.sha256
HASH=$("$PY" -c "import hashlib;print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest().upper())")
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$HASH" ]; then
  echo "Installing requirements (first run takes a few minutes)"
  "$PY" -m pip install --upgrade pip --quiet
  "$PY" -m pip install -r requirements.txt --quiet
  echo "$HASH" > "$STAMP"
fi

"$PY" -m app.bootstrap_env

if [ "${1:-}" = "--test" ]; then exec "$PY" -m pytest; fi

"$PY" -m app.seed
if [ "${1:-}" = "--setup-only" ]; then echo "Setup complete."; exit 0; fi

PORT="${PORT:-8000}"
echo "Starting on http://127.0.0.1:$PORT  (Ctrl+C to stop)"
exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT"
