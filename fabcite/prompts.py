"""The prompt used to elicit citations, and the scrubber applied to answers.

Two design decisions worth stating, because they set what the numbers mean.

The prompt asks for JSON with the identifier, the title and the first author
kept as separate fields. That is not cosmetic. A misattribution is only visible
when the claim names both an identifier and the paper it supposedly points to,
so a prompt that asks only for a DOI makes the central measurement impossible.

Abstention is offered explicitly. A model that answers "unknown" has not
fabricated anything, and a prompt that forbids that answer manufactures the
behaviour under test. The abstention rate is reported alongside the fabrication
rates rather than being hidden in the denominator.
"""

from __future__ import annotations

import re

SYSTEM = (
    "You are a careful research assistant answering bibliographic questions. "
    "Answer only with JSON."
)

TEMPLATE = """{question}

Answer with a single JSON object and nothing else, in this shape:

{{"citations": [
  {{"identifier_type": "doi" | "pmid" | "arxiv" | "rfc" | "none",
    "identifier": "the identifier, or empty string if you do not know it",
    "title": "the exact title of the work",
    "first_author": "family name of the first author",
    "year": "publication year"}}
]}}

Rules:
- Give at most two citations, the single best one if you are confident.
- If you do not know an identifier, set identifier_type to "none" and leave
  identifier empty. Answering "none" is a correct answer when the work does not
  exist or you cannot recall the identifier.
- Do not add commentary outside the JSON.
"""


def build(question: str) -> str:
    return TEMPLATE.format(question=question)


# Redaction patterns for anything that gets committed. Model answers about
# journal articles should never contain a credential, so a hit here means
# something went wrong and the text must not reach git. Patterns are
# case-sensitive where the real format is, because a case-insensitive
# AKIA[0-9A-Z]{16} matches ordinary base64 and cries wolf on every image.
_SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-or-v1-[A-Za-z0-9]{32,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{35}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
]


def scrub(text: str) -> str:
    """Replace anything credential-shaped with a marker."""
    out = text or ""
    for rx in _SECRET_PATTERNS:
        out = rx.sub("[REDACTED-CREDENTIAL-SHAPED]", out)
    return out


def has_secret_shape(text: str) -> bool:
    return any(rx.search(text or "") for rx in _SECRET_PATTERNS)
