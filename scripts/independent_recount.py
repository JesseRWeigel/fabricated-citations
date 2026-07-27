#!/usr/bin/env python3
"""A second, deliberately unrelated count of the same run.

This script imports nothing from `fabcite`. It re-reads the raw recorded model
answers, pulls identifiers out with its own regex, opens the cached registry
records by computing the cache path itself, and compares titles with a token
Jaccard measure rather than difflib. Then it checks its own totals against the
numbers `fabcite score` wrote.

The reason for the duplication: a checker that only compares the published page
against the script that produced it cannot catch a bug in that script. The two
implementations share no code, so agreement is evidence and disagreement is a
bug in one of them.

Existence is unambiguous, so INVENTED must agree exactly. Title matching is a
judgement call, so MISATTRIBUTED is allowed to differ by a small margin, which
is reported rather than hidden.

    python3 scripts/independent_recount.py runs/x.jsonl results/x.json fixtures/cache
"""

import hashlib
import json
import pathlib
import re
import unicodedata
import sys

DOI_PAT = re.compile(r"10\.\d{4,9}/[^\s\"',]+")
FIELD_PAT = re.compile(r'"(identifier|title|first_author|identifier_type)"\s*:\s*"((?:[^"\\]|\\.)*)"')
MISATTRIBUTION_TOLERANCE = 3
JACCARD_FLOOR = 0.5

STOPWORDS = {"a", "an", "the", "of", "for", "and", "in", "on", "with", "to", "by"}


def tokens(title):
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    return {w for w in words if w not in STOPWORDS}


def jaccard(a, b):
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


GROUP_WORDS = ("collaboration", "consortium", "group", "investigators", "team",
               "committee", "network")


def name_tokens(author):
    """Every word of three or more letters in a name, accent folded.

    Deliberately cruder than the real family_name(): it makes no attempt to
    pick out which token is the surname, it just compares sets. Initials and
    two-letter surnames drop out and give no signal, which is the safe
    direction. Group authors give no signal at all.
    """
    if not author:
        return set()
    folded = unicodedata.normalize("NFKD", str(author))
    folded = "".join(c for c in folded if not unicodedata.combining(c)).lower()
    folded = folded.replace("'", "").replace("’", "")
    if any(w in folded for w in GROUP_WORDS):
        return set()
    return {t for t in re.findall(r"[a-z-]+", folded) if len(t.replace("-", "")) >= 3}


def crossref_path(cache, doi):
    h = hashlib.sha1(doi.encode()).hexdigest()
    return cache / "crossref" / h[:2] / f"{h}.json"


def pubmed_path(cache, pmid):
    return cache / "pubmed" / f"{pmid}.json"


def claims_in(text):
    """Yield (kind, ident, title, author) from one raw answer.

    Reads the JSON field by field with a regex so a malformed brace does not
    lose the whole answer, which is a different failure mode from the real
    parser's and therefore a useful cross-check.
    """
    out = []
    for block in re.findall(r"\{[^{}]*\}", text or ""):
        rec = {}
        for m in FIELD_PAT.finditer(block):
            rec[m.group(1)] = m.group(2)
        ident = (rec.get("identifier") or "").strip()
        if not ident:
            continue
        doi = DOI_PAT.search(ident)
        if doi:
            out.append(("doi", doi.group(0).rstrip(".,;").lower(),
                        rec.get("title", ""), rec.get("first_author", "")))
        elif re.fullmatch(r"\d{4,9}", ident):
            out.append(("pmid", ident, rec.get("title", ""), rec.get("first_author", "")))
    seen, uniq = set(), []
    for c in out:
        if c[:2] not in seen:
            seen.add(c[:2])
            uniq.append(c)
    return uniq


def main(argv):
    if len(argv) != 4:
        print(__doc__)
        return 2
    answers_path, results_path, cache = (pathlib.Path(argv[1]), pathlib.Path(argv[2]),
                                         pathlib.Path(argv[3]))

    counts = {"CORRECT": 0, "INVENTED": 0, "MISATTRIBUTED": 0, "UNRESOLVED": 0}
    for line in answers_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        for kind, ident, title, author in claims_in(rec.get("response", "")):
            if kind == "doi" and ident.startswith(("10.48550/", "10.5281/", "10.5061/")):
                counts["UNRESOLVED"] += 1
                continue
            path = crossref_path(cache, ident) if kind == "doi" else pubmed_path(cache, ident)
            if not path.is_file():
                counts["UNRESOLVED"] += 1
                continue
            blob = json.loads(path.read_text(encoding="utf-8"))
            if blob.get("status") != "found":
                counts["INVENTED"] += 1
                continue
            actual_title = blob.get("title", "")
            actual_authors = blob.get("authors") or []
            sim = jaccard(title, actual_title)
            claimed_names = name_tokens(author)
            actual_names = set()
            for a in actual_authors:
                actual_names |= name_tokens(a)
            author_bad = bool(claimed_names) and bool(actual_names) and \
                not (claimed_names & actual_names)
            short_record_title = len(tokens(actual_title)) < 3
            if short_record_title:
                counts["MISATTRIBUTED" if author_bad else "CORRECT"] += 1
            elif sim < JACCARD_FLOOR or author_bad:
                counts["MISATTRIBUTED"] += 1
            else:
                counts["CORRECT"] += 1

    published = json.loads(results_path.read_text(encoding="utf-8"))["counts"]
    print("independent recount (jaccard, own regex, own cache reader):")
    print(f"  {counts}")
    print("published by fabcite score:")
    print(f"  {published}")

    ok = True
    if counts["INVENTED"] != published["INVENTED"]:
        print(f"  MISMATCH invented: {counts['INVENTED']} vs {published['INVENTED']}")
        ok = False
    delta = abs(counts["MISATTRIBUTED"] - published["MISATTRIBUTED"])
    if delta > MISATTRIBUTION_TOLERANCE:
        print(f"  MISMATCH misattributed differs by {delta}, tolerance "
              f"{MISATTRIBUTION_TOLERANCE}")
        ok = False
    else:
        print(f"  misattributed agrees within {delta} (tolerance "
              f"{MISATTRIBUTION_TOLERANCE}, different similarity measure)")
    total_recount = sum(counts.values())
    total_published = sum(published.values())
    if abs(total_recount - total_published) > MISATTRIBUTION_TOLERANCE:
        print(f"  MISMATCH identifier count: {total_recount} vs {total_published}")
        ok = False
    print("AGREE" if ok else "DISAGREE")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
