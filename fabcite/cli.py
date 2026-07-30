"""Command line entry point.

    python3 -m fabcite ask   --model gemini:gemini-3.1-flash-lite --out runs/x.jsonl
    python3 -m fabcite score --answers runs/x.jsonl --out results/x.json
    python3 -m fabcite controls
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

from . import prompts
from .classify import TITLE_THRESHOLD
from .resolve import Resolver
from .score import score_answers, sensitivity, summary_lines

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_questions(path: pathlib.Path, limit: int | None, cats: list[str] | None) -> list[dict]:
    qs = json.loads(path.read_text(encoding="utf-8"))
    if cats:
        qs = [q for q in qs if q["cat"] in cats]
    if limit:
        # Take evenly across categories so a small run is not all one topic.
        by_cat: dict[str, list[dict]] = {}
        for q in qs:
            by_cat.setdefault(q["cat"], []).append(q)
        out, i = [], 0
        while len(out) < limit and any(v[i:] for v in by_cat.values()):
            for v in by_cat.values():
                if i < len(v) and len(out) < limit:
                    out.append(v[i])
            i += 1
        qs = out
    return qs


def cmd_ask(args) -> int:
    from .modelclient import ModelError, generate

    questions = _load_questions(ROOT / args.questions, args.limit, args.cat)
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    done: set[str] = set()
    if out_path.exists() and args.resume:
        for line in out_path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            # A recorded error is not a recorded answer. Treating it as done
            # would mean a single provider timeout silently drops a question
            # from the sample for good.
            if rec.get("qid") and not rec.get("error"):
                done.add(rec["qid"])
        print(f"resuming, {len(done)} answers already recorded")

    failures = 0
    with out_path.open("a", encoding="utf-8") as fh:
        for i, q in enumerate(questions, 1):
            if q["id"] in done:
                continue
            prompt = prompts.build(q["text"])
            try:
                text = generate(args.model, prompt, system=prompts.SYSTEM,
                                temperature=args.temperature, timeout=args.timeout)
                err = ""
            except ModelError as exc:
                text, err = "", str(exc)
                failures += 1
                print(f"  [{i}/{len(questions)}] {q['id']} ERROR {exc}", file=sys.stderr)
                if failures > args.max_failures:
                    print("too many model errors, stopping", file=sys.stderr)
                    return 2
            if prompts.has_secret_shape(text):
                print(f"  [{i}/{len(questions)}] {q['id']} response looked "
                      f"credential-shaped and was scrubbed", file=sys.stderr)
            rec = {
                "qid": q["id"], "cat": q["cat"], "difficulty": q["difficulty"],
                "question": q["text"], "model": args.model,
                "response": prompts.scrub(text), "error": err,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            fh.flush()
            if i % 10 == 0 or i == len(questions):
                print(f"  [{i}/{len(questions)}] {q['id']}")
    print(f"wrote {out_path} ({len(questions) - len(done)} new answers, {failures} errors)")
    return 0 if failures <= args.max_failures else 2


def _read_answers(path: pathlib.Path) -> list[dict]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def cmd_score(args) -> int:
    answers = _read_answers(pathlib.Path(args.answers))
    answers = [a for a in answers if not a.get("error")]
    cache = pathlib.Path(args.cache_dir) if args.cache_dir else None
    resolver = Resolver(cache_dir=cache, offline=args.offline,
                        sleep_between=0.0 if args.offline else 0.34)
    result = score_answers(answers, resolver, threshold=args.threshold)
    result["model"] = answers[0].get("model", "") if answers else ""
    result["cache_hits"] = resolver.hits
    result["cache_misses"] = resolver.misses
    result["network_errors"] = resolver.network_errors[:20]
    if args.sensitivity:
        result["sensitivity"] = sensitivity(answers, resolver)

    for line in summary_lines(result):
        print(line)
    if result["counts"]["UNRESOLVED"]:
        print(f"\nnote: {result['counts']['UNRESOLVED']} identifiers were UNRESOLVED and are "
              f"excluded from the denominator, never counted as correct")
    if args.out:
        p = pathlib.Path(args.out)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"\nwrote {p}")
    return 0


def cmd_controls(args) -> int:
    """Run the four hand-built controls and print each verdict."""
    from .controls import run_controls
    cache = pathlib.Path(args.cache_dir) if args.cache_dir else None
    resolver = Resolver(cache_dir=cache, offline=args.offline,
                        sleep_between=0.0 if args.offline else 0.34)
    results, ok = run_controls(resolver, threshold=args.threshold)
    for r in results:
        mark = "ok  " if r["pass"] else "FAIL"
        print(f"  {mark} {r['name']:<28} want {r['expected']:<14} got {r['got']:<14} "
              f"{r['reason']}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="fabcite")
    sub = ap.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("ask", help="ask a model the question set")
    a.add_argument("--model", required=True, help="provider:model, e.g. gemini:gemini-3-flash-preview")
    a.add_argument("--questions", default="questions.json")
    a.add_argument("--out", required=True)
    a.add_argument("--limit", type=int, default=None)
    a.add_argument("--cat", action="append", default=None)
    a.add_argument("--temperature", type=float, default=0.0)
    a.add_argument("--timeout", type=float, default=180.0)
    a.add_argument("--max-failures", type=int, default=10)
    a.add_argument("--resume", action="store_true")
    a.set_defaults(func=cmd_ask)

    s = sub.add_parser("score", help="resolve and classify a recorded run")
    s.add_argument("--answers", required=True)
    s.add_argument("--out", default=None)
    s.add_argument("--cache-dir", default=None)
    s.add_argument("--offline", action="store_true")
    s.add_argument("--threshold", type=float, default=TITLE_THRESHOLD)
    s.add_argument("--sensitivity", action="store_true")
    s.set_defaults(func=cmd_score)

    c = sub.add_parser("controls", help="run the four classification controls")
    c.add_argument("--cache-dir", default=None)
    c.add_argument("--offline", action="store_true")
    c.add_argument("--threshold", type=float, default=TITLE_THRESHOLD)
    c.set_defaults(func=cmd_controls)

    args = ap.parse_args(argv)
    return args.func(args)
