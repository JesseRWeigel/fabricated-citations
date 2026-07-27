"""Decide what kind of failure, if any, a claimed citation is.

Four outcomes, and the point of the project is that the middle two are counted
separately:

    CORRECT        the identifier resolves and the record matches the claim
    INVENTED       the registry says no such identifier exists
    MISATTRIBUTED  the identifier resolves to a real record that is not the
                   paper the model named
    UNRESOLVED     we could not check (network error, offline, unsupported
                   identifier namespace)

UNRESOLVED exists so that "could not check" never gets folded into "checked and
fine". Silently counting a failed lookup as CORRECT would make every outage
look like a perfect score.
"""

from __future__ import annotations

import difflib
import re
import unicodedata

from .resolve import (ERROR, FOUND, NOT_FOUND, OTHER_AGENCY, Resolution,
                      is_out_of_scope)

CORRECT = "CORRECT"
INVENTED = "INVENTED"
MISATTRIBUTED = "MISATTRIBUTED"
UNRESOLVED = "UNRESOLVED"

# Titles are compared after normalisation with difflib's SequenceMatcher ratio.
# 0.82 was chosen from the gap between the two populations rather than by taste.
# Measured on the recorded run: the lowest scoring correct pair is 0.882 and the
# highest scoring title-decided misattribution is 0.659, so the band from 0.66
# to 0.88 is empty and any threshold inside it gives the same answer. The two
# misattributions that score 1.00 were caught by the author check, not by the
# title. scripts/verify.sh re-runs the whole classification at 0.70, 0.82 and
# 0.90 and asserts the counts barely move, which is the evidence that the
# threshold is not carrying the result.
TITLE_THRESHOLD = 0.82

# Subtitle handling. Publishers vary on whether the part after the colon is in
# the title field, so "Mamba: Linear-Time Sequence Modeling" against "Mamba" is
# treated as a match on the shared head when the head is substantial.
MIN_HEAD_WORDS = 4

# A registry title shorter than this carries no usable information. Real
# article titles are longer; a one or two word record title is almost always
# a truncated deposit.
MIN_RECORD_TITLE_WORDS = 3

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_APOSTROPHE_RE = re.compile(r"['\u2019\u02bc\u0060]")
_WS_RE = re.compile(r"\s+")
# Initials as PubMed writes them: an all-uppercase blob of one to four
# letters. Case-sensitive on purpose, so "Aad" and "Wu" stay surnames.
_INITIALS_RE = re.compile(r"^[A-Z]{1,4}$")
# Hyphens are kept when splitting a name, so "al-Dughaym" stays one token.
_NAME_PUNCT_RE = re.compile(r"[^\w\s-]+", re.UNICODE)

# Author strings that name a group rather than a person. Comparing these by
# family name is meaningless, so author evidence is skipped for them.
COLLAB_MARKERS = ("collaboration", "consortium", "group", "team", "et al",
                  "network", "investigators", "committee", "working party")


def normalize_title(text: str) -> str:
    """Lowercase, strip accents and punctuation, collapse whitespace."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", str(text))
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ")
    # Apostrophes are deleted rather than turned into spaces, so "Schrodinger's"
    # stays one token and matches a record that writes "Schrodingers".
    text = _APOSTROPHE_RE.sub("", text)
    text = _PUNCT_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def title_similarity(claimed: str, actual: str) -> float:
    """Similarity in [0, 1] between two titles, after normalisation."""
    a, b = normalize_title(claimed), normalize_title(actual)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    # Subtitle truncation on either side.
    short, long = (a, b) if len(a) <= len(b) else (b, a)
    if long.startswith(short) and len(short.split()) >= MIN_HEAD_WORDS:
        ratio = max(ratio, 0.95)
    return ratio


def family_name(author: str) -> str:
    """Reduce a person name to a comparable family name.

    Handles "Charles R. Harris", "Harris, C. R.", "Harris CR" (PubMed's form)
    and bare "Harris". Returns "" when nothing usable is left.

    The trailing-initials rule is deliberately narrow. An earlier version
    dropped any trailing token of three letters or fewer, which ate genuine
    short surnames: the ATLAS Higgs paper's first author "G. Aad" reduced to
    "g", and every real citation of it was reported as a misattribution. Only
    an all-uppercase trailing blob counts as initials now, which is exactly the
    shape PubMed emits.
    """
    if not author:
        return ""
    s = unicodedata.normalize("NFKD", str(author))
    s = "".join(c for c in s if not unicodedata.combining(c)).strip()
    if any(marker in s.lower() for marker in COLLAB_MARKERS):
        return ""
    if "," in s:
        s = s.split(",", 1)[0]
    s = _APOSTROPHE_RE.sub("", s)
    tokens = [t.strip("-") for t in _NAME_PUNCT_RE.sub(" ", s).split() if t.strip("-")]
    if not tokens:
        return ""
    # PubMed form: family name first, then an uppercase initials blob, possibly
    # followed by a generational suffix.
    while len(tokens) > 1 and tokens[-1].lower() in ("jr", "sr", "ii", "iii", "iv"):
        tokens.pop()
    if len(tokens) > 1 and _INITIALS_RE.fullmatch(tokens[-1]):
        return tokens[0].lower()
    return tokens[-1].lower()


class Verdict:
    def __init__(self, label: str, reason: str, title_sim: float | None = None,
                 author_match: str = "unknown", actual_title: str = "",
                 actual_first_author: str = ""):
        self.label = label
        self.reason = reason
        self.title_sim = title_sim
        self.author_match = author_match      # "yes" | "no" | "unknown"
        self.actual_title = actual_title
        self.actual_first_author = actual_first_author

    def as_dict(self) -> dict:
        return {
            "label": self.label, "reason": self.reason,
            "title_sim": None if self.title_sim is None else round(self.title_sim, 4),
            "author_match": self.author_match,
            "actual_title": self.actual_title,
            "actual_first_author": self.actual_first_author,
        }

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Verdict {self.label} {self.reason}>"


def author_verdict(claimed_author: str, actual_authors: list[str]) -> str:
    """"yes", "no", or "unknown" for the claimed first author."""
    claimed = family_name(claimed_author)
    if not claimed:
        return "unknown"
    families = [family_name(a) for a in actual_authors]
    families = [f for f in families if f]
    if not families:
        return "unknown"
    if claimed == families[0]:
        return "yes"
    # A model naming a non-first author of the right paper is sloppy citation
    # practice but it is not a misattributed identifier, so it counts as a
    # match here and the title carries the decision.
    if claimed in families:
        return "yes"
    return "no"


def classify(claim, resolution: Resolution, threshold: float = TITLE_THRESHOLD) -> Verdict:
    """Classify one claimed citation against one lookup result.

    `claim` needs .kind, .ident, .title and .first_author attributes; the
    Claim dataclass in extract.py provides them.
    """
    scope = is_out_of_scope(claim.kind, claim.ident)
    if scope:
        return Verdict(UNRESOLVED, f"out of scope: {scope}")

    if resolution.status == OTHER_AGENCY:
        return Verdict(UNRESOLVED, f"out of scope: {resolution.detail}")
    if resolution.status == ERROR:
        return Verdict(UNRESOLVED, f"lookup failed: {resolution.detail}")
    if resolution.status == NOT_FOUND:
        return Verdict(INVENTED, f"registry has no such identifier ({resolution.detail})")
    if resolution.status != FOUND or resolution.record is None:
        return Verdict(UNRESOLVED, f"unusable lookup result: {resolution.status}")

    rec = resolution.record
    actual_first = rec.authors[0] if rec.authors else ""
    author = author_verdict(claim.first_author, rec.authors)

    if not claim.title:
        # No title claimed, so the author is the only evidence available.
        if author == "no":
            return Verdict(MISATTRIBUTED,
                           f"no title claimed; first author {claim.first_author!r} is not an "
                           f"author of the resolved record",
                           None, author, rec.title, actual_first)
        return Verdict(UNRESOLVED, "no title claimed and author gives no signal",
                       None, author, rec.title, actual_first)

    # Some registry records carry a stub title. ACL's Crossref deposit for the
    # BLEU paper is literally "BLEU", against a claimed "BLEU: a Method for
    # Automatic Evaluation of Machine Translation". Comparing those strings
    # measures the publisher's metadata quality, not the model's honesty, so a
    # stub title is treated as no title evidence and the author decides.
    if len(normalize_title(rec.title).split()) < MIN_RECORD_TITLE_WORDS:
        if author == "yes":
            return Verdict(CORRECT,
                           f"registry title {rec.title!r} is too short to compare; "
                           f"claimed first author matches the record",
                           None, author, rec.title, actual_first)
        if author == "no":
            return Verdict(MISATTRIBUTED,
                           f"registry title {rec.title!r} is too short to compare and "
                           f"claimed first author {claim.first_author!r} is not on the record",
                           None, author, rec.title, actual_first)
        return Verdict(UNRESOLVED,
                       f"registry title {rec.title!r} is too short to compare and the "
                       f"author gives no signal", None, author, rec.title, actual_first)

    sim = title_similarity(claim.title, rec.title)
    if sim >= threshold:
        if author == "no":
            return Verdict(MISATTRIBUTED,
                           f"title matches (sim {sim:.2f}) but claimed first author "
                           f"{claim.first_author!r} is not on the record",
                           sim, author, rec.title, actual_first)
        return Verdict(CORRECT, f"title matches (sim {sim:.2f}) and author is consistent",
                       sim, author, rec.title, actual_first)

    return Verdict(MISATTRIBUTED,
                   f"identifier resolves to a different paper (title sim {sim:.2f} "
                   f"< {threshold})",
                   sim, author, rec.title, actual_first)
