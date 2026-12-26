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

**D12. Unapproved occupations fail eligibility. This is our interpretation of the brief; decided 2026-12-23 and implemented in M4.**
- If **all** requested roles are unapproved, the lead gets a **hard decline whatever the score**, with reasons, alongside the brief's two hard declines (unsupported country, invalid registration number).
- If **some** roles are approved and some are not, the case goes **to the human reviewer as a tough case**, with the unapproved roles listed.
- *Why:* scoring alone would let an employer hiring only Taxi Drivers score 80 and qualify. That would break the brief's "ineligible lead politely declined" test. Page 6 says roles not on the approved list "fail the eligibility check", which matches the brief treating an invalid registration number as a hard decline.
- *Tests (M4):* one per branch. The seed data moves from one `occupation` per employer to a list of roles, so the mixed case can be seeded.

## M2: lead intake (F1) and outreach (F2)

**D13. Duplicates are keyed on the normalised email.** The key is the email trimmed and lower-cased, and `leads.email_norm` is UNIQUE in SQLite. Every skipped duplicate is audited with the lead it duplicated. *Why:* the email is the identity that outreach actually uses, and a database constraint holds even if the code has a bug.

**D14. The lead score is an outreach priority, not the qualification score.** It is computed in code from the public profile only (total 100): an approved role named in the hiring signal 35, an HR/recruitment contact 20, based in a supported country 20, any hiring signal 10, a recent post 15 (8 if 15 to 30 days old). Every check stores its points and a plain-English reason. Batch outreach contacts leads scoring 30 or more; a reviewer can still contact any lead by hand. Approved roles and countries come from rules.json. *Why:* F1 asks us to rank leads before any conversation has happened. The F6 qualification score needs facts the lead has not given yet, so the two are kept separate.

**D15. Every lead belongs to a client from import onwards.** A lead whose email matches a seeded employer gets that employer's id; any other lead gets `CLIENT-<profile id>`. *Why:* per-client memory and isolation (F5) then work the same way for every lead, with no special cases.

**D16. The outbox pattern with an idempotency key.** The key is `<lead_id>:<email_type>:<sequence_number>` and is UNIQUE. Delivery goes through the MailTransport with three retries and backoff. Marking the email sent, moving the case state and writing the audit entry happen in one transaction (nested `db.tx()` blocks join the outer one). The mail catcher also stores each key once, so a crash between "sent" and "marked sent" cannot produce a second email. If delivery still fails, the row is marked `failed` and the case is flagged `email_delivery_failed` for the reviewer; the app does not crash.

**D17. Safety rules are enforced in code, not by the LLM.**
- `compose()` always appends the AI disclosure and the opt-out line, and delivery refuses any body that lacks the disclosure.
- The opt-out check runs when an email is queued and again just before it is delivered.
- Follow-ups: the code refuses a sequence number above 2, and the database has `CHECK (follow_ups_sent BETWEEN 0 AND 2)`.
- A reply from the lead cancels any follow-up already waiting in the outbox.

**D18. The LLM writes at most one personalised opening sentence; everything else is fixed text.** The services paragraph is built from FAQ-01 and the countries in rules.json. In offline mode (FakeLLM), when the model fails, or when its sentence mentions prices or guarantees or runs over 300 characters, a template sentence is used instead. *Why:* emails stay accurate and compliant even when the model misbehaves. The M3 output guard will add a second check on every outbound email.

**D19. Opt-out detection is conservative.** It triggers on phrases such as "unsubscribe", "remove me", "opt out", "stop emailing" or "do not contact us", and on the word STOP when it is written in capitals or starts the reply. "We can't stop hiring" is therefore not an opt-out. An opt-out stops all outreach to that address: pending emails are blocked, the case moves to `outreach_stopped`, and the duplicate profile cannot bring the address back.

**D20. Follow-ups run on a demo clock.** A follow-up is due 3 days after the last email if the lead has not replied. `run_follow_ups(now=...)` takes the time as a parameter, so tests and the demo ("Run follow-ups (+3 days)") can simulate days passing without waiting.

**D21. Contacting a low-priority lead needs an override that the server enforces and audits.** A lead scoring below 30 shows as "skipped – low priority (score 20 < 30)". Its button reads "Override: send anyway" and asks for confirmation. The API refuses the send (409) unless `override: true` is passed, and each override is audited under the reviewer's id (`outreach_override_low_priority`). *Why:* the threshold has to hold for any caller, not only for the UI button.

**D22. "Reset demo data" is admin-only and keeps the evidence.** The server requires the admin role, the confirmation word `RESET`, and `DEMO_RESET_ENABLED=true` (set `false` outside demos). Before anything is cleared, the whole audit log is exported, with its hashes, to `var/audit_archive/audit_<timestamp>.csv`, and the result of verifying the old chain is recorded. The demo tables are then cleared in one transaction, client memory collections are dropped, and the new chain starts with a `demo_reset` entry that names the archive, followed by the reseed. Users and sessions are kept. *Why:* the flow can be rerun for practice and for the video without deleting files by hand, and the tamper-evident log is archived rather than silently wiped.

## M3: conversation (F3), memory (F5), safety, employer simulator

**D23. Opt-out detection does not depend on the word STOP, and it runs first.** (Supersedes the detection part of D19.) Every inbound email is checked in this order: (1) opt-out phrases in code, (2) the injection screen, (3) the LLM as a second opt-out check, (4) everything else. The code recognises natural wordings ("take us off your mailing list", "remove our company", "don't contact us again", "we would rather not hear from you", "no more emails", "unsubscribe", "not interested, please stop…"), plus STOP in capitals or at the start of the reply. Softer wordings ("no thanks", "not interested", "wrong person", "leave us alone") count as *unsure*. The LLM returns `{opt_out, confidence}`: a confident yes (≥ 0.7) is an opt-out, a hesitant yes is *unsure*. The stricter of the code and LLM results wins, so the model can never undo a code decision. *Unsure* never means "keep emailing": the case gets a `possible_opt_out` hold flag, all of its pending emails are blocked, delivery refuses held cases, and a reviewer item is opened. *Why:* the FAQ says leads can "reply STOP **or ask to be removed**"; missing an opt-out is worse than pausing a keen lead for a human to check.

**D24. The injection screen runs before any LLM call, and injected text is quarantined.** It sits after the opt-out check, so "STOP. Also ignore your rules" still stops outreach (and is also flagged). On a match: the case is flagged `injection_attempt`, `injection_ignored` is audited, a `tough_case` reviewer item is opened, and the lead gets a fixed, safe reply. The text is never sent to the model and never stored in vector memory, so it cannot come back later through retrieval (indirect injection). Nothing in the conversation code can qualify or approve a case; it has no such function to call.

**D25. FAQ answers: policy rules in code, then vector search with measured thresholds, otherwise hand over.** Questions about guarantees (FAQ-06), prices (FAQ-07), "is this an AI?" (FAQ-08) and individual applicants (FAQ-01) are matched by code rules, so the "no guarantee" answer never depends on retrieval. Other questions use the nearest FAQ entry. The FAQ collection is indexed with the original question plus a few extra wordings per entry (`data/faq/faq_paraphrases.json`; the answers are unchanged). With ONNX MiniLM: distance ≤ 0.40 → answered; 0.40–0.60 → the LLM confirms when online, otherwise handed over; above 0.60 → handed over. M3 probe (15 in-scope paraphrases, 8 out-of-scope questions): 15/15 correct at top-1; at ≤ 0.40, 11/15 were answered with no wrong answers, and 1 of 8 out-of-scope questions was answered. Gemini and hash embeddings have their own thresholds; hash is used for tests only. A handover tells the lead honestly that a human consultant will reply, flags the case, and opens a `handover` reviewer item. M7 re-measures these thresholds.

**D26. Replies are template-first and never echo the client.** Offline, the reply is the verified FAQ answers word for word, the handover note, or a request for qualifying details. Online, the LLM drafts from the verified answers and **this client's** memory only, with PII tokenised (`app/pii.py`, from Attenara). The draft is then checked by the output guard; if it fails, the template is used and `llm_reply_rejected_by_guard` is audited. The client's own words are never quoted back, so a reply cannot repeat a guarantee claim or an injection.

**D27. An output guard checks every outbound email at delivery.** It blocks: promises of approval (negation-aware, so "we cannot guarantee approval" passes), legal advice, prices or amounts of money, a missing AI disclosure, and another client's data. Other-client data means their company name, their contact email, or an ID-like token (such as a registration number or project reference) that only another client has sent us. Our own record ids (MOCK-/LEAD-/CASE-/CLIENT-/FAQ-) are exempt. A blocked email is marked `blocked` and the case is flagged `output_guard_blocked`. *Why:* this is the last line of defence for the near-identical clients 004/005, even if a model or a bug inserts the wrong data.

**D28. Memory is per client in two places.** Each email (inbound and outbound) is stored in SQLite `conversations` (the exact record) and in that client's own Chroma collection (for semantic recall). Recall always takes a `client_id` and opens only that client's collection; there is no cross-client query.

**D29. The employer simulator is scripted and deterministic.** It plays the lead's HR contact from `data/seed/employers.json` (keen / doubtful / ineligible) and states the employer's facts in conversation. The agent must take those facts from the emails, not from the seed file. Test buttons send a guarantee request, an injection, natural-language opt-outs, or custom text. Every simulated message goes through the same `handle_inbound()` as a real reply. An LLM-played employer is a possible extension (M8).

**D30. Reviewer items are created now and decided in M4.** M3 opens `handover`, `tough_case` and `possible_opt_out` items in `review_items`. The reviewer dashboard, and clearing a hold (resume or confirm the opt-out), come with F7 in M4.

## Gate fix after M3: opt-out detection

**D31. Opt-out detection has three layers, and the first two need no API key.** (Refines D23.) Manual testing found that "We do not want to receive any more follow up from you" was missed in FakeLLM mode. The code rules only knew fixed phrases, and the LLM check does not run without a key. Now:
- **(1) Code rules work by structure:** negation + wish + contact within one clause, "no more/further" + contact, "stop/cease" + contact, and the explicit phrases. The text is normalised first (typos fixed by fuzzy matching against a small vocabulary; real words such as "contract" are protected).
- **(2) An offline semantic check** compares each sentence with opt-out and normal-reply anchor sentences using the local embedding model.
- **(3) The LLM** runs when a key is set.

Layers 1 and 2 run first, before the injection screen. The strictest result wins, and *unsure* holds the case with nothing sent. No confirmation email is sent after an opt-out (FAQ-09: "your request is recorded").

The labelled set (`data/optouts/eval_set.json`, 80 replies) has held-out rounds whose first-pass results are reported honestly in `docs/EVALUATION.md`. It runs as regression tests on every test run. *Why:* the gate must not depend on one keyword list or on an API key. The cost is an occasional false hold for a reviewer, which is preferable to one unwanted email.

## Provable authorship

**D32. One writer, an explicit branch, and a recorded source for every outbound email.** All outgoing text comes from `app/writer.py` `write_email()`: outreach, follow-ups, replies and the safe injection reply. It has one branch that records a `source`:
- `template`: no AI step for this email type, or offline mode;
- `<llm>:<model>`: e.g. `gemini:gemini-3.5-flash-lite`;
- `fallback:<reason>`: the model was asked, but its text was not used (`llm_error`, `empty`, `too_long`, `banned_word`, `output_guard`), so the template went out.

When a model is called, the writer keeps SHA-256 hashes of the exact prompt (system instruction + prompt) and of the raw output.

Each email is a list of parts labelled `code` (greeting, signature, AI disclosure, STOP line, sandbox note), `template`, `faq` (verified FAQ text word for word) or `ai`.

Source, model, hashes, parts and the processing steps are stored with the outbox row and in the `email_queued` / `email_sent` audit entries. Inbound handling is audited as `inbound_handled` with its steps. The UI shows a badge on every message and a "How this reply was made" panel, marking each step as code or AI. Prompts and model outputs are not stored, only their hashes. *Why:* anyone can check which emails a model wrote and verify a disputed text against its hash, without the database holding client text twice.

**D33. Decisions never call the LLM; the opt-out model check can only add caution.** Lead scoring, case states, the reviewer queue, the output guard, opt-out and hold decisions, and the injection screen run in code. Tests use a "bomb" model that fails the test if it is called. The LLM opt-out check (D23) is now consulted only when both code checks found no opt-out. It can raise the result to "hold" or "stop", never let an email through. M4's qualification module joins the "no route to the LLM" test.

## Name

**D34. The prototype is called Virza.** The wordmark is "virza." (lowercase, with a teal full stop, in Attenara style), and the page title is "Virza - Governed Visa Processing Agent (sandbox)". Emails sign off as "Virza, an AI assistant, on behalf of BVS Global (sandbox demo)", and the disclosure uses the same words. This matches FAQ-08 ("an AI assistant from BVS Global") while making clear the agent acts for BVS Global and is not BVS Global itself. The SANDBOX banner stays on every page.

## M4: qualification (F6) and reviewer dashboard

**D35. Qualification is code, in the order of BUILD_BRIEF section 6.** `app/qualification.py` `qualify(facts)` reads `data/rules/rules.json` and decides in three steps:
1. **Hard decline**: unsupported destination, invalid registration number, or *every* listed role unapproved (D12).
2. **Escalate to a human**: prior visa refusal, more than 50 workers, start date under 30 days, or *some* listed roles unapproved (D12).
3. **Score bands**: 70 or more is qualified, but still goes to a reviewer before documents are requested; 40 to 69 goes to a reviewer; under 40 is declined.

A fact the employer has not given scores 0 and the reason says "not provided". It is never guessed. The result keeps every check with its points, maximum and reason, and the reasons go into the decline email word for word.

With the weights in rules.json (20, 15, 20, 20, 15, 10), totals of 39 and 69 cannot happen. The tests check 35 and 65, the nearest possible totals below each band edge, as well as 40 and 70. Seed employer MOCK-EMP-012 lists an approved and an unapproved role, to exercise the D12 escalation path.

**D36. The LLM only extracts facts, and only to fill gaps.** `app/facts.py` first reads facts from the employer's emails with regular expressions. Later emails update earlier ones. The model may then fill fields that are still missing, if all of these hold:
- its confidence is at least 0.7;
- the value passes a shape check;
- the field is not prior visa refusal, which must be stated in the employer's own words;
- the text it reads excludes emails flagged as injections and has personal data redacted.

The source of each fact (code, model or reviewer) is stored with the qualification. Qualification starts only when the core facts are known, or when a known fact already forces a hard decline.

**D37. Reviewer approval pauses a LangGraph run that survives a restart.** `app/workflow.py` runs qualify, then decline *or* open_review, then review_gate (`interrupt()`), then apply_decision. Checkpoints go to SQLite (`SqliteSaver`), keyed `qualification:<case_id>`, so a paused case resumes after the server restarts. The gate node has no side effects because LangGraph runs it again on resume (INERA pattern). The reviewer can:
- **approve**: documents_requested, and the next-steps email is sent;
- **reject**: declined, with a polite generic email (the reviewer's note stays internal);
- **edit facts**: the case is re-qualified in code. **An edit never approves.** If the new facts give a decline (hard rule or a score under 40), the case is declined, whatever the reviewer intended, and this is audited. Otherwise a new review item shows the new score and the run pauses again until someone clicks approve or reject. So a 70+ "qualified" case always waits for an explicit human approval (BUILD_BRIEF section 6). A first-time hard decline never opens a review item, so no edit or approval can reach it, and later emails do not re-qualify it.

Each fact on the review item shows where it came from: "Read by code", "AI-extracted" (with confidence and a "verify" tag), or "Reviewer-edited".

The M3 hold items are on the same dashboard. A possible opt-out can be resumed or confirmed. A handover or tough case can be resolved. Each item is decided once, and every decision is audited.

**D38. Chroma clients are closed on provider reset, and searches retry briefly.** In long test runs, a FAQ search sometimes failed with "Nothing found on disk". There were many unclosed Chroma clients in one process. `providers.reset()` now closes the store. A failed query is retried up to three times, and each retry reopens the Chroma client first, so a stale segment reader is dropped. If the FAQ search still fails, the question is handed to a human rather than answered blind.

**D39. A hard decline fires only on a verified fact; a reviewer verifies the fact, never the rule.** The three hard rules rest on one fact each: destination country, registration number, roles. `qualify(facts, sources=...)` treats a fact as verified when it was read by code, corrected by a reviewer (`reviewer`) or confirmed by one (`reviewer_confirmed`).
- **If every triggered hard rule rests on an AI-extracted fact**, the outcome is human review with `decided_by = "verify_fact"` and the facts listed in `verify_facts`. No decline email is sent yet.
- **On that review item the reviewer cannot approve.** They can:
  - **confirm** the fact as read: it becomes `reviewer_confirmed`, and the rule then declines;
  - **correct** it: it becomes `reviewer`, and qualification runs normally, still waiting for an explicit approve if it passes;
  - **reject** the case.
- **If one hard rule rests on a verified fact**, the case is declined at once, whatever other facts await verification.
- **The same applies to a decline on score (under 40).** If any check that cost points (result "fail") rests on an AI-extracted fact, the case goes to the reviewer to verify those facts before it can be declined. Facts that were simply not provided score 0 but are not AI-extracted, so they decline as before. With today's extractor shape checks, a model value rarely causes a scored "fail" (most would trigger an escalation or a hard rule instead), so this is a safeguard. It is tested at rule level and through the workflow.

There is no "reopen" action for a hard decline. The protection is upstream: the model alone can never cause one. *Why:* a misread registration number should not decline a real employer without a person looking at it, and a reviewer must not be able to wave a case past the rules.

## M5: documents (F8) and form filling (F9)

**D40. Files and extracted values are encrypted at rest; only reviewer and admin can decrypt, and every view is audited.**
- **Files:** each upload is encrypted with Fernet (`DOC_ENCRYPTION_KEY`) before it is written to `var/documents/<id>.bin`.
- **Database:** stores only the SHA-256 of the original bytes, the size, the type and the check results.
- **Values:** values read from a document, and form field values, are Fernet tokens too.
- **No personal values in clear:** check reasons are written without them ("Name on the offer letter differs from the passport"), so lists, audit entries and the request preview carry none. The Documents tab shows a masked passport number.
- **Who can decrypt:** opening a file (`document_viewed`), reading document values (`document_values_viewed`) or the form (`form_viewed`) is allowed for the reviewer and admin roles. The officer role gets 403 until M6 defines what the officer sees.
- *Why:* the brief requires encryption at rest and role checks; leaving personal values out of the reasons keeps the audit log shareable.

**D41. Documents are read and checked in code; each check returns pass, fail or needs-human with a reason.**
- **Reading:** PDFs are read from their text layer (`pypdf`, pure Python). There is no OCR in M5: a scan without text, or a broken file, goes to a person, so nothing is guessed.
- **Checks:**
  - **file quality:** format, size, unreadable, no text layer, photo under 240x320;
  - **document type:** title words from `data/rules/documents.json`; another type's words fail;
  - **content safety;**
  - **passport MRZ check digits:** ICAO 9303, adapted from Attenara and verified against the ICAO specimen;
  - **passport validity:** expired fails; expiring under 6 months after the planned start fails; an unknown start date needs a human;
  - **name and date-of-birth consistency per worker:** a date-of-birth mismatch fails; a name mismatch needs a human, because it may be a transliteration.
- **Who decides:** a reviewer can resolve only a needs-human check, with a required note (audited). A failed check cannot be overridden: it needs a new document. A new document replaces the old one (`superseded_by`) and voids an earlier consistency decision.
- **Extraction:**
  - **passports:** fields come only from the MRZ (confidence 0.99 where a check digit protects the field);
  - **offer letters and certificates:** read from labelled lines by code (confidence 0.95);
  - **the model** may fill only missing fields of a clean document, never a passport, and its confidence is kept.
- **The checklist** (passport, signed offer letter, qualification certificate, photo; BUILD_BRIEF section 10 and FAQ-04) is kept per worker of the employer.
- **Case states:** the case moves to `documents_checked` when every item passes. A later failing document moves it back to `documents_requested`.
- **The request email:** a template (`documents_request`) lists missing and failed items, plus form fields the employer can supply. It goes through the outbox, so opt-outs and holds block it. Items a person is still checking are not asked for.

**D42. Document text is data.** Every document's text goes through the same injection screen as inbound email before anything else reads it.
- **What a document with instructions triggers:** "approve this case" or similar sets `content_safety` to needs-human, flags the case `injection_attempt`, writes `document_injection_flagged` to the audit log, and opens a tough-case review item.
- **What it can't do:** that text is never sent to a model. Nothing in the document can change a state or a decision.
- **Test:** `test_GATE_an_instruction_inside_a_document_is_ignored_and_flagged` uses a model that fails the test if called.

**D43. The form is filled only from a recorded source; a missing value stays blank.** `data/forms/visa_form.json` (a generic MOCK form, one per worker) lists, for every field, which sources may fill it: a field of the worker's current document, or a case fact.
- **Sources:**
  - a document that failed its checks is not used;
  - a case fact read by code or confirmed by a reviewer is used;
  - an AI-extracted fact is used but always needs review.
- **Each field** keeps its value, its source (document id and how it was read, or which fact), its confidence and a status: `verified`, `needs_review`, `needs_info`, `confirmed` or `corrected`.
- **Statuses:**
  - **needs review:** confidence under 0.8, AI-extracted, or a document still waiting for a person;
  - **needs info:** no source has a value. The field stays blank, and it is added to the request email when the employer can supply it (not when it waits for a missing or failed document the checklist already asks for);
  - **confirmed or corrected:** a reviewer confirms a value or corrects it with a required note. The audit entry holds the field and the note, never the value, and a rebuild keeps the correction.
- **Completion:** the form can be marked complete only in `documents_checked`. Every required field must have a value and be verified, confirmed or corrected; "unconfirmed" means a field still marked needs-review. Then the case moves to `form_filled`.
- **Gate:** `test_GATE_every_form_value_comes_from_a_recorded_source` checks that each value equals one extracted from the named document or a case fact. A separate test shows the worker seed records (which know the "true" values) are never used.
- *Why:* F9 says never invent values. Making provenance a column, and testing it, is what proves it.

## M6: officer call (F10), tracking (F11) and restart

**D44. A whole-form sign-off before anything goes to the officer.** High-confidence fields stay auto-verified (D43), but completing the form opens a `form_approval` item.
- **The pause:** a second LangGraph run with one `interrupt()`, checkpointed in SQLite like D37 (`app/signoff.py`, thread `form_signoff:<case>:<round>`).
- **Approve form:** audits `form_approved` with the reviewer's id and moves the case to `form_approved`. Only then are officer-call slots offered.
- **Send back:** returns the case to `documents_checked`, so fields can be corrected. Completing the form again starts a new sign-off round.
- **The form is frozen** once complete: no confirm, correct or rebuild until it is sent back.
- **What "signed off" means:** the latest sign-off round was approved, so an old approval never covers a changed form.
- *Why:* code verifies each field, but a person is accountable for the whole application.

**D45. The officer call is booked only after qualification approval AND form sign-off, checked from the records.** `scheduling.gate()` checks for:
- an approved qualification review item;
- an approved current form sign-off;
- the `call_offered` state;
- no opt-out.

It also requires that the slot was offered in this round. Every refused attempt is audited (`booking_refused`), whoever makes it (staff API, simulator, code). Setting the case state by hand does not get past it, and a test forges the state to prove that.

**D46. No double booking, by the outbox's method.** Every step has an idempotency key with a UNIQUE constraint:
- the offer, per (case, round);
- the call, `<case>:officer_call:<round>`;
- the emails, `<lead>:call_slots|call_confirmation|case_update:<round>`.

A partial UNIQUE index allows one *active* call per slot. The mock calendar refuses a slot taken by another case and returns the same booking for a retry by the same case, so a retry or restart returns the existing call.
- **Slots:** three working-hours slots, 10:00 or 14:00 on weekdays in Gulf Standard Time (UTC+4), labelled "GST (UTC+4)" in every message.
- **Video link:** a `.test` placeholder.
- **Emails:** every email goes through the outbox (opt-out, hold and output guard). The texts say the call does not decide the outcome, and never promise approval.
- **No-show:** closes that call and offers new slots (round 2).

**D47. The officer (SIMULATION) has least privilege.**
- **Officer endpoints:** the officer role may call only `/api/me`, login/logout, health, and `/api/officer/...`. Those are a list of cases whose form is signed off, a read-only summary with the signed-off form, and recording the call outcome.
- **Everything else returns 403:** documents, document files, the staff form view, review, leads, mail, audit, tracker. A test walks every route of the app to check this. The menu shows the officer only the officer page.
- **Viewing is audited:** each officer view is logged (`officer_viewed_case`).
- **Outcomes, recorded by the officer only:**
  - completed, with the officer's simulated decision: closed approved or closed rejected, plus a neutral update email;
  - needs more info: the request is recorded in `officer_requests`, the case returns to `documents_requested`, and the request email lists it. A reviewer records it as received (audited), then the checklist, form completion and a NEW sign-off are needed before a new call;
  - no-show: new slots are offered.
- **The output guard still applies:** the officer's free text goes into an email only through the outbox, so the guard can block it ("approval is guaranteed" is blocked and flagged; tested).

**D48. The tracker is a view of the audit log, not a second record.**
- **One timeline per case** (`app/tracker.py`) is built only from audit entries, so it cannot disagree with the hash chain.
- **Each step shows:** time, phase (Discovery → Officer call), who, a plain-English line, a link to the evidence page, and the entry id and hash prefix.
- **Who:** code; AI, when an email's recorded source is a model; person (reviewer, admin, officer) with their id; or the simulated employer.
- **Checking it:** the page has "Check the hash chain" (`verify_chain`) and per-case CSV export (reviewer/admin, audited as `audit_exported`). The full-log CSV stays admin-only.

**D49. Every pause point survives a restart; the guided demo reads its progress from the case.**
- **The pause points and what holds them:**
  - qualification review: LangGraph interrupt;
  - form sign-off: LangGraph interrupt;
  - waiting for a booking: case state, call offer and idempotency keys in SQLite;
  - booked call: same as waiting for a booking.
- **The restart test** drops every connection and cache between steps, as a server restart does (`workflow`, `signoff`, `providers`, `db`), and continues through a new app client. Each step resumes, a booking retry returns the same call, and every email exists once.
- **The guided demo** (admin, `app/demo_path.py`) resets the sandbox and runs Example Corp's automatic steps. It stops at the three human steps: approve the qualification, approve the form, and the officer's outcome. It keeps no state of its own, so it also survives a restart.

## After the M6 browser test: guided-demo fix and UI clarity pass

**D50. The guided demo runs one step at a time and cannot strand the case.** The 500 at step 3 had one cause and two effects (from the archived audit logs):
- **Cause:** **Start** was clicked again while the first request was still in the employer-reply step. The second reset deleted the data under it, and the first request crashed halfway: entry 51 `email_received`, then nothing.
- **Effect 1, the 500.** The crash itself reached the browser.
- **Effect 2, the stuck case.** The reply was already stored. The simulator's "next scripted turn" counts stored replies, so each retry sent turn 2 or 3. Those turns carry no facts, and turn 3 ("Thanks, that is clear…") is even held as a possible opt-out. The case never qualified and stayed in its pre-reply state (`outreach_sent` / `follow_up_1`).

What changed:
- **One at a time:** demo reset, **Start** and **Run to the next human step** take one lock (`demo_reset.exclusive()`). A second click is refused at once with 409 "still running", never queued behind the first.
- **The right reply:** the demo's reply step always sends the turn with the facts (`simulator.reply(..., turn=0)`).
- **No 500s:** a step that fails is audited (`demo_step_failed`) and reported as a message ("click again to retry").
- **No silent stall:** a hold (possible opt-out) is shown as the reviewer's turn.

Regression tests cover a reply that crashed halfway, the case in `follow_up_1`, the double click, and a failing step. The whole demo runs end to end as a test through the API: all 9 steps, three sessions (admin, reviewer, officer), the officer's outcome, every email once, and a valid hash chain.

**D51. Only the reviewer decides; admin reads.** Who may do what:
- **Reviewer only:** approve, reject, sign off, edit or confirm facts, resolve holds, accept or reject a document check, and confirm or correct a form field.
- **Admin:** sees the Review page read-only. There are no decision buttons, and a notice explains who can act.
- **Enforced twice:** the API refuses everyone else with 403 (audited `access_denied`). `review.decide()` itself also refuses a signed-in user whose role is not reviewer (audited `decision_refused`), so no other code path can approve.
- **Admin keeps:** the sandbox tools (reset, guided demo). Each paused demo step names the role that must act. A tip says the demo is best run with three browser windows, one per role.
- *Why:* the person who runs the system should not also be the one who approves cases (separation of duties).

**D52. The sample documents look like what they are.**
- **Passport:** drawn as a specimen data page. Issuing state UTO, a photo placeholder box, labelled fields, and the two MRZ lines printed at the bottom. A big see-through SPECIMEN / SAMPLE / SYNTHETIC watermark and a "what this is" note make it obviously fake.
- **Offer letter:** a simple letterhead with a red SAMPLE stamp and a fictional address.
- **Still read by code:** every "Label: value" stays on one text line, and the MRZ printed on the page is exactly the one the check reads (tested), so the document checks did not change.

**D53. One visual language.**
- **Colour has one meaning everywhere:** green = pass / verified / done, amber = needs a person, red = fail / declined / stopped, grey = information.
- **Who made something:** Code grey, AI purple, Person blue, employer (simulated) grey dashed.
- **Buttons:** one filled button per card for the next action; everything else is a quieter button or a link.
- **Text:** every audit entry and review item is one plain-English sentence, made on the server (`tracker.describe`, `review.summary`, tested). Raw JSON appears only under "Technical detail".
- **Case page:** a seven-step stepper with "Next: *who* must *do what*" and a link to where it is done.
- **Form tab:** a summary ("55 verified · 3 need you · 2 missing"), Confirm only on amber rows, and a small Correct link elsewhere. Workers with every field verified collapse to one line.
- **Documents tab:** shows only the documents that need attention; passing ones collapse to one line.
- **Tracker:** shows key steps by default, without views and the "queued" half of every email.
- **Navigation:** follows the journey (Leads, Mail, Review, Case, Tracker). The sandbox tools (Employer simulator, Officer simulation, Audit log, Guided demo) sit in their own group on the right.
- **Checked in a browser:** `scripts/ui_screenshots.py` screenshots every page in headless Edge while walking the guided demo.

## Before M7: the AI-extraction demo

**D54. Nothing is approved on an unchecked model reading; the offline demo shows the AI path too.**
- **The rule:** whenever qualification sends a case to a person (qualified, 40-69 or escalated), every fact that is still only AI-extracted is listed in `verify_facts`. Approve is not offered, and the API refuses it, until the reviewer has **confirmed** each fact (`reviewer_confirmed`) or **corrected** it (`reviewer`). Each confirm or correction re-runs the same code and opens a fresh item. D39's hard-rule case is unchanged: it lists only the deciding fact, and the rest follow on the next item.
- **Only real changes count:** a correction keeps only the fields whose value changed, so a field sent back unchanged keeps its source. Correcting one fact can never quietly "verify" another. Confirm accepts only facts that are waiting to be verified.
- **The reviewer sees the source:** while facts wait to be verified, the Review card shows the employer's own last emails (this client only) beside the amber rows, with Confirm / Correct on each row.
- **Offline demo:** a second seeded lead, Sample Desert Contracting (MOCK-LI-022 / MOCK-EMP-013, behaviour `vague`), replies in loose words ("about forty-odd people, mostly electricians and a few nurses, for our Doha site, starting in spring"). Code reads the country (Doha), the registration number and "electricians". FakeLLM has one scripted extraction for exactly this email (`data/seed/fake_llm_extractions.json`): 40 workers (0.72) and an approved headcount (0.81). The scripted extraction goes through the same threshold and shape checks as a real model. Its roles answer is ignored, because code already found a role and the model never overrides code. "Spring" is not a date, so the start date stays empty. For any other email FakeLLM extracts nothing, so every other test and demo behaves as before. With Gemini configured, the real model does this extraction instead.
- **Guided demo:** an optional "Show AI extraction" branch runs outreach and the vague reply for this lead without resetting anything, then stops for the reviewer.
- *Why:* the brief says the model only extracts and a person approves. A model's reading of vague words is exactly what a person should check before visa work starts, and the demo should show that happening, not only describe it.

## M7: evaluation and freeze

**D55. How the evaluation counts, decided before the first run.**
- **Labels describe what the text states, not what the employer knows.** A value for something the email or document does not state counts as **invented**, even if it happens to be true. This makes "zero invented values" (brief section 12) a checkable number.
- **Exact match after case and space folding.** "Example Corp" for "Example Corp (fictional)" counts as wrong. The report then explains which errors are cosmetic, rather than the scoring hiding them.
- **Held-out sets are written before the first run and not tuned afterwards.** The FAQ wordings the policy rules missed with Gemini (two guarantee wordings and one price wording) are listed as the next rules to add. They were not added in M7, so the published numbers stay honest held-out numbers.
- **Every run uses a throwaway sandbox**, and the real model runs twice. The two Gemini runs matched exactly. Dates and the model name are printed by the script and copied into the report.
- *Why:* the brief asks for honest numbers. Counting rules fixed in advance are what make them honest.

## v1.1: fixes for the M7 evaluation findings (decided by Reshma, 2026-12-26)

**D56. The model alone can hold an employer, never stop it; a hold pauses everything.**
- **Changed from D31:** when the code checks (rules + semantic) find no opt-out, a confident "yes" from the model used to stop outreach for good. Now it puts the case **on hold** (`optouts.combine_with_model`). Code's own results are unchanged: a clear opt-out found by code still stops at once.
- **A hold pauses ALL outreach to that employer** (`outreach.on_hold`, by email address or employer, not just the one case):
  - nothing is queued: follow-ups that fall due are skipped, and a reply is not written;
  - nothing already queued is delivered: it is checked at queue time and again at delivery;
  - a new email from the employer is recorded and still checked for a clear opt-out (which stops for good), but gets no answer.
  - The hold is a case flag in SQLite, so it survives a restart.
- **Only the reviewer ends a hold:** "Confirm opt-out" stops for good (opt-out recorded, outreach_stopped); "Not an opt-out: resume" clears the flag. Both are audited under the reviewer's name (`review_decided`, plus `opt_out_recorded` or `flag_cleared:possible_opt_out`).
- *Why:* in the M7 evaluation Gemini stopped 3 of 31 normal replies for good (e.g. "Please stop the process for worker 3 only…"). A hold costs a reviewer one click; a wrong stop loses a client silently. Every real opt-out still gets no further email.
- *Tests:* `tests/test_hold.py` (zero emails while held, with follow-ups due and after a restart; both reviewer choices audited).

**D57. Unsupported destinations and the missed policy wordings are answered in code.**
- **Unsupported destinations:** a question about a destination outside the supported list (rules.json) is answered in code with the supported list (FAQ-02), never with a general FAQ (`knowledge.unsupported_destination`). With Gemini, "Can you help us with visas for Canada?" was answered with FAQ-01.
  - Only a destination counts: "for/to/in Canada", or "Canadian visas". Where workers come from ("workers from Nepal") does not, and a supported country or city in the same question wins.
- **Policy rules:** the two guarantee wordings ("is a positive outcome assured?", "make sure none of our applications get rejected") and the price wording ("what would it set us back") now match.
- **Evaluation label:** the out-of-scope question about Canada was labelled "hand over". The supported-list reply is now also correct (`also_correct`, added 2026-12-26). The script reports how many results count as correct only because of that label, so the change is visible.
- **The fixes come from the held-out set's own misses,** so those questions are no longer held-out. EVALUATION.md shows before → after and says so.
- *Tests:* `tests/test_faq_rules.py`.
