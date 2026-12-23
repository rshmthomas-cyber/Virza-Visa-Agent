# Design decisions

A running log. Each entry says what was decided and why. The newest milestone is at the bottom.

## M1: skeleton

**D1. The stack.** Python 3.12, FastAPI, a plain HTML/JS UI with no build step, SQLite as the relational store, Chroma (embedded, persistent) as the vector store, LangGraph with a SQLite checkpointer for the case workflow (from M4), and pytest. Everything runs locally with `python -m ...`, with no Docker. *Why:* it is the smallest stack that meets the brief, and it runs on a locked-down Windows laptop.

**D2. Python 3.12, not the machine's default 3.14.** *Why:* the ChromaDB and onnxruntime wheels lag behind new Python releases. `run.ps1` / `run.sh` pick 3.12 and fall back to 3.11.

**D3. One config file chooses every integration.** `app/config.py` names the implementation behind each interface (`LEAD_SOURCE=mock_linkedin`, `MAIL_TRANSPORT=mail_catcher`, ...), and `app/providers.py` builds it. *Why:* to swap a mock for a real system you write one class with the same methods and change one value.

**D4. Embeddings: ONNX by default, Gemini as a fallback, hash for tests.** Chroma's default model (all-MiniLM-L6-v2 on onnxruntime) loads on this laptop: Device Guard did not block it. It needed `tokenizers<1`, because tokenizers 1.0 removed a method Chroma calls. If ONNX cannot load, `EMBEDDING_PROVIDER=auto` falls back to Gemini embeddings (when a key is set), and then to a deterministic word-hashing embedding. Tests always use the hash embedding (offline, deterministic, nothing to download). Each provider gets its own Chroma folder, because vectors of different sizes cannot share a collection. *Why:* the app must always start offline, and tests must never depend on a model download.

**D5. Client isolation is enforced in code at the store boundary.** There is one Chroma collection per client (`client_<id>`), plus a mandatory `client_id` metadata filter, plus a re-check of every result. A missing or blank `client_id` raises `MissingClientIdError`. The shared FAQ collection holds only the FAQ. No method searches across clients. *Why:* the isolation gate must not depend on any caller remembering a filter.

**D6. Login uses SQLite sessions, PBKDF2 password hashes and server-side role checks.** The browser holds a random HttpOnly cookie, and the database holds only its SHA-256 hash. Every API route declares `require_role(...)`, and a test walks every route to prove it. *Why:* this uses only the standard library and is easy to explain. Attenara used API keys, but this brief requires logins with hashed passwords.

**D7. Demo passwords live in `.env`, not in code.** `.env.example` ships sandbox defaults for the three synthetic users, and they are hashed when seeded. `DOC_ENCRYPTION_KEY` is generated on first run, and `.env` is gitignored.

**D8. Seed data uses relative dates and only values from rules.json.** Start dates and passport expiries are stored as "days from today" and turned into dates at seed time, so edge cases such as "start date under 30 days" or "expired passport" never go stale. Countries, occupations and registration numbers are either supported values or the file's own unsupported/invalid examples (India `IN`, `EMP-AE-19-4821`), and a test checks this. Email domains are reserved (`example.com`, `*.example`, `*.test`). Workers use the ICAO specimen nationality `UTO`.

**D9. The simulator's script is kept apart from what the agent knows.** The `facts` in `data/seed/employers.json` are what the simulated HR contact *will say*. The agent must extract them from emails (M3) and never reads them directly.

**D10. Chroma telemetry is off** (`anonymized_telemetry=False`). *Why:* nothing leaves the sandbox. The only network access is the one-time model download and optional Gemini calls.

**D11. Qualification band boundaries.** The suggested weights only produce multiples of 5, so a total of exactly 39 or 69 can never occur. The band function is therefore unit-tested directly at 39/40/69/70, and the full rules are tested at reachable totals (35/40/65/70). *(Implemented in M4.)*

### Open question for M4

With the suggested split, an unapproved occupation costs only 20 points. An employer that is otherwise fully eligible but hiring, for example, Taxi Drivers would score 80 and "qualify". The brief says roles not on the list "fail the eligibility check". This needs a decision in M4: add "occupation not on the approved list" to the hard-decline reasons (and document it as our own rule, which page 6 allows), or keep it as points only. The seeded ineligible persona (MOCK-EMP-003) scores 35, so its test does not depend on this decision.
