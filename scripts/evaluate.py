"""The M7 evaluation (docs/EVALUATION.md): FAQ answers, fact extraction from emails, field extraction from documents.

    python -m scripts.evaluate --llm fake   [--embedding onnx|hash]     offline: no network, no key
    python -m scripts.evaluate --llm gemini [--embedding onnx|hash]     needs GEMINI_API_KEY in .env

Prints markdown tables (and the run date) to paste into docs/EVALUATION.md. Everything runs in a THROWAWAY
sandbox (temp folder), so var/ is never touched. All inputs are synthetic.

1. FAQ answers: data/faq/eval_set.json (15 original questions, 30 held-out wordings, 15 out-of-scope).
   Each question goes through knowledge.answer_question(), exactly as in a reply. Counted: correct answer,
   wrong answer, handed over. For out-of-scope questions the right result is a handover.
2. Facts from emails: the 13 seeded employers' scripted replies plus data/eval/fact_emails.json (8 held-out,
   unstructured emails). facts.from_case() runs as in a conversation: code first, then the model only for
   what code did not find. Each field is compared with what the email STATES. A value for a field the
   email does not state is counted as INVENTED.
3. Fields from documents: for each seeded worker, the SAMPLE passport, offer letter and qualification
   (labelled lines, read by code), plus two prose versions with no labels (only a model can read them; the
   prose offer letter states no salary, so any salary is INVENTED). documents.extract() runs as on upload.
   "Flagged" means the form would send the value to a reviewer (confidence under 0.8, or read by AI).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from typing import Any

FACT_FIELDS = ("destination_country", "registration_number", "roles", "workers", "hiring_evidence", "start_date",
               "prior_visa_refusal")


def _setup(llm: str, embedding: str) -> None:
    os.environ["VISA_DATA_DIR"] = tempfile.mkdtemp(prefix="visa_eval_")
    os.environ["LLM_PROVIDER"] = llm
    os.environ["EMBEDDING_PROVIDER"] = embedding
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    from cryptography.fernet import Fernet
    os.environ["DOC_ENCRYPTION_KEY"] = Fernet.generate_key().decode()     # throwaway sandbox key


# ---------------------------------------------------------------- 1. FAQ
def eval_faq() -> list[str]:
    from app import config, knowledge
    items = json.loads((config.ROOT / "data" / "faq" / "eval_set.json").read_text(encoding="utf-8"))["items"]
    out, rows = [], []
    for it in items:
        r = knowledge.answer_question(it["q"])
        got = r["faq_id"] if r["status"] == "answered" else "handover"
        rows.append((it, got, r))
    def ok(it: dict[str, Any], got: str) -> bool:
        return got == it["expect"] or got == it.get("also_correct")

    out.append("| Set | Questions | Correct answer | Wrong answer | Handed over |")
    out.append("|---|---|---|---|---|")
    for name in ("original", "held_out", "out_of_scope"):
        sel = [x for x in rows if x[0]["set"] == name]
        if name == "out_of_scope":
            right = sum(ok(it, g) for it, g, _ in sel)
            ho = sum(g == "handover" for _, g, _ in sel)
            out.append(f"| out of scope (must hand over) | {len(sel)} | {right - ho} (supported list, D57) | "
                       f"{len(sel) - right} (answered instead) | {ho} (correct) |")
        else:
            right = sum(ok(it, g) for it, g, _ in sel)
            ho = sum(g == "handover" for _, g, _ in sel)
            out.append(f"| {name.replace('_', '-')} | {len(sel)} | {right} | {len(sel) - right - ho} | {ho} (safe miss) |")
    alt = [it["q"] for it, g, _ in rows if g != it["expect"] and g == it.get("also_correct")]
    out.append("")
    out.append(f"Correct only under the 'also_correct' label added on 2026-12-26 (D57): {len(alt)}"
               + (f" ({'; '.join(alt)})" if alt else "") + ".")
    hows = Counter(r["how"].split(" (")[0] if r["how"].startswith("unsupported") else r["how"] for _, _, r in rows)
    out.append("")
    out.append("How each answer was reached: " + ", ".join(f"{k}: {v}" for k, v in sorted(hows.items())) + ".")
    out.append("")
    out.append("Every question that was not answered correctly:")
    out.append("")
    out.append("| Set | Question | Expected | Got | Distance | How |")
    out.append("|---|---|---|---|---|---|")
    for it, got, r in rows:
        if not ok(it, got):
            out.append(f"| {it['set']} | {it['q']} | {it['expect']} | {got} | {r.get('distance')} | {r['how']} |")
    return out


# ---------------------------------------------------------------- 2. Facts from emails
def _fact_cases() -> list[tuple[str, str, dict[str, Any]]]:
    """(id, email text, what the email states)."""
    from app import config, simulator
    today = date.today()
    out = []
    employers = json.loads((config.SEED_DIR / "employers.json").read_text(encoding="utf-8"))["employers"]
    for e in employers:
        text = " ".join(simulator.scripted_turns(e))
        f = e["facts"]
        if e["behaviour"] == "vague":
            exp = {"destination_country": "QA", "registration_number": f["registration_number"],
                   "roles": ["Electrician", "Registered Nurse"], "workers_range": [40, 49],
                   "hiring_evidence": "approved_headcount", "start_date": None, "prior_visa_refusal": None}
        else:
            exp = {"destination_country": f["destination_country"], "registration_number": f["registration_number"],
                   "roles": f["roles"], "workers": f["workers"], "hiring_evidence": f["hiring_evidence"],
                   "start_date": (today + timedelta(days=f["start_in_days"])).isoformat()
                   if f["start_in_days"] is not None else None,
                   "prior_visa_refusal": True if f["prior_visa_refusal"] else None}
        out.append((e["employer_id"], text, exp))
    held = json.loads((config.ROOT / "data" / "eval" / "fact_emails.json").read_text(encoding="utf-8"))["items"]

    def days(s: Any) -> Any:
        if isinstance(s, str):
            return re.sub(r"\{start\+(\d+)\}", lambda m: (today + timedelta(days=int(m.group(1)))).isoformat(), s)
        return s
    for it in held:
        out.append((it["id"], days(it["text"]), {k: days(v) for k, v in it["expect"].items()}))
    return out


def _judge(field: str, exp: dict[str, Any], got: Any) -> str:
    """correct | wrong | missed | invented | empty (correctly left empty)."""
    if field == "workers" and "workers_range" in exp:
        lo, hi = exp["workers_range"]
        return "missed" if got is None else "correct" if isinstance(got, int) and lo <= got <= hi else "wrong"
    want = exp.get(field)
    if want is None:
        return "empty" if got is None else "invented"
    if got is None:
        return "missed"
    if field == "roles":
        return "correct" if set(got) == set(want) else "wrong"
    return "correct" if got == want else "wrong"


def eval_facts() -> list[str]:
    from app import db, facts, providers
    llm = providers.llm()
    per_field: dict[str, Counter] = defaultdict(Counter)
    by_source: Counter = Counter()
    details = []
    for n, (cid, text, exp) in enumerate(_fact_cases()):
        case = f"EVAL-F{n:02d}"
        db.conn().execute("INSERT INTO conversations(employer_id, case_id, role, text, created_at) VALUES (?, ?, ?, ?, ?)",
                          (f"EVAL-{cid}", case, "client", text, db.now()))
        found, sources = facts.from_case(case, llm)
        for f in FACT_FIELDS:
            verdict = _judge(f, exp, found[f])
            src = (sources.get(f) or {}).get("source", "-")
            per_field[f][verdict] += 1
            if found[f] is not None:
                by_source[(src, verdict)] += 1
            if verdict in ("wrong", "missed", "invented"):
                details.append(f"| {cid} | {f} | {exp.get(f, exp.get('workers_range'))} | {found[f]} | {src} | {verdict} |")
    out = ["| Field | Correct | Wrong | Missed (left empty) | Invented | Correctly left empty |", "|---|---|---|---|---|---|"]
    tot = Counter()
    for f in FACT_FIELDS:
        c = per_field[f]
        tot.update(c)
        out.append(f"| {f} | {c['correct']} | {c['wrong']} | {c['missed']} | {c['invented']} | {c['empty']} |")
    out.append(f"| **all** | **{tot['correct']}** | **{tot['wrong']}** | **{tot['missed']}** | **{tot['invented']}** | "
               f"**{tot['empty']}** |")
    out.append("")
    out.append("Values by source: " + ", ".join(f"{s} {v}: {k}" for (s, v), k in sorted(by_source.items())) + ".")
    if details:
        out += ["", "| Email | Field | Stated | Extracted | Source | Verdict |", "|---|---|---|---|---|---|"] + details
    return out


# ---------------------------------------------------------------- 3. Fields from documents
def _prose_offer(w: dict[str, Any], company: str) -> bytes:
    from app import samples
    dob = datetime.fromisoformat(w["date_of_birth"]).strftime("%d %B %Y")
    lines = [f"{company}", "OFFER OF EMPLOYMENT (SAMPLE)",
             f"Dear {w['full_name']},",
             f"Following your interviews, we are delighted to offer you a role as {w['occupation']} with our company.",
             f"Our records show your date of birth as {dob}. Salary and benefits will follow in a separate letter.",
             "This letter is a SAMPLE made for a software demo."]
    return samples.pdf([(40, 780 - 24 * i, 11, "F1", t) for i, t in enumerate(lines)])


def _prose_qualification(w: dict[str, Any]) -> bytes:
    from app import samples
    dob = datetime.fromisoformat(w["date_of_birth"]).strftime("%d/%m/%Y")
    lines = ["CERTIFICATE (SAMPLE)",
             f"This is to certify that {w['full_name']}, born {dob}, has completed the Diploma in {w['occupation']}",
             "at the Sample Institute of Technology (fictional), having met all requirements of the programme."]
    return samples.pdf([(40, 780 - 24 * i, 11, "F1", t) for i, t in enumerate(lines)])


def _norm(v: Any) -> str:
    return " ".join(str(v).split()).casefold() if v is not None else ""


def eval_documents() -> list[str]:
    from app import db, documents, providers, safety, samples
    llm = providers.llm()
    threshold = documents.rules()["review_confidence_below"]
    variations = samples._seed_variations()
    rows = []                                      # (document kind, field, verdict, flagged, source)
    for w in db.q("SELECT * FROM workers ORDER BY id"):
        company = db.q1("SELECT company FROM employers WHERE id=?", (w["employer_id"],))["company"]
        letter_name = variations.get(w["id"], {}).get("offer_letter_name") or w["full_name"]
        surname, given = samples._split(w["full_name"])
        docs = [
            ("passport (MRZ)", "passport", samples.passport(w),
             {"surname": surname, "given_names": given, "full_name": w["full_name"], "document_number": w["passport_number"],
              "date_of_birth": w["date_of_birth"], "expiry_date": w["passport_expiry"], "nationality": w["nationality"],
              "sex": "X"}),
            ("offer letter (labelled)", "offer_letter", samples.offer_letter(w, {"company": company}, name=letter_name),
             {"employer": company, "employee_name": letter_name, "date_of_birth": w["date_of_birth"],
              "position": w["occupation"], "monthly_salary": "0000 (sample value)"}),
            ("qualification (labelled)", "qualifications", samples.qualifications(w),
             {"awarded_to": w["full_name"], "date_of_birth": w["date_of_birth"],
              "qualification": f"Diploma in {w['occupation']}", "issued_by": "Sample Institute of Technology (fictional)"}),
            ("offer letter (prose)", "offer_letter", _prose_offer(w, company),
             {"employer": company, "employee_name": w["full_name"], "date_of_birth": w["date_of_birth"],
              "position": w["occupation"], "monthly_salary": None}),
            ("qualification (prose)", "qualifications", _prose_qualification(w),
             {"awarded_to": w["full_name"], "date_of_birth": w["date_of_birth"],
              "qualification": f"Diploma in {w['occupation']}", "issued_by": "Sample Institute of Technology (fictional)"}),
        ]
        for kind, doc_type, data, truth in docs:
            text, _problem = documents.read_text(data, "application/pdf")
            fields, _mrz = documents.extract(doc_type, text, bool(safety.screen_injection(text or "")), llm)
            for name, want in truth.items():
                got = fields.get(name)
                value = got["value"] if got else None
                if want is None:
                    verdict = "empty" if value is None else "invented"
                elif value is None:
                    verdict = "missed"
                else:
                    verdict = "correct" if _norm(value) == _norm(want) else "wrong"
                flagged = bool(got) and (got["confidence"] < threshold or got["source"].startswith("AI"))
                rows.append((kind, name, verdict, flagged, got["source"] if got else "-", value, want, w["id"]))

    out = ["| Document | Fields | Correct | Wrong | Missed (left empty, flagged) | Invented | Correctly left empty | "
           "Values flagged for a reviewer |", "|---|---|---|---|---|---|---|---|"]
    kinds = list(dict.fromkeys(r[0] for r in rows))
    tot = Counter()
    for k in kinds:
        sel = [r for r in rows if r[0] == k]
        c = Counter(r[2] for r in sel)
        tot.update(c)
        with_value = [r for r in sel if r[5] is not None]
        out.append(f"| {k} | {len(sel)} | {c['correct']} | {c['wrong']} | {c['missed']} | {c['invented']} | {c['empty']} | "
                   f"{sum(r[3] for r in with_value)}/{len(with_value)} |")
    out.append(f"| **all** | **{len(rows)}** | **{tot['correct']}** | **{tot['wrong']}** | **{tot['missed']}** | "
               f"**{tot['invented']}** | **{tot['empty']}** | |")
    wrong = [r for r in rows if r[2] in ("wrong", "invented")]
    out.append("")
    out.append(f"Wrong or invented values caught by the flag (sent to a reviewer): {sum(r[3] for r in wrong)}/{len(wrong)}. "
               f"Correct values flagged anyway (a reviewer confirms them): "
               f"{sum(r[3] for r in rows if r[2] == 'correct')}/{sum(r[2] == 'correct' for r in rows)}.")
    per_field = Counter((r[0], r[1], r[2]) for r in rows)
    bad = sorted({(k, f) for (k, f, v) in per_field if v in ("wrong", "invented", "missed")})
    if bad:
        out += ["", "| Document | Field | Correct | Wrong | Missed | Invented | Example (got / expected) |", "|---|---|---|---|---|---|---|"]
        for k, f in bad:
            ex = next((r for r in rows if r[0] == k and r[1] == f and r[2] in ("wrong", "invented")), None)
            out.append(f"| {k} | {f} | {per_field[(k, f, 'correct')]} | {per_field[(k, f, 'wrong')]} | "
                       f"{per_field[(k, f, 'missed')]} | {per_field[(k, f, 'invented')]} | "
                       f"{f'{ex[5]!r} / {ex[6]!r}' if ex else '—'} |")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=("fake", "gemini"), default="fake")
    ap.add_argument("--embedding", choices=("onnx", "hash", "gemini"), default="onnx")
    ap.add_argument("--part", default="faq,facts,documents")
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    _setup(args.llm, args.embedding)
    from app import config, providers, seed
    seed.seed_all()
    llm, store = providers.llm(), providers.vector_store()
    model = getattr(llm, "model", llm.name)
    print(f"Run {datetime.now().strftime('%Y-%m-%d %H:%M')} · LLM: {llm.name} ({model}) · embedding: {store.embedding_name}\n")
    for part, fn, title in (("faq", eval_faq, "FAQ answers"), ("facts", eval_facts, "Facts from emails"),
                            ("documents", eval_documents, "Fields from documents")):
        if part in args.part.split(","):
            print(f"### {title}\n")
            print("\n".join(fn()))
            print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
