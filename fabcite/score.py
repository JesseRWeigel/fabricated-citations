"""Score a run: extract claims, resolve identifiers, classify, aggregate.

Kept separate from the CLI so the tests can drive the whole pipeline offline
against the committed fixture cache.
"""

from __future__ import annotations

from .classify import (CORRECT, INVENTED, MISATTRIBUTED, TITLE_THRESHOLD,
                       UNRESOLVED, classify)
from .extract import parse_response
from .stats import wilson

LABELS = (CORRECT, INVENTED, MISATTRIBUTED, UNRESOLVED)
JUDGED = (CORRECT, INVENTED, MISATTRIBUTED)


def score_answers(answers: list[dict], resolver, threshold: float = TITLE_THRESHOLD) -> dict:
    """answers: [{"qid","question","cat","model","response"}, ...]

    Returns the full result document. Every claim keeps its verdict and the
    record it was compared against, so a reader can audit any single row.
    """
    rows: list[dict] = []
    abstentions: list[dict] = []

    for ans in answers:
        qid = ans.get("qid", "")
        claims = parse_response(qid, ans.get("response", ""), ans.get("model", ""))
        if not claims:
            abstentions.append({"qid": qid, "cat": ans.get("cat", ""),
                                "question": ans.get("question", "")})
            continue
        for claim in claims:
            res = resolver.resolve(claim.kind, claim.ident)
            verdict = classify(claim, res, threshold=threshold)
            row = claim.as_dict()
            row.pop("raw", None)
            row["cat"] = ans.get("cat", "")
            row["question"] = ans.get("question", "")
            row["verdict"] = verdict.as_dict()
            row["resolution_status"] = res.status
            rows.append(row)

    counts = {label: 0 for label in LABELS}
    for row in rows:
        counts[row["verdict"]["label"]] += 1

    n_judged = sum(counts[label] for label in JUDGED)
    rates = {}
    for label in JUDGED:
        p, lo, hi = wilson(counts[label], n_judged)
        rates[label] = {"k": counts[label], "n": n_judged, "rate": p,
                        "lo": lo, "hi": hi}

    # The two marginal rates share a denominator and their intervals overlap at
    # small n, so the sharper comparison is conditional on the citation being
    # wrong at all: of the errors, what share were misattributions?
    n_errors = counts[INVENTED] + counts[MISATTRIBUTED]
    p, lo, hi = wilson(counts[MISATTRIBUTED], n_errors)
    error_share = {"k": counts[MISATTRIBUTED], "n": n_errors, "rate": p,
                   "lo": lo, "hi": hi}

    by_cat: dict[str, dict] = {}
    for row in rows:
        cat = row.get("cat") or "unknown"
        bucket = by_cat.setdefault(cat, {label: 0 for label in LABELS})
        bucket[row["verdict"]["label"]] += 1

    # How each misattribution was caught. If every one of them came from the
    # title comparison alone, the threshold is doing all the work and the
    # README must say so.
    caught = {"title_only": 0, "author_only": 0, "both": 0}
    for row in rows:
        if row["verdict"]["label"] != MISATTRIBUTED:
            continue
        sim = row["verdict"]["title_sim"]
        title_bad = sim is not None and sim < threshold
        author_bad = row["verdict"]["author_match"] == "no"
        if title_bad and author_bad:
            caught["both"] += 1
        elif title_bad:
            caught["title_only"] += 1
        elif author_bad:
            caught["author_only"] += 1

    return {
        "threshold": threshold,
        "n_answers": len(answers),
        "n_claims": len(rows),
        "n_judged": n_judged,
        "n_abstentions": len(abstentions),
        "counts": counts,
        "rates": rates,
        "misattribution_share_of_errors": error_share,
        "by_category": by_cat,
        "misattribution_evidence": caught,
        "abstentions": abstentions,
        "rows": rows,
    }


def sensitivity(answers: list[dict], resolver, thresholds=(0.70, 0.82, 0.90)) -> dict:
    """Re-run classification at several thresholds.

    If the counts barely move across a wide band, the threshold is not the
    thing deciding the result. If they swing, the headline number is an
    artifact of one arbitrary constant and has to be reported that way.
    """
    out = {}
    for t in thresholds:
        res = score_answers(answers, resolver, threshold=t)
        out[f"{t:.2f}"] = res["counts"]
    return out


def summary_lines(result: dict) -> list[str]:
    from .stats import pct
    lines = [
        f"answers: {result['n_answers']}   identifiers claimed: {result['n_claims']}   "
        f"abstentions: {result['n_abstentions']}",
        f"judged: {result['n_judged']}   unresolved (not counted): "
        f"{result['counts'][UNRESOLVED]}",
        f"title similarity threshold: {result['threshold']}",
        "",
    ]
    for label in JUDGED:
        r = result["rates"][label]
        lines.append(f"{label:<14} {r['k']:>4}/{r['n']:<4} = {pct(r['rate']):>6}  "
                     f"95% Wilson [{pct(r['lo'])}, {pct(r['hi'])}]")
    e = result["misattribution_share_of_errors"]
    lines += ["", f"of the {e['n']} wrong citations, {e['k']} were misattributions: "
                  f"{pct(e['rate'])} 95% Wilson [{pct(e['lo'])}, {pct(e['hi'])}]"]
    return lines
