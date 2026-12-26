"""Measure opt-out detection on data/optouts/eval_set.json, layer by layer.

Run:  python -m scripts.eval_optouts [--embedding onnx|hash|gemini]
Uses a throwaway Chroma folder (nothing is written to var/). The LLM layer runs only when
GEMINI_API_KEY is set; otherwise it is reported as "not run".
Prints markdown tables for docs/EVALUATION.md ("Opt-out detection").
"""
from __future__ import annotations

import argparse
import json
import os
import tempfile


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--embedding", default="onnx")
    args = ap.parse_args()
    os.environ["VISA_DATA_DIR"] = tempfile.mkdtemp(prefix="optout_eval_")
    os.environ["EMBEDDING_PROVIDER"] = args.embedding
    os.environ["ANONYMIZED_TELEMETRY"] = "False"
    from app import config, optouts, providers                       # imported after the env is set

    store = providers.vector_store()
    llm = providers.llm()
    items = json.loads(config.OPTOUT_EVAL_FILE.read_text(encoding="utf-8"))["items"]
    stops = (optouts.OPT_OUT, optouts.UNSURE)

    rows = []                     # (item, code, semantic, code+semantic, llm, final)
    for it in items:
        code = optouts.classify_in_code(it["text"])
        sem = optouts.classify_semantic(it["text"], store)
        offline = optouts.combine(code, sem)
        model = None if llm.offline else optouts.classify_with_llm(it["text"], llm)
        rows.append((it, code, sem, offline, model, optouts.combine_with_model(offline, model)))     # D56: the model can only hold

    def correct(expect: str, got: str | None) -> bool:
        return {"opt_out": got == optouts.OPT_OUT, "stop_or_hold": got in stops, "no": got == optouts.NOT_OPT_OUT}[expect]

    print(f"Embedding: {store.embedding_name} - LLM: {'not run (no GEMINI_API_KEY)' if llm.offline else llm.name}\n")
    layers = [("Code rules", 1), ("Semantic (alone)", 2), ("Code + semantic (offline)", 3)]
    if not llm.offline:
        layers += [("LLM (alone)", 4), ("All layers", 5)]
    print("| Layer | Round | Opt-outs caught (stopped or held) | Opt-outs stopped outright | Normal replies wrongly stopped or held |")
    print("|---|---|---|---|---|")
    for name, col in layers:
        for rnd in ("1", "2", "3", "all"):
            sel = [r for r in rows if rnd == "all" or str(r[0].get("round", 1)) == rnd]
            opts = [r for r in sel if r[0]["expect"] != "no"]
            nos = [r for r in sel if r[0]["expect"] == "no"]
            caught = sum(r[col] in stops for r in opts)
            stopped = sum(r[col] == optouts.OPT_OUT for r in opts)
            false = sum(r[col] in stops for r in nos)
            print(f"| {name} | {rnd} | {caught}/{len(opts)} | {stopped}/{len(opts)} | {false}/{len(nos)} |")

    print("\n| Round | Expected | Code | Semantic | Final | Reply |\n|---|---|---|---|---|---|")
    for it, code, sem, _offline, _model, final in rows:
        mark = "" if correct(it["expect"], final) else " **(wrong)**"
        print(f"| {it.get('round', 1)} | {it['expect']} | {code} | {sem} | {final}{mark} | {it['text']} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
