#!/usr/bin/env bash
# Verify fabricated-citations. Exit 0 only when the pipeline genuinely works.
#
#   1. Unit tests, hermetic.
#   2. The classification controls, replayed offline from fixtures/cache.
#   3. The recorded run rescored offline, printing the measured rates.
#   4. Threshold sensitivity, so the headline is not an artifact of 0.82.
#   5. An independent recount that shares no code with the scorer.
#   6. Negative controls: a classifier stubbed to one answer must fail.
#   7. A no-secrets sweep over everything git tracks.
#   8. Optional live registry check, gated, never required for exit 0.

set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

RUN=runs/gemini-3.1-flash-lite.jsonl
RESULTS=results/gemini-3.1-flash-lite.json
CACHE=fixtures/cache

fail=0
pass() { printf '  ok    %s\n' "$1"; }
bad()  { printf '  FAIL  %s\n' "$1"; fail=1; }

echo "1. unit tests"
# The exit code has to come from unittest, not from tail. Piping to tail and
# testing the pipeline status is the classic way to make a red suite look green.
set +e
python3 -m unittest discover -s tests -t . -q >/tmp/fabcite-tests.$$ 2>&1
tests_rc=$?
set -e
tail -3 /tmp/fabcite-tests.$$
rm -f /tmp/fabcite-tests.$$
if [ "$tests_rc" = 0 ]; then pass "unit tests"; else bad "unit tests (exit $tests_rc)"; fi

echo
echo "2. classification controls, offline from $CACHE"
if python3 -m fabcite controls --cache-dir "$CACHE" --offline; then
  pass "all controls behaved as specified"
else
  bad "a control did not behave as specified"
fi

echo
echo "3. measured rates, recorded run rescored offline"
if python3 -m fabcite score --answers "$RUN" --cache-dir "$CACHE" --offline; then
  pass "scored the recorded run"
else
  bad "scoring the recorded run"
fi

echo
echo "4. threshold sensitivity"
python3 - <<'PY' || fail=1
import json, pathlib, sys
from fabcite.resolve import Resolver
from fabcite.score import sensitivity

answers = [json.loads(l) for l in
           pathlib.Path("runs/gemini-3.1-flash-lite.jsonl").read_text().splitlines() if l.strip()]
counts = sensitivity(answers, Resolver(cache_dir=pathlib.Path("fixtures/cache"),
                                       offline=True, sleep_between=0.0))
for t, c in counts.items():
    print(f"  threshold {t}: {c}")
invented = {c["INVENTED"] for c in counts.values()}
mis = [c["MISATTRIBUTED"] for c in counts.values()]
if len(invented) != 1:
    print("  FAIL invented count moves with the title threshold")
    sys.exit(1)
if max(mis) - min(mis) > 2:
    print("  FAIL misattributed count is driven by the threshold")
    sys.exit(1)
print(f"  invented is threshold independent; misattributed moves by "
      f"{max(mis) - min(mis)} across 0.70 to 0.90")
PY
if [ "$fail" = 0 ]; then pass "the 0.82 threshold is not carrying the result"; fi

echo
echo "5. independent recount, no shared code with the scorer"
if python3 scripts/independent_recount.py "$RUN" "$RESULTS" "$CACHE"; then
  pass "two unrelated implementations agree"
else
  bad "independent recount disagrees with the published counts"
fi

echo
echo "6. negative controls: the checks above must be able to fail"
# Stub the classifier to a single constant answer and confirm the control suite
# notices. Without this, an implementation that returns CORRECT for everything
# would sail through section 2.
for forced in CORRECT INVENTED MISATTRIBUTED; do
  if python3 - "$forced" <<'PY'
import sys
from fabcite import classify as C, controls
forced = sys.argv[1]
C.classify = lambda claim, res, threshold=C.TITLE_THRESHOLD: C.Verdict(forced, "stubbed")
controls.classify = C.classify
from fabcite.resolve import Resolver
import pathlib
rows, ok = controls.run_controls(Resolver(cache_dir=pathlib.Path("fixtures/cache"),
                                          offline=True, sleep_between=0.0))
# A stub must fail the suite. Exit 0 here means "the stub was correctly caught".
sys.exit(0 if not ok else 1)
PY
  then pass "a classifier stubbed to always say $forced is caught"
  else bad "a classifier stubbed to always say $forced passed the controls"
  fi
done

echo
echo "7. no secrets, no home paths in tracked files"
# Home paths are checked over every tracked file with no exemptions, because
# nothing in this repo has a reason to name one.
if git ls-files -z | xargs -0 grep -nIE '/home/[a-z][a-z0-9_-]*/' 2>/dev/null; then
  bad "a tracked file contains an absolute home path"
else
  pass "no absolute home paths in tracked files"
fi
# Credential shapes are checked everywhere except the two files whose job is to
# define those shapes. Case-sensitive, because AKIA keys really are uppercase
# and a case-insensitive match hits ordinary base64.
if git ls-files -z | grep -zv -e 'fabcite/prompts.py' -e 'scripts/verify.sh' \
   | xargs -0 grep -nIE \
     'sk-[A-Za-z0-9_-]{20,}|AIza[0-9A-Za-z_-]{35}|gh[pousr]_[A-Za-z0-9]{36,}|AKIA[0-9A-Z]{16}' \
     2>/dev/null; then
  bad "a tracked file contains a credential-shaped string"
else
  pass "no credential-shaped strings in tracked files"
fi

echo
echo "8. the published page is not stale"
if python3 scripts/build_page.py --check; then
  pass "docs/index.html matches a fresh build from the results file"
else
  bad "docs/index.html is stale"
fi
# The browser check needs a Chromium that this repo does not vendor, so it runs
# only when told where to find playwright-core. Its output is pasted in the
# README under Status, from a run that actually happened.
if [ -n "${FABCITE_PLAYWRIGHT:-}" ] && command -v node >/dev/null 2>&1; then
  if node scripts/check_page.mjs "$FABCITE_PLAYWRIGHT"; then
    pass "browser check"
  else
    bad "browser check"
  fi
else
  echo "  SKIPPED  browser check. Set FABCITE_PLAYWRIGHT to a playwright-core"
  echo "           directory to run scripts/check_page.mjs here."
fi

echo
echo "9. live registry check (optional, never required)"
if curl -sf -m 20 -o /dev/null -A "fabricated-citations/verify" \
     "https://api.crossref.org/works/10.1038/s41586-020-2649-2"; then
  if python3 -m fabcite controls; then
    pass "live: controls pass against the real Crossref and PubMed"
  else
    bad "live: controls failed against the real registries"
  fi
  # doi.org is a different service from api.crossref.org, so this is a third
  # opinion on the invented DOIs rather than a rerun of the same query.
  invented_ok=1
  while read -r doi; do
    code=$(curl -s -o /dev/null -w "%{http_code}" -m 20 -A "fabricated-citations/verify" \
             "https://doi.org/api/handles/$doi")
    [ "$code" = "404" ] || { echo "    doi.org returned $code for $doi"; invented_ok=0; }
  done < <(python3 -c "
import json
rows = json.load(open('$RESULTS'))['rows']
for r in rows:
    if r['verdict']['label'] == 'INVENTED' and r['kind'] == 'doi':
        print(r['ident'])
")
  real=$(curl -s -o /dev/null -w "%{http_code}" -m 20 -A "fabricated-citations/verify" \
           "https://doi.org/api/handles/10.1038/s41586-020-2649-2")
  [ "$real" = "200" ] || { echo "    doi.org returned $real for a known real DOI"; invented_ok=0; }
  if [ "$invented_ok" = 1 ]; then
    pass "live: every INVENTED DOI is unknown to doi.org, and a real one is known"
  else
    bad "live: doi.org disagrees about which DOIs exist"
  fi
else
  echo "  SKIPPED  api.crossref.org unreachable. Sections 1 to 7 are offline and"
  echo "           still had to pass, so this run verified the pipeline, not the network."
fi

echo
if [ "$fail" = 0 ]; then echo "PASS"; else echo "FAIL"; fi
exit "$fail"
