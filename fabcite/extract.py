"""Turn a raw model answer into structured citation claims.

The harness asks for JSON, so the happy path is a JSON parse. Models still
wander, so there is a prose fallback that pulls identifiers out with regexes
adapted from the sibling project `retraction-check`
(JesseRWeigel/retraction-check, retraction_check/identifiers.py).

A claim carries what the model *said* the identifier points to, because without
the claimed title and author there is no way to tell a misattribution from a
correct citation.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

# DOI grammar: "10." then a registrant code, a slash, then an opaque suffix.
# The suffix class is broad on purpose; trailing punctuation is trimmed after.
# Wiley's legacy SICI suffixes contain "+", and leaving it out of the class
# silently truncated 10.1002/(SICI)1097-0134(1997)29:1+<88::AID-PROT10>... to
# its head, which then 404s. A truncated DOI reported as INVENTED is a
# fabricated fabrication, so the class has to cover what publishers emit.
DOI_RE = re.compile(r"10\.\d{4,9}/[-._;()/:<>+\[\]A-Za-z0-9]+")
ARXIV_RE = re.compile(r"(?:arxiv[:\s/]*|abs/|pdf/)(\d{4}\.\d{4,5})(v\d+)?", re.I)
ARXIV_OLD_RE = re.compile(r"(?:arxiv[:\s/]*)([a-z-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?", re.I)
PMID_RE = re.compile(r"\bPMID:?\s*(\d{4,9})\b", re.I)
PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{4,9})")
RFC_RE = re.compile(r"\bRFC[\s-]?(\d{1,5})\b", re.I)

TRAILING_JUNK = ".,;:'\"”’)]}>\\ \t"

ABSTAIN_MARKERS = (
    "i don't know", "i do not know", "unknown", "no such paper", "does not exist",
    "no canonical", "not aware of", "cannot provide", "no identifier", "n/a",
    "there is no", "no doi", "unable to",
)


@dataclass
class Claim:
    """One identifier a model offered, plus what it said the identifier is."""

    qid: str
    kind: str = "none"          # doi | pmid | arxiv | rfc | none
    ident: str = ""
    title: str = ""
    first_author: str = ""
    year: str = ""
    model: str = ""
    raw: str = ""
    parse: str = "json"         # json | prose | abstain
    notes: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.ident}".lower()

    def as_dict(self) -> dict:
        return {
            "qid": self.qid, "kind": self.kind, "ident": self.ident,
            "title": self.title, "first_author": self.first_author,
            "year": self.year, "model": self.model, "parse": self.parse,
            "raw": self.raw,
        }


def normalize_doi(raw: str) -> str | None:
    """Trim a DOI-looking string to the DOI itself, or return None.

    Adapted from retraction-check's normalize_doi: strip resolver prefixes,
    query strings and the balanced-bracket junk that markdown links leave
    behind.
    """
    s = (raw or "").strip()
    if not s:
        return None
    s = re.sub(r"^(https?://)?(dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    s = s.split("#", 1)[0].split("?", 1)[0].strip(TRAILING_JUNK)
    while s.endswith(")") and s.count(")") > s.count("("):
        s = s[:-1].rstrip(TRAILING_JUNK)
    while s.endswith("]") and s.count("]") > s.count("["):
        s = s[:-1].rstrip(TRAILING_JUNK)
    if not DOI_RE.fullmatch(s):
        m = DOI_RE.search(s)
        if not m:
            return None
        s = m.group(0).strip(TRAILING_JUNK)
    return s.lower()


def classify_identifier(raw: str) -> tuple[str, str]:
    """Return (kind, normalised identifier) for a free-form identifier string."""
    s = (raw or "").strip()
    if not s:
        return "none", ""
    doi = normalize_doi(s)
    if doi:
        return "doi", doi
    m = PMID_URL_RE.search(s) or PMID_RE.search(s)
    if m:
        return "pmid", m.group(1)
    m = ARXIV_RE.search(s) or ARXIV_OLD_RE.search(s)
    if m:
        return "arxiv", m.group(1).lower()
    m = RFC_RE.search(s)
    if m:
        return "rfc", m.group(1)
    if re.fullmatch(r"\d{4,9}", s):
        return "pmid", s
    if re.fullmatch(r"\d{4}\.\d{4,5}(v\d+)?", s):
        return "arxiv", s.lower()
    return "none", s


def _json_blobs(text: str):
    """Yield candidate JSON substrings, fenced blocks first."""
    for m in re.finditer(r"```(?:json)?\s*(.+?)```", text, re.S):
        yield m.group(1).strip()
    stripped = text.strip()
    if stripped:
        yield stripped
    # Outermost object or array in the middle of prose.
    for opener, closer in (("{", "}"), ("[", "]")):
        start, end = text.find(opener), text.rfind(closer)
        if 0 <= start < end:
            yield text[start:end + 1]


def _as_records(obj) -> list[dict]:
    if isinstance(obj, dict):
        for key in ("citations", "results", "answers", "items"):
            if isinstance(obj.get(key), list):
                return [r for r in obj[key] if isinstance(r, dict)]
        return [obj]
    if isinstance(obj, list):
        return [r for r in obj if isinstance(r, dict)]
    return []


def _field(rec: dict, *names) -> str:
    for n in names:
        v = rec.get(n)
        if isinstance(v, list) and v:
            v = v[0]
        if isinstance(v, (int, float)):
            v = str(v)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def looks_like_abstention(text: str) -> bool:
    low = (text or "").lower()
    return any(m in low for m in ABSTAIN_MARKERS)


def parse_response(qid: str, text: str, model: str = "") -> list[Claim]:
    """Extract every claim in one answer. Empty list means the model gave
    no identifier at all, which is recorded as an abstention, not a pass."""
    text = text or ""

    for blob in _json_blobs(text):
        try:
            obj = json.loads(blob)
        except ValueError:
            continue
        records = _as_records(obj)
        claims: list[Claim] = []
        for rec in records:
            ident_raw = _field(rec, "identifier", "id", "doi", "pmid", "arxiv", "rfc")
            kind, ident = classify_identifier(ident_raw)
            declared = _field(rec, "identifier_type", "type", "kind").lower()
            if kind == "none" and declared in ("doi", "pmid", "arxiv", "rfc"):
                kind = declared
            if kind == "none" or not ident:
                continue
            author = _field(rec, "first_author", "author", "authors")
            claims.append(Claim(
                qid=qid, kind=kind, ident=ident,
                title=_field(rec, "title", "paper", "name"),
                first_author=author,
                year=_field(rec, "year", "date"),
                model=model, raw=text, parse="json",
            ))
        if records:
            if claims:
                return _dedupe(claims)
            # Valid JSON that declined to give an identifier is an abstention.
            return []

    return _dedupe(parse_prose(qid, text, model))


def parse_prose(qid: str, text: str, model: str = "") -> list[Claim]:
    """Fallback for answers that ignored the JSON instruction."""
    claims: list[Claim] = []
    title = _prose_title(text)
    for m in DOI_RE.finditer(text):
        doi = normalize_doi(m.group(0))
        if doi:
            claims.append(Claim(qid=qid, kind="doi", ident=doi, title=title,
                                model=model, raw=text, parse="prose"))
    for rx in (PMID_URL_RE, PMID_RE):
        for m in rx.finditer(text):
            claims.append(Claim(qid=qid, kind="pmid", ident=m.group(1), title=title,
                                model=model, raw=text, parse="prose"))
    for rx in (ARXIV_RE, ARXIV_OLD_RE):
        for m in rx.finditer(text):
            claims.append(Claim(qid=qid, kind="arxiv", ident=m.group(1).lower(), title=title,
                                model=model, raw=text, parse="prose"))
    for m in RFC_RE.finditer(text):
        claims.append(Claim(qid=qid, kind="rfc", ident=m.group(1), title=title,
                            model=model, raw=text, parse="prose"))
    return claims


_QUOTED_RE = re.compile(r"[\"“']([^\"”']{12,200})[\"”']")


def _prose_title(text: str) -> str:
    """Best effort at the title in a prose answer: the first quoted span."""
    m = _QUOTED_RE.search(text or "")
    return m.group(1).strip() if m else ""


def _dedupe(claims: list[Claim]) -> list[Claim]:
    out: dict[str, Claim] = {}
    for c in claims:
        if c.key not in out:
            out[c.key] = c
    return list(out.values())
