-- Relational store for the visa agent (SQLite).
-- All tables are created in M1 so later milestones never need a migration.
-- Every row that belongs to a client carries employer_id, so per-client filtering is always possible.

-- ---------------------------------------------------------------- People who log in
CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,                -- e.g. MOCK-REV-001
    username      TEXT NOT NULL UNIQUE,
    display_name  TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('reviewer', 'officer', 'admin')),
    password_hash TEXT NOT NULL,                   -- pbkdf2_sha256$iterations$salt$hash (never plain text)
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash  TEXT PRIMARY KEY,                  -- SHA-256 of the cookie value; the cookie itself is never stored
    user_id     TEXT NOT NULL REFERENCES users(id),
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

-- ---------------------------------------------------------------- Clients and their workers
CREATE TABLE IF NOT EXISTS employers (
    id                   TEXT PRIMARY KEY,         -- client_id, e.g. MOCK-EMP-001
    company              TEXT NOT NULL,
    domain               TEXT NOT NULL,
    contact_profile_id   TEXT,                     -- MOCK-LI-xxx of the HR contact
    contact_email        TEXT NOT NULL,
    created_at           TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workers (
    id                TEXT PRIMARY KEY,            -- e.g. MOCK-WK-001
    employer_id       TEXT NOT NULL REFERENCES employers(id),
    full_name         TEXT NOT NULL,
    nationality       TEXT NOT NULL,
    occupation        TEXT NOT NULL,
    passport_number   TEXT NOT NULL,
    date_of_birth     TEXT NOT NULL,
    passport_expiry   TEXT NOT NULL,
    documents_provided TEXT NOT NULL,              -- JSON list: which checklist items the synthetic set includes
    created_at        TEXT NOT NULL
);

-- ---------------------------------------------------------------- Leads and cases
CREATE TABLE IF NOT EXISTS leads (
    id            TEXT PRIMARY KEY,
    profile_id    TEXT NOT NULL,                   -- first MOCK-LI profile seen for this person
    full_name     TEXT NOT NULL,
    company       TEXT NOT NULL,
    email         TEXT NOT NULL,
    email_norm    TEXT NOT NULL UNIQUE,            -- lower-cased, trimmed: the duplicate key
    employer_id   TEXT REFERENCES employers(id),
    score         INTEGER,
    score_reasons TEXT,                            -- JSON list
    status        TEXT NOT NULL DEFAULT 'lead_imported',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id            TEXT PRIMARY KEY,                -- also the LangGraph thread_id
    lead_id       TEXT NOT NULL UNIQUE REFERENCES leads(id),
    employer_id   TEXT REFERENCES employers(id),
    state         TEXT NOT NULL,
    follow_ups_sent INTEGER NOT NULL DEFAULT 0 CHECK (follow_ups_sent BETWEEN 0 AND 2),
    flags         TEXT NOT NULL DEFAULT '[]',      -- JSON list, e.g. injection_attempt
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS opt_outs (
    email_norm  TEXT PRIMARY KEY,
    reason      TEXT,
    created_at  TEXT NOT NULL
);

-- ---------------------------------------------------------------- Email (outbox pattern + mail catcher)
CREATE TABLE IF NOT EXISTS outbox (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key  TEXT NOT NULL UNIQUE,         -- lead_id + email_type + sequence_number
    lead_id          TEXT NOT NULL,
    employer_id      TEXT,
    email_type       TEXT NOT NULL,
    sequence_number  INTEGER NOT NULL,
    to_addr          TEXT NOT NULL,
    subject          TEXT NOT NULL,
    body             TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed', 'blocked')),
    attempts         INTEGER NOT NULL DEFAULT 0,
    last_error       TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT,
    -- provenance (app/writer.py): who wrote this email, and how it was checked
    source           TEXT,                         -- template | <llm>:<model> | fallback:<reason>
    model            TEXT,                         -- model id when a model was called
    prompt_sha256    TEXT,                         -- SHA-256 of system instruction + prompt sent to the model
    output_sha256    TEXT,                         -- SHA-256 of the raw model output
    parts            TEXT,                         -- JSON: [{by: code|template|faq|ai, label, text, block}]
    steps            TEXT                          -- JSON: [{step, by: code|AI, result}] ("How this reply was made")
);

CREATE TABLE IF NOT EXISTS mail_messages (           -- the local mail catcher: nothing leaves the sandbox
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    idempotency_key  TEXT NOT NULL UNIQUE,         -- a second send with the same key is ignored
    direction        TEXT NOT NULL CHECK (direction IN ('outbound', 'inbound')),
    from_addr        TEXT NOT NULL,
    to_addr          TEXT NOT NULL,
    subject          TEXT NOT NULL,
    body             TEXT NOT NULL,
    employer_id      TEXT,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (           -- F5 memory (relational copy; Chroma holds the vectors)
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    employer_id  TEXT NOT NULL,
    case_id      TEXT,
    role         TEXT NOT NULL CHECK (role IN ('agent', 'client', 'system')),
    text         TEXT NOT NULL,
    created_at   TEXT NOT NULL
);

-- ---------------------------------------------------------------- Qualification and human review
CREATE TABLE IF NOT EXISTS qualifications (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      TEXT NOT NULL,
    score        INTEGER NOT NULL,
    outcome      TEXT NOT NULL,                    -- declined | human_review | qualified
    checks       TEXT NOT NULL,                    -- JSON: each check's points and result
    reasons      TEXT NOT NULL,                    -- JSON: plain-English reasons
    created_at   TEXT NOT NULL,
    facts        TEXT,                             -- JSON: the facts used, each with its source (code/AI/reviewer)
    decided_by   TEXT,                             -- hard_decline | escalation | score
    actor        TEXT                              -- who ran it (agent, or the reviewer for an edit)
);

CREATE TABLE IF NOT EXISTS review_items (
    id           TEXT PRIMARY KEY,
    case_id      TEXT NOT NULL,
    kind         TEXT NOT NULL,                    -- qualification | form_approval | tough_case
    status       TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'edited')),
    payload      TEXT NOT NULL,
    decided_by   TEXT,
    decision_note TEXT,
    created_at   TEXT NOT NULL,
    decided_at   TEXT,
    decision     TEXT,                             -- approve | reject | edit | resume | confirm_opt_out | resolve
    thread_id    TEXT                              -- LangGraph thread of a paused approval (qualification)
);

-- ---------------------------------------------------------------- Documents and forms
CREATE TABLE IF NOT EXISTS documents (
    id             TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL,
    employer_id    TEXT NOT NULL,
    worker_id      TEXT,
    doc_type       TEXT NOT NULL CHECK (doc_type IN ('passport', 'offer_letter', 'qualifications', 'photo')),
    filename       TEXT NOT NULL,
    encrypted_path TEXT NOT NULL,                  -- Fernet-encrypted file on disk
    extracted      TEXT,                           -- Fernet token of JSON: field -> {value, confidence, source}
    flags          TEXT NOT NULL DEFAULT '[]',
    created_at     TEXT NOT NULL,
    sha256         TEXT,                           -- of the original bytes (the file itself is only stored encrypted)
    size_bytes     TEXT,
    mime           TEXT,
    checks         TEXT,                           -- JSON list: {check, result pass|fail|needs_human, reason} (no personal values)
    uploaded_by    TEXT,
    superseded_by  TEXT                            -- a newer document of the same type for the same worker
);

-- A person's decision on a needs_human document check (M5). A failed check cannot be overridden.
CREATE TABLE IF NOT EXISTS check_overrides (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      TEXT NOT NULL,
    worker_id    TEXT,
    document_id  TEXT,                             -- NULL for the per-worker consistency check
    check_name   TEXT NOT NULL,
    result       TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    actor        TEXT NOT NULL,
    note         TEXT NOT NULL,
    basis        TEXT,                             -- documents the decision was made on (consistency)
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS form_fields (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id          TEXT NOT NULL,
    worker_id        TEXT,
    field            TEXT NOT NULL,
    value            TEXT,                         -- Fernet token; NULL when not found: never guessed
    source_document  TEXT,
    confidence       REAL,
    flagged          INTEGER NOT NULL DEFAULT 0,
    status           TEXT,                         -- verified | needs_review | needs_info | confirmed | corrected
    source_detail    TEXT,                         -- which document / fact, and how it was read
    note             TEXT,                         -- JSON {why, ask}
    reviewed_by      TEXT,
    reviewed_at      TEXT,
    UNIQUE (case_id, worker_id, field)
);

-- ---------------------------------------------------------------- Officer call (M6)
-- Slots offered to an employer, one row per offer round (a no-show starts a new round).
CREATE TABLE IF NOT EXISTS call_offers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     TEXT NOT NULL,
    round       INTEGER NOT NULL,
    slots       TEXT NOT NULL,                     -- JSON list of ISO 8601 times (Gulf Standard Time, UTC+4)
    created_at  TEXT NOT NULL,
    UNIQUE (case_id, round)
);

-- The booked officer call. The idempotency key (case + round) is UNIQUE, like the outbox's, so a
-- retry or restart can never book twice; the slot is UNIQUE among active calls (no double booking).
CREATE TABLE IF NOT EXISTS officer_calls (
    id               TEXT PRIMARY KEY,             -- the MockVideo booking id, e.g. MOCK-CALL-001
    idempotency_key  TEXT NOT NULL UNIQUE,         -- <case_id>:officer_call:<round>
    case_id          TEXT NOT NULL,
    round            INTEGER NOT NULL,
    slot             TEXT NOT NULL,
    calendar_booking TEXT,
    link             TEXT NOT NULL,                -- sandbox placeholder link (.test domain)
    status           TEXT NOT NULL DEFAULT 'booked' CHECK (status IN ('booked', 'completed', 'needs_more_info', 'no_show')),
    decision         TEXT,                         -- completed: approve | reject (SIMULATION)
    outcome_by       TEXT,
    outcome_note     TEXT,
    booked_by        TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    outcome_at       TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS officer_calls_one_active_per_slot ON officer_calls(slot) WHERE status = 'booked';

-- What the officer asked for ("needs more info"): open until a reviewer records it as received.
CREATE TABLE IF NOT EXISTS officer_requests (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id      TEXT NOT NULL,
    call_id      TEXT,
    request      TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'received')),
    requested_by TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    received_by  TEXT,
    received_note TEXT,
    received_at  TEXT
);

-- ---------------------------------------------------------------- Calendar and video bookings
CREATE TABLE IF NOT EXISTS bookings (
    id          TEXT PRIMARY KEY,                  -- MOCK-CALL-001, ...
    kind        TEXT NOT NULL CHECK (kind IN ('calendar', 'video')),
    case_id     TEXT,
    slot        TEXT NOT NULL,
    attendee    TEXT,
    link        TEXT,
    created_at  TEXT NOT NULL
);

-- ---------------------------------------------------------------- Tamper-evident audit log
CREATE TABLE IF NOT EXISTS audit_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    actor      TEXT NOT NULL,
    action     TEXT NOT NULL,
    case_id    TEXT NOT NULL DEFAULT '',
    detail     TEXT NOT NULL DEFAULT '',
    prev_hash  TEXT NOT NULL,
    hash       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_case ON audit_log(case_id);
