# Privacy, limitations and production steps

Virza is an assessment prototype. Everything runs on one machine and uses synthetic data only. This note
says what it protects today, what it does not, and what would have to change before real employers and
real workers could use it.

## 1. Privacy: what the prototype does

**Data**
- **Synthetic only.** Every person, company, passport and email address is fictional. Email domains are
  reserved for documentation (`example.com`, `*.example`, `*.test`), workers' nationality is `UTO` (the
  ICAO specimen code), and every generated document is watermarked SAMPLE or SPECIMEN. A test checks this
  (`test_everything_is_synthetic`).
- **Nothing leaves the sandbox** except model calls (below). Email goes to a local mail catcher; LinkedIn,
  calendar and video are local mocks.

**Model calls (Gemini, only when a key is set)**
- PII is tokenised before every call (`app/pii.py`, from Attenara): email addresses, phone numbers,
  passport, card, IBAN and Emirates ID numbers become tokens such as `[EMAIL_1]`, and only the server
  puts the real values back.
- An email or document that fails the injection screen is never sent to the model.
- The model drafts text and extracts facts. It decides nothing: qualification, approvals, opt-outs and
  the guards are code or a person.

**Storage and access**
- **Documents and extracted values are encrypted at rest** with Fernet (`DOC_ENCRYPTION_KEY` in `.env`).
  The database keeps only a SHA-256 of each file. Check reasons and audit entries carry no personal values.
- **Clients are kept apart in code.** Each client's memory is its own Chroma collection, and the store
  wrapper refuses a query without a valid `client_id`. The output guard also blocks another client's
  name or reference in an outbound email (gate tests).
- **Role-based access on the server, for every endpoint:**
  - the reviewer decides;
  - admin runs the sandbox and only reads cases;
  - the officer (SIMULATION) sees a read-only summary of booked cases and no document files.
  - Opening a document or a form is audited.
- **Logins:** passwords are PBKDF2-SHA256 with a salt. Session tokens are stored only as hashes, in an
  HttpOnly cookie, and expire.
- **Audit:** every step, email, decision and role action goes into a hash-chained log. It can be verified
  and exported as CSV.
- **Opt-out:** checked before every email and again at delivery. An opt-out also stops document requests
  and call bookings.

## 2. Limitations (honest list)

**Privacy gaps**
- **Names are not tokenised** before model calls; only the identifiers listed above are. With real data,
  names would need tokenising too, or a model under a data-processing agreement.
- **Not everything is encrypted.** Email bodies, conversation records and client memory are stored in
  plain text in SQLite and Chroma; only documents and extracted values are encrypted. The whole `var/`
  folder relies on disk encryption.
- **No retention or deletion yet.** There is no retention schedule and no "delete this client" function.
  Demo reset archives the audit log rather than deleting it.

**Evaluation and models**
- **The evaluation sets were written by the developer** (see EVALUATION.md). Real emails and documents will
  contain wordings and layouts not seen here.
- **The offline mode is safe but weaker.** Without a model, vague questions are handed over rather than
  answered, and prose documents are left blank for a person.

**Documents**
- **Text layer only.** Documents are read from their PDF text layer; scanned images need a person, as
  there is no OCR.
- **The passport check is limited.** It verifies MRZ check digits, expiry and name consistency only. It does
  not verify authenticity: no chip, no security features.

**Scale and integrations**
- **One process, one machine.** SQLite, one app process, sessions in the database. There is no high
  availability.
- **All integrations are mocks:** LinkedIn, email, calendar, video and the officer's decision are not real.

## 3. Steps to production

**Legal and data protection (before any real data)**
1. Data-protection impact assessment and a lawful basis per processing purpose. Applicable law
   depends on where clients and workers are (for example the UAE PDPL, Saudi PDPL, GDPR for EU data).
2. Data-processing agreements with the model provider and every hosting provider. A model region and
   retention setting that keep data out of training.
3. A retention schedule, deletion on request, and an export of one client's data.

**Integrations (replace each mock behind its interface in `app/interfaces.py`)**
4. **Leads:** a licensed lead source or the employer's own sign-up. Scraping LinkedIn breaks its terms.
5. **Email:** a real email provider with SPF, DKIM and DMARC, bounce handling and an unsubscribe header.
   Keep the outbox and idempotency keys as they are.
6. **Calendar and video:** a real calendar and video provider, with time zones from the employer's settings.
7. **Authorities:** the officer step becomes the real authority's process. The SIMULATION role is removed.

**Platform and security**
8. **Database:** PostgreSQL instead of SQLite, LangGraph's Postgres checkpointer, and a managed vector
   store with one namespace per client, or keep the per-client collections.
9. **Keys:** in a secrets manager, not `.env`. Rotation for the document key, which needs envelope
   encryption. Encryption for email bodies and memory too.
10. **Sign-in:** single sign-on with multi-factor login for staff, and an employer portal with its own
    accounts instead of email-only contact.
11. **Documents:** OCR for scanned documents, and a malware scan on upload.
12. **Monitoring:** model-call logging (prompt hash, model, latency, cost), alerts on handover and
    hold rates, and a review of the opt-out and injection queues.

**Voice and call recording (only if the future officer-call assistant is built; not built today)**
- **Consent:** record or transcribe a call only after every participant has been told and has agreed, and
  record that consent in the audit log. Without consent the call goes ahead without a recording.
- **Disclosure:** any automated voice call (reminders, rescheduling, document chasing) says at the start
  that it is an AI assistant. The officer call itself is never made by voice AI.
- **Opt-out:** "don't call me again", or an opt-out by email, stops calls and emails alike.
- **Retention:** recordings and transcripts are personal data. Keep them encrypted, only as long as the
  retention schedule allows (step 3), delete them on request, and keep the verified summary rather than
  the audio where that is enough. Transcripts are tokenised before any model sees them, as emails are today.

**Process**
13. **Re-measure the evaluation on real, consented and anonymised samples** before switching on any AI
    step. Keep the human gates (qualification approval, form sign-off) in place permanently, not only at launch.
