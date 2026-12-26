# Architecture

Virza is one Python process: a FastAPI app with a plain HTML/JS front end, SQLite for state and the audit
log, ChromaDB for the FAQ and per-client memory, and LangGraph for the two human approval gates. Every
outside system (LinkedIn, email, calendar, video, the visa officer) is a local mock behind an interface.
The LLM (Gemini, or the offline FakeLLM) only drafts text and extracts facts. It decides nothing.

Design decisions are numbered D1–D57 in [DECISIONS.md](DECISIONS.md); this page shows how the parts fit.

## 1. Components

```mermaid
flowchart LR
  subgraph Browser["Browser (one window per role)"]
    UI["static/app.js<br/>Leads · Mail · Review · Case · Tracker<br/>Sandbox tools"]
  end

  subgraph App["FastAPI app (app/main.py)"]
    AUTH["auth.py<br/>login, sessions, role check<br/>on every endpoint"]
    subgraph Agent["Agent steps"]
      LEADS["leads.py<br/>F1 import, dedupe, score"]
      OUT["outreach.py<br/>F2 outbox, follow-ups,<br/>opt-out check"]
      CONV["conversation.py<br/>F3 replies"]
      KNOW["knowledge.py<br/>FAQ answers or handover"]
      FACTS["facts.py<br/>F6 fact extraction<br/>(code first, then AI)"]
      DOCS["documents.py · mrz.py<br/>F8 checks"]
      FORMS["forms.py<br/>F9 form filling"]
      SCHED["scheduling.py<br/>F10 officer call"]
    end
    subgraph Decide["Decided in code or by a person"]
      QUAL["qualification.py<br/>F6 score + rules"]
      WF["workflow.py · signoff.py<br/>LangGraph interrupt()<br/>(reviewer gates)"]
      REV["review.py<br/>F7 reviewer decisions"]
      OPT["optouts.py<br/>code rules + semantic check"]
    end
    subgraph Guards["Safety"]
      SAFE["safety.py<br/>injection screen, output guard"]
      PII["pii.py<br/>tokenise before any model call"]
      CRYPTO["crypto.py<br/>Fernet at rest"]
    end
    WRITER["writer.py<br/>email text: template + AI slot,<br/>provenance hashes"]
    AUDIT["audit.py · tracker.py<br/>hash-chained log, F11"]
  end

  subgraph Stores["Local storage (var/)"]
    SQL[("SQLite<br/>cases, outbox, review items,<br/>documents meta, audit log,<br/>LangGraph checkpoints")]
    CHROMA[("ChromaDB<br/>FAQ collection +<br/>one collection per client")]
    FILES[("var/documents<br/>encrypted files")]
  end

  subgraph Mocks["Mocks (app/mocks, nothing leaves the machine)"]
    LI["mock_linkedin"]
    MAIL["mail_catcher"]
    CAL["mock_calendar"]
    VID["mock_video"]
  end

  LLM["LLM provider<br/>Gemini or FakeLLM"]

  UI -->|HTTPS JSON, session cookie| AUTH --> Agent
  AUTH --> REV
  LEADS --> LI
  OUT --> WRITER --> SAFE
  OUT --> MAIL
  CONV --> SAFE
  CONV --> OPT
  CONV --> KNOW --> CHROMA
  CONV --> FACTS --> QUAL
  QUAL --> WF --> REV
  DOCS --> CRYPTO --> FILES
  FORMS --> REV
  SCHED --> CAL
  SCHED --> VID
  WRITER -.drafts only.-> LLM
  FACTS -.extracts only.-> LLM
  DOCS -.extracts only.-> LLM
  KNOW -.confirms a match only.-> LLM
  OPT -.can only raise to hold or stop.-> LLM
  PII -.before every call.-> LLM
  Agent --> SQL
  Decide --> SQL
  AUDIT --> SQL
  CONV --> CHROMA
```

**The dotted lines are the only routes to the model.** `qualification.py`, `workflow.py`, `signoff.py`,
`review.py`, the opt-out decision and the guards have no route to it. Tests check this from the source code
(`test_GATE_qualification_and_approval_have_no_route_to_the_llm`, `test_decision_modules_have_no_route_to_the_llm`).

## 2. One case, from discovery to the officer call

State lives in `cases.state`. Every move goes through `cases.set_state()`, which refuses any transition not
in the table in `app/cases.py` and writes an audit entry.

```mermaid
stateDiagram-v2
  [*] --> lead_imported: F1 import (duplicates removed)
  lead_imported --> outreach_sent: F2 first email (AI disclosed)
  outreach_sent --> follow_up_1: 3 days, no reply
  follow_up_1 --> follow_up_2: 3 more days
  outreach_sent --> conversation: reply
  follow_up_1 --> conversation: reply
  follow_up_2 --> conversation: reply
  conversation --> qualification: enough facts
  qualification --> declined: hard rule or score < 40
  qualification --> human_review: LangGraph interrupt
  human_review --> documents_requested: reviewer approves
  human_review --> declined: reviewer rejects
  documents_requested --> documents_checked: every item passes
  documents_checked --> documents_requested: a new failing document
  documents_checked --> form_filled: form complete
  form_filled --> form_approved: reviewer signs off (interrupt)
  form_filled --> documents_checked: sent back
  form_approved --> call_offered: 3 slots emailed
  call_offered --> officer_call_booked: employer picks a slot
  officer_call_booked --> closed_approved: officer (SIMULATION)
  officer_call_booked --> closed_rejected: officer (SIMULATION)
  officer_call_booked --> documents_requested: more information (request recorded)
  officer_call_booked --> call_missed: no-show
  call_missed --> call_offered: new slots
  declined --> [*]
  closed_approved --> [*]
  closed_rejected --> [*]
```

Not drawn: from **any** state, an opt-out moves the case to `outreach_stopped`, which is terminal for outreach.

## 3. What happens to one inbound email

```mermaid
sequenceDiagram
  autonumber
  participant E as Employer (simulator)
  participant C as conversation.handle_inbound
  participant O as optouts
  participant S as safety
  participant K as knowledge + Chroma
  participant W as writer + outbox
  participant F as facts
  participant Q as qualification + workflow
  participant M as mail catcher
  E->>C: reply email
  C->>C: record it for this client only (client_id set in code)
  C->>O: 1. opt-out check FIRST: code rules + offline semantic check
  alt clear opt-out
    O-->>C: outreach_stopped; nothing more is ever sent
  else unsure
    O-->>C: case held for the reviewer; nothing is sent
  end
  C->>S: 2. injection screen, before any model call
  alt instruction found
    S-->>C: ignored, flagged, tough-case item for a person, fixed safe reply
  end
  C->>O: 3. model second opinion on opt-out (stricter only, and at most a hold: a person decides, D56)
  C->>K: 4. each question: policy rule, FAQ match, or hand over to a person
  C->>W: 5. reply = template + checked AI part (PII tokenised for the model)
  W->>S: output guard: no guarantee, no legal advice, no other client's data, AI disclosure present
  W->>M: outbox row with a unique idempotency key, then delivery
  C->>F: 6. facts: code first, the model only for what code missed
  F->>Q: qualify in code; pause at the reviewer gate (interrupt)
```

## 4. Reliability

- **No duplicate email.** Every email is an outbox row with the key `lead:kind:sequence` under a UNIQUE
  constraint. Delivery marks the row sent; a crash between the two steps resends with the same key, and the
  mail catcher stores a key once.
- **Restarts.** Case state, review items and the outbox are in SQLite. The two human gates are LangGraph
  threads with a SQLite checkpointer, so a paused approval resumes after a restart
  (`test_restart_mid_case_resumes_at_every_pause_point_without_duplicate_email`).
- **Model failures.** Calls retry with backoff (`retry.py`); a final failure uses the template text or hands
  over, and flags the case. The app never crashes on a model error.
- **Follow-ups.** The counter is in code; a third follow-up cannot be queued.

## 5. Where the code is

| Area | Files |
|---|---|
| Web app and API | `app/main.py`, `app/auth.py`, `static/` |
| Leads and outreach (F1, F2) | `app/leads.py`, `app/outreach.py`, `app/writer.py`, `app/provenance.py` |
| Conversation and memory (F3, F5) | `app/conversation.py`, `app/knowledge.py`, `app/memory.py`, `app/vector_store.py`, `app/embeddings.py` |
| Qualification and review (F6, F7) | `app/facts.py`, `app/qualification.py`, `app/workflow.py`, `app/review.py` |
| Documents and form (F8, F9) | `app/documents.py`, `app/mrz.py`, `app/samples.py`, `app/forms.py`, `app/signoff.py` |
| Officer call and tracking (F10, F11) | `app/scheduling.py`, `app/tracker.py`, `app/audit.py` |
| Safety and privacy | `app/safety.py`, `app/optouts.py`, `app/pii.py`, `app/crypto.py` |
| Integrations | `app/interfaces.py`, `app/providers.py`, `app/mocks/`, `app/llm.py` |
| Data | `data/rules/`, `data/faq/`, `data/seed/`, `data/optouts/`, `data/eval/`, `data/forms/` |
| Sandbox tools | `app/simulator.py`, `app/demo_path.py`, `app/demo_reset.py`, `scripts/` |

## 6. Future integrations (not built: future)

> **Not built: future.** None of the three items below exists in this repository. They are
> written down so the design leaves room for them; nothing here is a claim about the prototype.

```mermaid
flowchart LR
  subgraph future["Not built: future"]
    LS1["LinkedIn Lead Sync<br/>(consented Lead Gen Form leads)"]
    LS2["Zoho CRM"]
    LS3["Website form"]
    MCP["Virza MCP server<br/>read-only, role-checked"]
    OCA["Officer-call assistant<br/>brief · transcript · summary"]
  end
  subgraph today["Virza today (built)"]
    LI["Lead intake<br/>(dedupe, score)"]
    DB[("Cases, review items,<br/>audit log")]
  end
  LS1 & LS2 & LS3 -->|LeadSource interface| LI
  MCP -->|read only| DB
  CP["Copilot / Claude"] --> MCP
  OCA -->|"facts marked AI-extracted · verify"| OF["Officer (human)"]
  OF -->|decides| DB
```

**1. More lead sources behind `LeadSource` (not built: future).** Today `providers.lead_source()` returns
`MockLinkedIn`. A real source is one more class with the same `fetch_profiles()` method
(`app/interfaces.py`); lead intake, de-duplication, scoring and outreach do not change.
- **LinkedIn Lead Sync:** only leads who filled in one of BVS Global's own Lead Gen Forms and consented
  there. It needs LinkedIn's approval for API access and a verified company page. No scraping, no people
  search, no automated messages on LinkedIn.
- **Zoho CRM:** contacts that BVS Global already holds, read through the CRM's API.
- **Website form:** the employer's own enquiry on the BVS Global site.

Each lead keeps its source, so an opt-out or a deletion request can be traced back and honoured.

**2. Virza as an MCP server (not built: future).** A small Model Context Protocol server would let staff ask
Copilot or Claude about their work, through read-only tools such as `get_case_status(case_id)` and
`list_my_pending_reviews()`. Every call signs in as the staff member and goes through the same role check as
the web app (`require_role`), so an officer sees only what an officer may see, and every call is audited.
**Approvals, rejections, sign-offs, overrides and opt-out decisions are never available through MCP;** they
stay in the web app, made by a signed-in person (D51).

**3. Officer-call assistant (not built: future).** Support around the officer call, never instead of it:
- **Before the call:** a brief from the case record (qualification, documents, form, open flags).
- **During the call:** a transcript, only after every participant has been told and has agreed to the
  recording.
- **After the call:** a summary. Any fact that changes the case is marked **"AI-extracted · verify"** and the
  officer confirms or corrects it, exactly like the reviewer does today (D54). Nothing is applied unverified.

The officer call itself stays a conversation between people. Voice AI would be used only for disclosed,
low-stakes tasks: appointment reminders, rescheduling and chasing missing documents. Each such call says
at the start that it is an automated assistant, and an opt-out ("don't call me again", or any opt-out
by email) stops all calls as well as emails.
