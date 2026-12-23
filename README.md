# BVS Visa Processing Agent (assessment prototype)

An AI agent that finds employer clients for a visa processing company and prepares their
applications, from mock-LinkedIn lead to a booked (mock) visa-officer call, with a human
reviewer approving before any visa work starts.

> **SANDBOX ONLY.** All people, companies, documents and registration numbers are synthetic
> and labelled as such. There are no accounts on LinkedIn or any live platform. Emails go to a
> local mail catcher and never leave the machine. The visa officer is a SIMULATION.

## Run it (one command)

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1
```

macOS / Linux / Git Bash:

```bash
./run.sh
```

Then open http://127.0.0.1:8000. The script:

1. creates `.venv` with Python 3.12 (or 3.11),
2. installs `requirements.txt` (only when it changed), always as `python -m pip`,
3. creates `.env` from `.env.example` and generates `DOC_ENCRYPTION_KEY` if needed,
4. seeds the sandbox (`python -m app.seed`),
5. starts the app (`python -m uvicorn app.main:app`).

No Gemini key is needed: without one the app runs in offline mode with the deterministic
`FakeLLM`. To use Gemini, put `GEMINI_API_KEY=...` in `.env` (never commit `.env`).

Options: `run.ps1 -Test` / `run.sh --test` runs the tests; `-SetupOnly` / `--setup-only` prepares everything without starting the server.

### Demo logins (synthetic users)

| Username | Role | Persona | Password (from `.env`) |
|---|---|---|---|
| `reviewer` | reviewer | MOCK-REV-001 | `DEMO_PASSWORD_REVIEWER` (default `review-demo`) |
| `officer` | officer (SIMULATION) | MOCK-VO-001 "Test Officer" | `DEMO_PASSWORD_OFFICER` (default `officer-demo`) |
| `admin` | admin | MOCK-ADM-001 | `DEMO_PASSWORD_ADMIN` (default `admin-demo`) |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest
```

All tests run offline (FakeLLM, deterministic hash embedding, a temporary database per test).

## Project layout

| Path | What it is |
|---|---|
| `app/config.py` | The one config file: paths and which implementation backs each interface |
| `app/interfaces.py` | Replaceable interfaces: LeadSource, MailTransport, Calendar, VideoBooking, LLMProvider, VectorStore |
| `app/mocks/` | Sandbox implementations: MockLinkedIn, MailCatcher, MockCalendar, MockVideo |
| `app/llm.py` | GeminiLLM, FakeLLM, retries with backoff |
| `app/embeddings.py` | ONNX / Gemini / hash embeddings and the rule for choosing one |
| `app/vector_store.py` | ChromaStore: shared FAQ collection plus one collection per client (client_id mandatory) |
| `app/reference_data.py` | Loads `data/rules/rules.json` and `data/faq/starter_faq.json` (BVS starter pack) |
| `app/audit.py` | SHA-256 hash-chained audit log, verify, CSV export |
| `app/auth.py` | Hashed passwords, sessions, `require_role(...)` on every endpoint |
| `app/crypto.py` | Fernet encryption at rest for documents |
| `app/schema.sql`, `app/db.py` | SQLite schema and helpers |
| `app/seed.py`, `data/seed/` | Synthetic personas: 20 mock LinkedIn profiles (one duplicate), 11 employers, 7 workers, 3 users |
| `app/main.py`, `static/` | FastAPI app and the plain HTML/JS UI |
| `docs/DECISIONS.md` | Design decisions |

## Credits

Several building blocks are adapted from my earlier prototypes, Attenara and Attenara
Multi-Agents (INERA). Each reused block names its origin in a comment: the `.env` loader, the
SQLite helpers, the audit hash chain, the Gemini HTTP call and the UI design tokens and fonts.

## Status

Milestone M1 (skeleton) is complete. The functional modules F1 to F11 arrive in M2 to M7.
