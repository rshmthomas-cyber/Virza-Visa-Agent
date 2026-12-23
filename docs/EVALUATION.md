# Evaluation

Measured results for the parts of the agent where a threshold or a rule set decides behaviour.
M7 adds the full evaluation report; this file starts with the opt-out gate.

## Opt-out detection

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

### Gemini (LLM second check and Gemini embeddings)

Not measured: no `GEMINI_API_KEY` is configured on this machine. With a key set,
`python -m scripts.eval_optouts` adds the "LLM (alone)" and "All layers" rows. The LLM can only raise
a result (no → unsure → opt-out), so these offline numbers are a lower bound for recall.

### Limits

- The sets were written by the developer; real replies will contain wordings not seen here.
  The design answer is layering plus *hold when unsure*, not a claim of 100%.
- Replies in other languages are not covered by the rules (the semantic check may catch some).
- The semantic thresholds were chosen on these sets. With ONNX the normal replies and the opt-outs
  overlap: the highest normal reply scores 0.658 ("Please don't share our details…", held) and the
  next 0.592, while the lowest opt-out the semantic layer catches scores 0.606. The layer is
  therefore a backstop that can only hold or stop, never the only check. M7 re-measures it on a larger set.
