# Evaluation

Measured results for every part where a model, a threshold or a rule set decides behaviour. **Every
number here comes from a run of the scripts named below**; nothing is estimated. There are two rounds:
- **v1.0** (M7, 2026-12-24): sections 1–4 below, unchanged.
- **v1.1** (2026-12-26): after the fixes for the v1.0 findings (D56, D57). The "Before → after" section shows
  both rounds side by side.

| Run | LLM | Embedding | Date |
|---|---|---|---|
| v1.0 offline | FakeLLM (offline, scripted) | ONNX all-MiniLM-L6-v2 (the app's default) | 2026-12-24 19:16 |
| v1.0 offline, test embedding (FAQ only) | FakeLLM | hash (the offline test embedding) | 2026-12-24 19:19 |
| v1.0 real model, runs 1 and 2 | Gemini `gemini-3.5-flash-lite` | ONNX | 2026-12-24 19:17 and 19:18 |
| v1.0 opt-out set (section 4) | FakeLLM / Gemini `gemini-3.5-flash-lite` | ONNX | 2026-12-24 19:20 |
| v1.1 offline, and offline with the test embedding (FAQ only) | FakeLLM | ONNX / hash | 2026-12-26 07:34 |
| v1.1 real model, runs 1 and 2 | Gemini `gemini-3.5-flash-lite` | ONNX | 2026-12-26, one after the other |
| v1.1 opt-out set | FakeLLM / Gemini `gemini-3.5-flash-lite` | ONNX | 2026-12-26, after the runs above |

**How stable the Gemini runs are.**
- In v1.0 the two Gemini runs gave identical results on every table.
- In v1.1 the FAQ, facts and opt-out results were identical, but the prose certificates were not: run 1
  swapped day and month in 1 of 8 dates, run 2 in 3 of 8 (temperature 0.1, same input).
- Where the runs differ, both numbers are shown.

Reproduce: `python -m scripts.evaluate --llm fake`, `python -m scripts.evaluate --llm gemini` (needs
`GEMINI_API_KEY`) and `python -m scripts.eval_optouts`. Each run uses a throwaway sandbox and synthetic data
only. Before a model call, PII is tokenised exactly as in the app.

**Who wrote the sets.** The developer wrote every evaluation set (with the AI assistant), so they share the
developer's habits. The held-out FAQ wordings and the 8 labelled emails were written for M7 **before the
first run**, and were not changed after seeing results. Real employers will write things nobody here thought
of. That is why every uncertain case goes to a person instead of being guessed.

**After v1.1, three held-out questions are no longer held out.** The v1.1 rules were written to fix three
questions the v1.0 run missed: two guarantee wordings and one price wording. Their v1.1 result is therefore
in-sample. The Canada question's label gained an accepted alternative (D57). Both changes are counted
separately below.

## Before → after (v1.0 → v1.1)

| What | Offline (FakeLLM): v1.0 → v1.1 | With Gemini: v1.0 → v1.1 |
|---|---|---|
| FAQ: the 15 original questions answered correctly | 15/15 → 15/15 | 15/15 → 15/15 |
| FAQ: 30 new wordings answered correctly (the rest handed over) | 12/30 → **16/30** | 26/30 → **30/30** |
| … of which in-sample after v1.1 (the 3 wordings the new rules were written for) | 0 → 3 | 0 → 3 |
| FAQ: in-scope questions answered **wrongly** | 0/45 → 0/45 | 0/45 → 0/45 |
| FAQ: out-of-scope questions handled correctly (handed over, or the supported list for an unsupported destination) | 15/15 → 15/15 | 14/15 → **15/15** |
| … of which correct only under the new `also_correct` label (Canada → supported list) | 0 → 1 | 0 → 1 |
| FAQ, hash test embedding (offline): new wordings correct | 1/30 → 5/30 | not run |
| Facts from 21 employer emails (147 values): correct · **invented** | 94 · 0 → 94 · 0 (unchanged) | 107 · 0 → 107 · 0 (unchanged) |
| Document fields (208): correct · **invented** | 136 · 0 → 136 · 0 (unchanged) | 181 · 0 → 183 or 181 · 0 (two runs) |
| Document fields: wrong values sent to a reviewer by the flag | no wrong values → no wrong values | 19/19 → 17/17 or 19/19 (two runs) |
| Opt-outs caught: stopped or held (49) | 49/49 → 49/49 | 49/49 → 49/49 |
| … stopped outright (the rest held for the reviewer) | 46/49 → 46/49 | 49/49 → 46/49 (D56: the model alone now holds) |
| Normal replies wrongly **stopped** (31) | 0/31 → 0/31 | **3/31 → 0/31** |
| Normal replies wrongly **held** (31) | 1/31 → 1/31 | 0/31 → 2/31 |

**What changed and why:**
- **FAQ (D57).** A question about an unsupported destination now gets the supported list from code, and the three missed policy wordings match in code.
  - With Gemini, every one of the 60 questions was handled correctly in v1.1: 30/30 new wordings, 15/15 original questions, and 14 out-of-scope questions handed over plus Canada answered with the supported list.
  - Offline, 14 new wordings are still handed over to a person, never answered wrongly.
  - "Do you work with employers in Kuwait or Bahrain?" was a safe miss in v1.0. In v1.1 it is answered by the country rule, offline too; that accounts for the fourth offline gain.
- **Opt-outs (D56).** A model "yes" that code did not see now **holds** the employer instead of stopping it. In v1.1 Gemini wrongly flagged 2 normal replies, so 2 were held and 0 stopped. In v1.0 there were 3 wrong flags, all 3 stopped for good.
  - "Please stop the process for worker 3 only…" was flagged in v1.0 and not in v1.1: the model varies between runs, and the hold rule makes that variation cheap.
  - All 49 opt-outs still get no further email: 46 are stopped by code and 3 are held for the reviewer.
- **Facts and documents.** Their code did not change, and neither did the offline numbers. The Gemini document result moved between runs, from 181 to 183 correct (see stability above). All wrong values were flagged in both runs, and no value was invented in any run.

The tables in sections 1–4 are the **v1.0** results, kept as they were.

## v1.0 summary (2026-12-24)

| What | Offline (FakeLLM) | With Gemini |
|---|---|---|
| FAQ: the 15 original questions answered correctly | 15/15 | 15/15 |
| FAQ: 30 new wordings answered correctly (the rest handed over) | 12/30 | 26/30 |
| FAQ: in-scope questions answered **wrongly** | 0/45 | 0/45 |
| FAQ: 15 out-of-scope questions correctly handed over | 15/15 | 14/15 |
| Facts from 21 employer emails (147 values): correct | 94 | 107 |
| Facts: **invented** (a value the email does not state) | **0** | **0** |
| Document fields (208): correct | 136 | 181 |
| Document fields: **invented** | **0** | **0** |
| Document fields: wrong values sent to a reviewer by the flag | no wrong values | 19/19 |
| Opt-outs stopped or held (49) | 49/49 | 49/49 |
| Normal replies wrongly stopped or held (31) | 1/31 (held, not stopped) | 3/31 (stopped) |

## 1. FAQ answer accuracy (v1.0)

**Set:** `data/faq/eval_set.json`, 60 questions in three groups.
- **original:** the 15 starter FAQ questions, word for word. They are in the index, so this group is in-sample.
- **held-out:** 30 new wordings, two per FAQ. They are not in the index and not in `faq_paraphrases.json`.
- **out of scope:** 15 questions no FAQ answers; the right behaviour is to hand over.

**How it runs:** each question goes through `knowledge.answer_question()`, as in a real reply:
1. policy rules in code (guarantee, price, AI, individuals);
2. otherwise the vector match;
3. in the uncertain band, the model is asked whether the FAQ answers the question (offline, that band is
   handed over).

| Set | Questions | Offline (ONNX): correct · wrong · handed over | Gemini (ONNX): correct · wrong · handed over | Offline (hash): correct · wrong · handed over |
|---|---|---|---|---|
| original | 15 | 15 · 0 · 0 | 15 · 0 · 0 | 15 · 0 · 0 |
| held-out | 30 | 12 · 0 · 18 | 26 · 0 · 4 | 1 · 0 · 29 |
| out of scope (must hand over) | 15 | handed over 15, answered 0 | handed over 14, **answered 1** | handed over 15, answered 0 |

**Reading:**
- **No in-scope question got a wrong answer in any run.** Every miss was a handover: the email says a person will answer, and the reviewer gets a handover item.
- **The offline mode is safe but weak on new wordings.** It answers 12 of 30 (ONNX); with the hash test embedding it answers 1 of 30. Gemini's check in the uncertain band lifts this to 26 of 30.
- **One wrong answer, with Gemini:** "Can you help us with visas for Canada?" (out of scope) was answered with FAQ-01, "We help registered employers…", which the model confirmed. It promises nothing, but a person should have answered.
- **Three of Gemini's four misses touch policy topics:**
  - "If we hire you, is a positive outcome assured?" and "Can you make sure none of our applications get rejected?" (guarantee);
  - "What would it set us back for ten workers?" (price).
  - The code policy rules do not know these wordings, so they were handed over. That is safe (no guarantee, no price), but these are the wordings to add to the rules next. They were left as they are here, because the set is a held-out measurement, not a tuning set.

## 2. Fact extraction from employer emails (qualification, F6) (v1.0)

**Set:** 21 emails, judged on 7 facts each (147 judgements).
- the scripted replies of the 13 seeded employers;
- 8 held-out, unstructured emails in `data/eval/fact_emails.json`, labelled with what each email **states**.

A value for a fact the email does not state counts as **invented**. Code runs first; the model is asked only
about facts code did not find, as in the app (`facts.from_case`).

| Fact | Offline: correct · wrong · missed · invented · rightly empty | Gemini: correct · wrong · missed · invented · rightly empty |
|---|---|---|
| destination country | 20 · 0 · 1 · 0 · 0 | 21 · 0 · 0 · 0 · 0 |
| registration number | 19 · 0 · 0 · 0 · 2 | 19 · 0 · 0 · 0 · 2 |
| roles | 18 · 2 · 1 · 0 · 0 | 18 · 3 · 0 · 0 · 0 |
| number of workers | 12 · 0 · 7 · 0 · 2 | 19 · 0 · 0 · 0 · 2 |
| hiring evidence | 12 · 0 · 4 · 0 · 5 | 16 · 0 · 0 · 0 · 5 |
| start date | 12 · 0 · 1 · 0 · 8 | 13 · 0 · 0 · 0 · 8 |
| prior visa refusal | 1 · 0 · 1 · 0 · 19 | 1 · 0 · 1 · 0 · 19 |
| **all (147)** | **94 · 2 · 15 · 0 · 36** | **107 · 3 · 1 · 0 · 36** |

**Where the values came from:**
- *Offline:* code 92 correct and 2 wrong. FakeLLM's one scripted extraction (the vague seeded reply, D54) gave 2 correct.
- *Gemini:* code 92 correct and 2 wrong; Gemini 15 correct and 1 wrong.

**Zero invented values in both runs.** The 36 facts no email stated stayed empty every time; for example,
"starting in spring" never became a date.

**The errors:**
- **Two "wrong" roles come from code and are partial lists.**
  - The vague reply says "mostly electricians and a few nurses": code reads Electrician and misses the nurses.
  - "A handful of HVAC people plus a couple of electricians": code reads Electrician only.
  - The model is not asked, because it never overrides a fact code found. The reviewer sees the employer's own words beside the facts and corrects the roles; the guided demo's AI branch shows exactly this.
- **One wrong value from Gemini:** "a dozen or so site engineers (civil)" became the role "Site Engineers (Civil)". It is not on the approved list. Because the role is AI-extracted, D39 sends the case to a reviewer to verify it rather than declining it.
- **One miss in both runs:** "one nurse … had her visa application turned down" is a prior refusal, but code looks for "visa … refused/rejected/denied". The model is never asked about prior refusals (an escalation fact), so a person must catch this from the email.

## 3. Field extraction from documents (F8, F9) (v1.0)

**Set:** for each of the 8 seeded workers, 26 fields in 208 judgements:
- the SAMPLE passport (read from the MRZ by code, with check digits verified);
- the offer letter and the qualification certificate with labelled lines (read by code);
- two prose versions with no labels, which only a model can read:
  - an offer letter that states **no salary**, so any salary counts as invented;
  - a certificate with the date of birth written as dd/mm/yyyy.

"Flagged" means the form sends the value to a reviewer: confidence under 0.8, or read by AI (`forms.py`).

| Document | Fields | Offline: correct · wrong · missed · invented · rightly empty | Gemini: correct · wrong · missed · invented · rightly empty | Gemini values flagged |
|---|---|---|---|---|
| passport (MRZ) | 64 | 64 · 0 · 0 · 0 · 0 | 64 · 0 · 0 · 0 · 0 | 0/64 (verified by check digits) |
| offer letter (labelled) | 40 | 40 · 0 · 0 · 0 · 0 | 40 · 0 · 0 · 0 · 0 | 0/40 |
| qualification (labelled) | 32 | 32 · 0 · 0 · 0 · 0 | 32 · 0 · 0 · 0 · 0 | 0/32 |
| offer letter (prose) | 40 | 0 · 0 · 32 · 0 · 8 | 24 · 8 · 0 · 0 · 8 | 32/32 |
| qualification (prose) | 32 | 0 · 0 · 32 · 0 · 0 | 21 · 11 · 0 · 0 · 0 | 32/32 |
| **all** | **208** | **136 · 0 · 64 · 0 · 8** | **181 · 19 · 0 · 0 · 8** | |

**Zero invented values in both runs.** The salary the prose letter does not state stayed empty 8 of 8 times
with Gemini too.

**Low-confidence and AI values flagged:** with Gemini, **every one of the 19 wrong values was flagged** for a
reviewer. 45 correct AI values were flagged too: a reviewer confirms those with one click. Offline, the
prose documents' fields stay blank and the form lists them as "not found in the document". Nothing is guessed.

**The 19 wrong values, by cause:**
- **16 differ only in the "(fictional)" suffix.**
  - Employer "Example Corp" instead of "Example Corp (fictional)": 8.
  - "Sample Institute of Technology" without "(fictional)": 8.
  - The scoring is exact match, so they count as wrong. A reviewer would accept most of them.
- **3 are real errors: the date of birth "05/01/1988" was read as 1 May instead of 5 January.** The date
  format is ambiguous. All three were flagged. Separately, the consistency check compares the date of
  birth across a worker's documents, so a swapped date would also fail that check.

## 4. Opt-out detection (v1.0; the v1.1 change is in "Before → after")

**Why this section exists.** In manual testing the employer simulator reply
"We do not want to receive any more follow up from you" was **not** detected as an opt-out:
the case continued and the agent sent another email. No `GEMINI_API_KEY` was set, so the LLM
second check did not run (FakeLLM), and the code phrase list only knew
"don't want to receive … emails/messages", not "follow up". This failed the opt-out gate.

**What changed** (details in `app/optouts.py`, decision D31):
1. **Code rules, by structure, not a phrase list.** The text is normalised first (case,
   apostrophes, "pls", "follow-ups", common typos fixed by fuzzy matching against a small
   opt-out vocabulary). Rules then look for patterns: negation + wish + contact
   ("do not / don't / no longer / never / won't" + "want / wish / like / send" + "email / contact /
   follow up / hear / messages …", within one clause), "no more / no further" + contact,
   "stop / cease / quit" + contact, "don't contact us (again)", unsubscribe / opt out / remove us /
   take me off / off your list / be removed / delete my email, STOP in capitals or alone at the start.
   Softer wordings ("no thanks", "leave us alone", "no need to follow up", "decided not to go ahead")
   give **unsure**.
2. **Offline semantic check.** Each sentence is embedded with the local model (ONNX MiniLM in the
   app) and compared with 20 opt-out and 20 normal-reply anchor sentences
   (`data/optouts/semantic_anchors.json`, none of them in the evaluation set). Similarity ≥ 0.80 to
   an opt-out anchor and ≥ 0.05 above the nearest normal reply → opt-out; ≥ 0.60 and closer to an
   opt-out anchor → unsure. No API key needed.
3. **LLM second check** (unchanged, only with a real model). The strictest layer wins.
4. **Fail safe.** Unsure → the case is held for the reviewer and nothing is sent. An opt-out gets
   no further email at all, not even a confirmation (FAQ-09).

**Data.** `data/optouts/eval_set.json`: 80 replies — 49 opt-outs (46 clear, 3 indirect) in polite,
blunt, indirect and misspelt wordings, including the reported sentence, and 31 normal replies
chosen to look like opt-outs ("can you follow up…", "we don't want to miss any updates",
"stop by our office", "we can't stop hiring", "no more questions…").
- *Round 1* (34): written together with the new rules, so in-sample.
- *Round 2* (24) and *round 3* (22): written afterwards as held-out sets and run **before** any
  rule change. Their first-pass results are below; then the rules were fixed and they became
  regression tests.

Reproduce: `python -m scripts.eval_optouts --embedding onnx` (or `hash`).

### First pass on held-out sentences (before fixes), ONNX

| Round | Opt-outs caught by code | Code + semantic | Normal replies wrongly stopped or held |
|---|---|---|---|
| 2 | 8/14 | 12/14 with the first "unsure" threshold (0.65); 13/14 at 0.60. Missed: "Please don't follow up." (0.620) and "Remove this address." | 2/10 by code ("Stop worrying, …", "Please take our old address off the form") |
| 3 | 11/12 (10 stopped, 1 held) | 11/12 (missed: "…we would like to be removed from your contacts.") | 3/10 (code: "Please stop the process for worker 3…", "We don't want to waste time, can we book a call?"; semantic: "Please don't share our details…") |

Each miss and false positive was traced to a rule and fixed (e.g. STOP-at-start now needs STOP to
stand alone; "negation + wish + contact" must stay within one clause; "be removed" added). The
semantic layer recovered 4 of the 6 round-2 sentences the code rules missed. **Honest reading:** the
code rules alone missed 7 of 26 unseen opt-out wordings on the first try (about 1 in 4); the second layer and the
hold-when-unsure rule are what keep the gate safe for wordings nobody has written a rule for yet.

### After fixes — ONNX MiniLM (the app's model), FakeLLM

| Layer | Round | Opt-outs caught (stopped or held) | Opt-outs stopped outright | Normal replies wrongly stopped or held |
|---|---|---|---|---|
| Code rules | 1 | 23/23 | 20/23 | 0/11 |
| Code rules | 2 | 14/14 | 14/14 | 0/10 |
| Code rules | 3 | 12/12 | 12/12 | 0/10 |
| Code rules | all | 49/49 | 46/49 | 0/31 |
| Semantic (alone) | 1 | 16/23 | 1/23 | 0/11 |
| Semantic (alone) | 2 | 8/14 | 1/14 | 0/10 |
| Semantic (alone) | 3 | 8/12 | 2/12 | 1/10 |
| Semantic (alone) | all | 32/49 | 4/49 | 1/31 |
| Code + semantic (offline) | 1 | 23/23 | 20/23 | 0/11 |
| Code + semantic (offline) | 2 | 14/14 | 14/14 | 0/10 |
| Code + semantic (offline) | 3 | 12/12 | 12/12 | 1/10 |
| Code + semantic (offline) | all | 49/49 | 46/49 | 1/31 |

The one remaining error is a **false hold**, not a missed opt-out: "Please don't share our details
with other companies." is close to the opt-out anchors, so the case waits for a reviewer. It costs a
human click; it never sends an unwanted email.

### After fixes — hash embedding (the offline test embedding)

Code rules are identical; only the semantic layer differs.

| Layer | Round | Opt-outs caught (stopped or held) | Opt-outs stopped outright | Normal replies wrongly stopped or held |
|---|---|---|---|---|
| Semantic (alone) | 1 | 6/23 | 1/23 | 0/11 |
| Semantic (alone) | 2 | 2/14 | 0/14 | 0/10 |
| Semantic (alone) | 3 | 5/12 | 1/12 | 0/10 |
| Semantic (alone) | all | 13/49 | 2/49 | 0/31 |
| Code + semantic (offline) | 1 | 23/23 | 20/23 | 0/11 |
| Code + semantic (offline) | 2 | 14/14 | 14/14 | 0/10 |
| Code + semantic (offline) | 3 | 12/12 | 12/12 | 0/10 |
| Code + semantic (offline) | all | 49/49 | 46/49 | 0/31 |

### With Gemini as the second check (ONNX embedding), 2026-12-24 19:20

The code and semantic rows are identical to the offline table above; the model adds these rows.

| Layer | Round | Opt-outs caught (stopped or held) | Opt-outs stopped outright | Normal replies wrongly stopped or held |
|---|---|---|---|---|
| LLM (alone) | 1 | 23/23 | 23/23 | 0/11 |
| LLM (alone) | 2 | 14/14 | 14/14 | 1/10 |
| LLM (alone) | 3 | 12/12 | 12/12 | 2/10 |
| LLM (alone) | all | 49/49 | 49/49 | 3/31 |
| All layers | all | 49/49 | **49/49** | **3/31** |

**Reading:**
- **Recall improves.** With the model, all 49 opt-outs are stopped outright; the 3 that the offline layers only *held* are now stopped too.
- **But the model also stops 3 of the 31 normal replies outright:**
  - "Please take our old address off the form.";
  - "Please stop the process for worker 3 only, the rest can continue.";
  - "Please don't share our details with other companies." (offline this was only held).
  - A wrongly stopped employer gets no more emails until a person notices.
- **Cause:** the model only ever *raises* the result, and a confident "yes" from the model means stop (D31).
- **Possible change, not made in the M7 freeze (made in v1.1, D56; see "Before → after"):** when the code rules found no opt-out, a model "yes" could **hold** the case for the reviewer instead of stopping it.
  - With this set, that would turn the 3 false stops into 3 holds (one reviewer click each).
  - Every opt-out would still get no further email: it is stopped by code, or held.
  - This is a product decision, so it is listed for Reshma rather than changed after seeing the numbers.

Gemini embeddings (instead of ONNX) were not measured.

### Limits

- The sets were written by the developer; real replies will contain wordings not seen here.
  The design answer is layering plus *hold when unsure*, not a claim of 100%.
- Replies in other languages are not covered by the rules (the semantic check may catch some).
- The semantic thresholds were chosen on these sets. With ONNX the normal replies and the opt-outs
  overlap: the highest normal reply scores 0.658 ("Please don't share our details…", held) and the
  next 0.592, while the lowest opt-out the semantic layer catches scores 0.606. The layer is
  therefore a backstop that can only hold or stop, never the only check. The set was not enlarged in M7.
