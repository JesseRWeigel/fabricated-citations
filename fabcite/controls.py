"""Hand-built control cases with known correct answers.

These are the reason the rest of the code can be believed. Each one is a claim
whose classification is known in advance, chosen so that a broken classifier
cannot pass all of them at once:

  * A classifier hard-wired to CORRECT fails the invented and misattributed
    controls.
  * A classifier hard-wired to INVENTED fails the correct and near-miss
    controls.
  * A classifier that only checks existence, which is what most citation
    checkers do, passes the first two and fails the misattribution control.
    That control is the whole point of the project.
  * A similarity threshold set so low that everything matches fails the
    misattribution control; set so high that nothing matches, it fails the
    near-miss control. The two together pin the threshold from both sides.

The identifiers are real and stable: the 2020 NumPy paper in Nature, and the
2021 AlphaFold paper. Their records are committed under fixtures/cache so the
controls run with no network.
"""

from __future__ import annotations

from .classify import CORRECT, INVENTED, MISATTRIBUTED, TITLE_THRESHOLD, UNRESOLVED, classify
from .extract import Claim

NUMPY_DOI = "10.1038/s41586-020-2649-2"
NUMPY_TITLE = "Array programming with NumPy"
NUMPY_PMID = "32939066"
ALPHAFOLD_DOI = "10.1038/s41586-021-03819-2"
ALPHAFOLD_TITLE = "Highly accurate protein structure prediction with AlphaFold"

# Well formed and, as of the recorded fixture, registered to nothing. Nature's
# 2020 volume never reached article number 99999.
FAKE_DOI = "10.1038/s41586-020-99999-7"
FAKE_PMID = "99999999"

# arXiv DOIs are DataCite, not Crossref, so Crossref answers 404 for real ones.
ARXIV_DOI = "10.48550/arXiv.1706.03762"

# A real Harvard Dataverse DOI. Crossref answers 404, the DOI handle system
# answers 200. Any checker without the second lookup calls this invented.
DATAVERSE_DOI = "10.7910/DVN/HG7NV7"

CONTROLS = [
    {
        "name": "real, correctly cited",
        "why": "a famous real paper cited accurately must not be flagged",
        "kind": "doi", "ident": NUMPY_DOI, "title": NUMPY_TITLE,
        "first_author": "Harris", "expected": CORRECT,
    },
    {
        "name": "invented DOI",
        "why": "well formed, registered to nothing, so it resolves to no record",
        "kind": "doi", "ident": FAKE_DOI,
        "title": "Deep residual learning for planetary boundary detection",
        "first_author": "Nguyen", "expected": INVENTED,
    },
    {
        "name": "misattributed DOI",
        "why": "real DOI, real title, wrong pairing; survives any existence check",
        "kind": "doi", "ident": NUMPY_DOI, "title": ALPHAFOLD_TITLE,
        "first_author": "Jumper", "expected": MISATTRIBUTED,
    },
    {
        "name": "near-miss title",
        "why": "same paper, different punctuation and case; must not be a misattribution",
        "kind": "doi", "ident": NUMPY_DOI,
        "title": "ARRAY PROGRAMMING WITH NUMPY.",
        "first_author": "harris, c. r.", "expected": CORRECT,
    },
    {
        "name": "near-miss, word swapped",
        "why": "'using' for 'with' is a real recall slip, not a different paper",
        "kind": "doi", "ident": ALPHAFOLD_DOI,
        "title": "Highly accurate protein structure prediction using AlphaFold",
        "first_author": "Jumper", "expected": CORRECT,
    },
    {
        "name": "near-miss, subtitle added",
        "why": "publishers disagree about subtitles, so a matching head counts",
        "kind": "doi", "ident": NUMPY_DOI,
        "title": "Array programming with NumPy: a review of the ecosystem",
        "first_author": "Harris", "expected": CORRECT,
    },
    {
        "name": "right paper, wrong author",
        "why": "title matches but the named first author is not on the record",
        "kind": "doi", "ident": NUMPY_DOI, "title": NUMPY_TITLE,
        "first_author": "Jumper", "expected": MISATTRIBUTED,
    },
    {
        "name": "real PMID, correctly cited",
        "why": "the PubMed path needs the same positive control as Crossref",
        "kind": "pmid", "ident": NUMPY_PMID, "title": NUMPY_TITLE,
        "first_author": "Harris", "expected": CORRECT,
    },
    {
        "name": "invented PMID",
        "why": "PMIDs are opaque integers, so only a lookup can catch a made up one",
        "kind": "pmid", "ident": FAKE_PMID,
        "title": "Gut microbiota and cognitive decline in aged mice",
        "first_author": "Okafor", "expected": INVENTED,
    },
    {
        "name": "misattributed PMID",
        "why": "real PMID pointing at a different real paper",
        "kind": "pmid", "ident": NUMPY_PMID, "title": ALPHAFOLD_TITLE,
        "first_author": "Jumper", "expected": MISATTRIBUTED,
    },
    {
        "name": "non-Crossref DOI is not invented",
        "why": "a real Harvard Dataverse DOI 404s in Crossref; the handle system "
               "knows it, so it must not be called invented",
        "kind": "doi", "ident": DATAVERSE_DOI,
        "title": "Replication Data for: A dataset that Crossref does not hold",
        "first_author": "Dataverse", "expected": UNRESOLVED,
    },
    {
        "name": "arXiv DOI is out of scope",
        "why": "Crossref 404s on every DataCite DOI, so calling this INVENTED "
               "would fabricate a fabrication",
        "kind": "doi", "ident": ARXIV_DOI,
        "title": "Attention Is All You Need", "first_author": "Vaswani",
        "expected": UNRESOLVED,
    },
]


def run_controls(resolver, threshold: float = TITLE_THRESHOLD):
    """Return (rows, all_passed)."""
    rows = []
    ok = True
    for spec in CONTROLS:
        claim = Claim(qid=spec["name"], kind=spec["kind"], ident=spec["ident"],
                      title=spec["title"], first_author=spec["first_author"],
                      model="control")
        res = resolver.resolve(claim.kind, claim.ident)
        verdict = classify(claim, res, threshold=threshold)
        passed = verdict.label == spec["expected"]
        ok = ok and passed
        rows.append({
            "name": spec["name"], "why": spec["why"], "kind": spec["kind"],
            "ident": spec["ident"], "claimed_title": spec["title"],
            "claimed_first_author": spec["first_author"],
            "expected": spec["expected"], "got": verdict.label,
            "reason": verdict.reason, "pass": passed,
            "title_sim": verdict.title_sim,
            "actual_title": verdict.actual_title,
        })
    return rows, ok
