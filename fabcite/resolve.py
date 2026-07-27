"""Resolve DOIs against Crossref and PMIDs against PubMed E-utilities.

The cache layout, the polite-pool User-Agent, the "prune to the fields we read"
idea and the found / not-found / error tri-state are adapted from the sibling
project `retraction-check` (JesseRWeigel/retraction-check, retraction_check/
crossref.py and pubmed.py). Copied rather than imported, because reaching across
project directories would couple two repos that ship separately.

What is different here: this project needs the *bibliographic content* of a
record, not only whether it exists, so titles and the full author list are kept
and PubMed is queried for its own metadata instead of being used purely as a
PMID-to-DOI bridge.

Four outcomes are kept distinct and never collapsed:

    FOUND         the registry returned a record
    NOT_FOUND     no such identifier exists, confirmed by the DOI handle system
                  for DOIs, since Crossref's 404 only means "not ours"
    OTHER_AGENCY  the DOI is real but registered outside Crossref
    ERROR         we could not ask, or the answer was unusable

ERROR must never be read as any of the others. An unreachable Crossref would
otherwise turn every real DOI into a fabrication, or, worse, an offline run
would silently mark everything correct.
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import re
import time
import urllib.error
import urllib.parse
import urllib.request

CROSSREF_API = "https://api.crossref.org/works/"
PUBMED_ESUMMARY = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi"
VERSION = "0.1.0"

# A mailto puts Crossref requests in the polite pool. No address is baked in
# because this repo is public; set FABCITE_MAILTO to opt in.
MAILTO_ENV = "FABCITE_MAILTO"

FOUND = "found"
NOT_FOUND = "not-found"
ERROR = "error"
# The DOI is registered, but not with Crossref, so Crossref's 404 says nothing
# about whether the model made it up. Kept separate from NOT_FOUND because
# collapsing the two invents fabrications.
OTHER_AGENCY = "other-agency"

# The DOI handle system answers for every registration agency, so it is the
# authority on whether a DOI exists at all. Crossref only knows its own.
HANDLE_API = "https://doi.org/api/handles/"

# DOI prefixes that Crossref does not register. arXiv DOIs (10.48550/arXiv.*)
# live at DataCite, so Crossref answers 404 for every one of them, real or not.
# Routing those through Crossref would report genuine arXiv preprints as
# fabricated, which is the exact error this project exists to avoid making.
NON_CROSSREF_PREFIXES = ("10.48550/", "10.5281/", "10.5061/")

_TAG_RE = re.compile(r"<[^>]+>")


def default_cache_dir() -> pathlib.Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return pathlib.Path(base) / "fabricated-citations"


def user_agent(mailto: str | None) -> str:
    ua = f"fabricated-citations/{VERSION} (+https://github.com/JesseRWeigel/fabricated-citations)"
    if mailto:
        ua += f" (mailto:{mailto})"
    return ua


class Record:
    """Normalised bibliographic record, whatever registry it came from."""

    def __init__(self, ident: str, source: str, title: str, authors: list[str],
                 year: str | None = None, container: str | None = None,
                 doi: str | None = None):
        self.ident = ident
        self.source = source
        self.title = title
        self.authors = authors
        self.year = year
        self.container = container
        self.doi = doi

    def as_dict(self) -> dict:
        return {
            "ident": self.ident, "source": self.source, "title": self.title,
            "authors": self.authors, "year": self.year,
            "container": self.container, "doi": self.doi,
        }


class Resolution:
    """The outcome of one lookup. See the module docstring for the statuses."""

    def __init__(self, ident: str, status: str, record: Record | None = None,
                 detail: str = "", from_cache: bool = False):
        self.ident = ident
        self.status = status
        self.record = record
        self.detail = detail
        self.from_cache = from_cache

    def as_dict(self) -> dict:
        return {
            "ident": self.ident, "status": self.status, "detail": self.detail,
            "record": self.record.as_dict() if self.record else None,
            "from_cache": self.from_cache,
        }


def _clean_title(raw) -> str:
    if isinstance(raw, list):
        raw = raw[0] if raw else ""
    return _TAG_RE.sub(" ", str(raw or "")).strip()


class Resolver:
    """Crossref plus PubMed, with a shared on-disk cache.

    offline=True forbids all network access; anything not already cached comes
    back as ERROR rather than as a guess.
    """

    def __init__(self, cache_dir: pathlib.Path | None = None,
                 mailto: str | None = None, offline: bool = False,
                 timeout: float = 30.0, sleep_between: float = 0.34,
                 max_age_days: float = 90.0):
        base = pathlib.Path(cache_dir) if cache_dir else default_cache_dir()
        self.crossref_dir = base / "crossref"
        self.pubmed_dir = base / "pubmed"
        self.handle_dir = base / "handle"
        self.mailto = mailto or os.environ.get(MAILTO_ENV) or None
        self.offline = offline
        self.timeout = timeout
        self.sleep_between = sleep_between
        self.max_age = max_age_days * 86400
        self.hits = 0
        self.misses = 0
        self.network_errors: list[str] = []

    # -- cache -------------------------------------------------------------

    def _crossref_path(self, doi: str) -> pathlib.Path:
        digest = hashlib.sha1(doi.encode("utf-8")).hexdigest()
        return self.crossref_dir / digest[:2] / f"{digest}.json"

    def _pubmed_path(self, pmid: str) -> pathlib.Path:
        return self.pubmed_dir / f"{pmid}.json"

    def _read_cache(self, path: pathlib.Path) -> dict | None:
        if not path.is_file():
            return None
        try:
            rec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if rec.get("status") == ERROR:
            return None
        if not self.offline and self.max_age > 0:
            if time.time() - rec.get("fetched", 0) > self.max_age:
                return None
        return rec

    def _write_cache(self, path: pathlib.Path, rec: dict) -> None:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(rec, sort_keys=True, indent=1), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:  # pragma: no cover - disk problems only
            self.network_errors.append(f"cache write failed for {path}: {exc}")

    def _get_json(self, url: str) -> tuple[dict | None, str]:
        req = urllib.request.Request(url, headers={"User-Agent": user_agent(self.mailto)})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8")), ""
        except urllib.error.HTTPError as exc:
            return None, f"HTTP {exc.code}"
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            return None, str(exc)

    # -- crossref ----------------------------------------------------------

    def crossref(self, doi: str) -> Resolution:
        doi = doi.strip().lower()
        path = self._crossref_path(doi)
        cached = self._read_cache(path)
        if cached is not None:
            self.hits += 1
            return self._crossref_from_cache(doi, cached, from_cache=True)
        if self.offline:
            self.misses += 1
            return Resolution(doi, ERROR, detail="offline and not in cache")

        url = CROSSREF_API + urllib.parse.quote(doi, safe="")
        payload, err = self._get_json(url)
        self.misses += 1
        if self.sleep_between:
            time.sleep(self.sleep_between)
        if payload is None:
            if err == "HTTP 404":
                rec = {"status": NOT_FOUND, "ident": doi, "fetched": time.time()}
                self._write_cache(path, rec)
                return self._crossref_from_cache(doi, rec)
            self.network_errors.append(f"crossref {doi}: {err}")
            return Resolution(doi, ERROR, detail=err)


        msg = payload.get("message", {})
        issued = (msg.get("issued") or {}).get("date-parts") or [[None]]
        rec = {
            "status": FOUND,
            "ident": doi,
            "fetched": time.time(),
            "title": _clean_title(msg.get("title")),
            "authors": [
                " ".join(x for x in (a.get("given"), a.get("family")) if x).strip()
                or a.get("name", "")
                for a in (msg.get("author") or [])
            ],
            "year": str(issued[0][0]) if issued and issued[0] and issued[0][0] else None,
            "container": _clean_title(msg.get("container-title")),
        }
        self._write_cache(path, rec)
        return self._crossref_from_cache(doi, rec)

    def _handle_path(self, doi: str) -> pathlib.Path:
        digest = hashlib.sha1(doi.encode("utf-8")).hexdigest()
        return self.handle_dir / digest[:2] / f"{digest}.json"

    def handle(self, doi: str) -> str:
        """Ask the DOI handle system whether this DOI is registered anywhere.

        Returns FOUND, NOT_FOUND or ERROR. Crossref's 404 only means "not ours":
        10.7910/DVN/HG7NV7 is a real Harvard Dataverse DOI and Crossref answers
        404 for it. Calling that invented would be a fabricated fabrication, so
        a Crossref miss is confirmed here before anything is called invented.
        """
        doi = doi.strip().lower()
        path = self._handle_path(doi)
        cached = self._read_cache(path)
        if cached is not None:
            self.hits += 1
            return cached.get("status", ERROR)
        if self.offline:
            self.misses += 1
            return ERROR

        payload, err = self._get_json(HANDLE_API + urllib.parse.quote(doi, safe="/"))
        self.misses += 1
        if self.sleep_between:
            time.sleep(self.sleep_between)
        if payload is None:
            if err == "HTTP 404":
                rec = {"status": NOT_FOUND, "ident": doi, "fetched": time.time()}
                self._write_cache(path, rec)
                return NOT_FOUND
            self.network_errors.append(f"handle {doi}: {err}")
            return ERROR
        # responseCode 1 means the handle resolved, 100 means no such handle.
        status = FOUND if payload.get("responseCode") == 1 else NOT_FOUND
        self._write_cache(path, {"status": status, "ident": doi, "fetched": time.time(),
                                 "responseCode": payload.get("responseCode")})
        return status

    def _crossref_from_cache(self, doi: str, rec: dict, from_cache: bool = False) -> Resolution:
        if rec.get("status") == NOT_FOUND:
            confirm = self.handle(doi)
            if confirm == FOUND:
                return Resolution(doi, OTHER_AGENCY, from_cache=from_cache,
                                  detail="not in Crossref, but the DOI handle system has it, "
                                         "so it is registered with another agency")
            if confirm == ERROR:
                return Resolution(doi, ERROR, from_cache=from_cache,
                                  detail="Crossref has no record and the DOI handle system "
                                         "could not be consulted, so this cannot be called "
                                         "invented")
            return Resolution(doi, NOT_FOUND, from_cache=from_cache,
                              detail="crossref 404, confirmed unregistered by the DOI "
                                     "handle system")
        return Resolution(
            doi, FOUND,
            record=Record(doi, "crossref", rec.get("title", ""), rec.get("authors", []),
                          rec.get("year"), rec.get("container"), doi),
            from_cache=from_cache,
        )

    # -- pubmed ------------------------------------------------------------

    def pubmed(self, pmid: str) -> Resolution:
        pmid = pmid.strip()
        path = self._pubmed_path(pmid)
        cached = self._read_cache(path)
        if cached is not None:
            self.hits += 1
            return self._pubmed_from_cache(pmid, cached, from_cache=True)
        if self.offline:
            self.misses += 1
            return Resolution(pmid, ERROR, detail="offline and not in cache")

        params = {"db": "pubmed", "retmode": "json", "id": pmid}
        if self.mailto:
            params["email"] = self.mailto
            params["tool"] = "fabricated-citations"
        payload, err = self._get_json(f"{PUBMED_ESUMMARY}?{urllib.parse.urlencode(params)}")
        self.misses += 1
        if self.sleep_between:
            time.sleep(self.sleep_between)
        if payload is None:
            self.network_errors.append(f"pubmed {pmid}: {err}")
            return Resolution(pmid, ERROR, detail=err)

        entry = (payload.get("result") or {}).get(pmid)
        if entry is None:
            rec = {"status": ERROR, "ident": pmid, "detail": "no entry in esummary result"}
            return Resolution(pmid, ERROR, detail=rec["detail"])
        if entry.get("error"):
            # PubMed's phrasing for an identifier it does not have.
            rec = {"status": NOT_FOUND, "ident": pmid, "fetched": time.time(),
                   "detail": str(entry["error"])}
            self._write_cache(path, rec)
            return self._pubmed_from_cache(pmid, rec)

        doi = None
        for aid in entry.get("articleids") or []:
            if aid.get("idtype") == "doi" and str(aid.get("value", "")).startswith("10."):
                doi = aid["value"].strip().lower()
                break
        rec = {
            "status": FOUND,
            "ident": pmid,
            "fetched": time.time(),
            "title": _clean_title(entry.get("title")),
            "authors": [a.get("name", "") for a in (entry.get("authors") or [])],
            "year": (entry.get("pubdate") or "")[:4] or None,
            "container": entry.get("fulljournalname") or entry.get("source"),
            "doi": doi,
        }
        self._write_cache(path, rec)
        return self._pubmed_from_cache(pmid, rec)

    @staticmethod
    def _pubmed_from_cache(pmid: str, rec: dict, from_cache: bool = False) -> Resolution:
        if rec.get("status") == NOT_FOUND:
            return Resolution(pmid, NOT_FOUND, detail=rec.get("detail", "pubmed has no such uid"),
                              from_cache=from_cache)
        return Resolution(
            pmid, FOUND,
            record=Record(pmid, "pubmed", rec.get("title", ""), rec.get("authors", []),
                          rec.get("year"), rec.get("container"), rec.get("doi")),
            from_cache=from_cache,
        )

    # -- dispatch ----------------------------------------------------------

    def resolve(self, kind: str, ident: str) -> Resolution:
        if kind == "doi":
            return self.crossref(ident)
        if kind == "pmid":
            return self.pubmed(ident)
        return Resolution(ident, ERROR, detail=f"no resolver for identifier kind {kind!r}")


def is_out_of_scope(kind: str, ident: str) -> str | None:
    """Return a reason string when we deliberately do not judge an identifier."""
    if kind not in ("doi", "pmid"):
        return f"{kind} identifiers are not resolved by this tool"
    if kind == "doi":
        low = ident.lower()
        for prefix in NON_CROSSREF_PREFIXES:
            if low.startswith(prefix):
                return f"DOI prefix {prefix} is registered outside Crossref"
    return None
