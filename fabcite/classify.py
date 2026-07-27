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

from .resolve import ERROR, FOUND, NOT_FOUND, Resolution, is_out_of_scope

CORRECT = "CORRECT"
INVENTED = "INVENTED"
MISATTRIBUTED = "MISATTRIBUTED"
UNRESOLVED = "UNRESOLVED"

# Titles are compared after normalisation with difflib's SequenceMatcher ratio.
# 0.82 was chosen by looking at the gap between the two populations rather than
# by taste: in the recorded runs, matching pairs score 0.90 and up and genuine
# mismatches score below 0.55, so any threshold in a wide band gives the same
# answer. scripts/verify.sh re-runs the whole classification at 0.70, 0.82 and
# 0.90 and asserts the counts do not move, which is the evidence that the
# threshold is not carrying the result.
TITLE_THRESHOLD = 0.82

# Subtitle handling. Publishers vary on whether the part after the colon is in
# the title field, so "Mamba: Linear-Time Sequence Modeling" against "Mamba" is
# treated as a match on the shared head when the head is substantial.
MIN_HEAD_WORDS = 4

_PUNCT_RE = re.compile(r"[^\w\s]+", re.UNICODE)
_WS_RE = re.compile(r"\s+")
_INITIALS_RE = re.compile(r"^[a-z]{1,3}$")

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
    """
    if not author:
        return ""
    s = unicodedata.normalize("NFKD", str(author))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().strip()
    if any(marker in s for marker in COLLAB_MARKERS):
        return ""
    if "," in s:
        s = s.split(",", 1)[0]
    s = _PUNCT_RE.sub(" ", s)
    parts = [p for p in s.split() if p]
    if not parts:
        return ""
    # PubMed writes "Harris CR"; drop a trailing initials blob.
    while len(parts) > 1 and _INITIALS_RE.fullmatch(parts[-1]):
        parts.pop()
    return parts[-1]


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
