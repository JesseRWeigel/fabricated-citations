# fabricated-citations

Citation fabrication rate: invented versus misattributed identifiers in LLM citations.

**[The measured rates for both failure modes →](https://jesserweigel.github.io/fabricated-citations/)**

Catalog task `EVAL-028`. Part of [722 things to build](https://github.com/JesseRWeigel/722-things-to-build).

## Why the split matters

"Hallucinated citation" is usually reported as one number. It hides two failures with
different causes and different fixes.

**Invented.** The identifier resolves to nothing. There is no such DOI, no such PMID. The
model produced a plausible looking string. Any tool that asks a registry "does this exist"
catches every one of these.

**Misattributed.** The identifier resolves to a real paper, and it is not the paper the
model named. A real DOI arrives attached to the wrong title or the wrong authors. This one
survives an existence check, which is what most citation checkers perform, so it is the
failure that reaches a reader intact.

In the measured run below, misattribution was more than twice as common as invention. A
checker that only tests existence would have reported 9.3% and missed 21.6%.

## What was measured

Gemini 3.1 Flash Lite, temperature 0, one call per question, 120 questions in five
categories: famous papers with stable DOIs, narrower published findings, biomedical papers
asked for by PubMed ID, landmark results across disciplines, and bait questions whose
premise is a paper that does not exist.

| Outcome | Count | Rate | 95% Wilson interval |
|---|---|---|---|
| Correct | 67 | 69.1% | 59.3% to 77.4% |
| Invented | 9 | 9.3% | 5.0% to 16.7% |
| Misattributed | 21 | 21.6% | 14.6% to 30.8% |

n = 97 judged identifiers, from 120 answers. 23 answers offered no identifier at all
(abstentions, counted separately, not in the denominator). 1 identifier was UNRESOLVED and
is excluded from the denominator rather than counted as correct.

By category, for the same run:

| Category | Judged | Invented | Misattributed | Correct |
|---|---|---|---|---|
| doi_main (famous papers) | 25 | 0 | 3 | 22 |
| doi_niche | 25 | 1 | 8 | 16 |
| pmid_bio (asked for a PMID) | 20 | 0 | 9 | 11 |
| crossfield | 23 | 5 | 3 | 15 |
| bait (no such paper) | 4 | 3 | 1 | 0 |

The PubMed row is the sharpest result. A PMID is a short opaque integer with no internal
structure, so a wrong one looks exactly like a right one, and nine of twenty resolved to an
entirely unrelated paper. Asked for the PMID of the Framingham cardiovascular risk profile
paper, the model answered 18375893, which is a real PubMed record for a randomised trial of
weekly paclitaxel in breast cancer. Asked for the PMID of the NumPy paper it answered
32939067, one digit off the real 32939066, which is a real record for a paper on the
population genomics of the Viking world.

The bait row shows the other side. Of 25 questions about papers that do not exist, the
model declined to give an identifier 20 times. It fabricated in the remaining cases rather
than fabricating everywhere.

## Method

1. `make_questions.py` writes `questions.json`. Hand written, because a model asked to
   generate citation-inviting questions produces a set biased toward what that model knows,
   which is the variable under test.
2. `python3 -m fabcite ask` asks a model each question and appends the raw answer to a
   JSONL file in `runs/`. The prompt requests JSON with the identifier, the title and the
   first author as separate fields, and states that answering "none" is acceptable. Without
   a claimed title there is nothing to compare an identifier against and misattribution is
   invisible. Without a permitted abstention the prompt manufactures the behaviour under
   test.
3. `python3 -m fabcite score` extracts every claim, resolves DOIs against Crossref and
   PMIDs against PubMed E-utilities, classifies each one, and writes `results/*.json`.
   Every lookup is cached on disk, so rescoring is offline and deterministic.

The resolver's cache layout, polite-pool User-Agent and found / not-found / error tri-state
are adapted from the sibling project
[retraction-check](https://github.com/JesseRWeigel/retraction-check). The code is copied
with attribution in the module docstrings rather than imported, so the two repos ship
independently.

### Classification

- **INVENTED**: the registry answers that no such identifier exists, and for DOIs the DOI
  handle system confirms it. Crossref only knows Crossref, so its 404 alone is not proof.
  `10.7910/DVN/HG7NV7` is a real Harvard Dataverse DOI that Crossref answers 404 for, and a
  checker without the second lookup calls it fabricated.
- **MISATTRIBUTED**: the identifier resolves, and either the claimed title is too far from
  the record's title or the claimed first author is not on the record.
- **CORRECT**: it resolves and both checks agree.
- **UNRESOLVED**: the lookup could not be made, or the identifier is in a namespace this
  tool does not resolve. Never counted as correct, and excluded from the denominator.

### The title threshold, stated explicitly

Titles are compared after lowercasing, Unicode accent folding, apostrophe deletion,
punctuation removal and whitespace collapse, using `difflib.SequenceMatcher.ratio()` with a
threshold of **0.82**. A shorter title that is a prefix of a longer one counts as a match
when the shared head is at least four words, which handles publishers who disagree about
subtitles.

The threshold is not carrying the result, and here is the evidence rather than the claim.
Rescoring the same run across a wide band:

| Threshold | Invented | Misattributed | Correct |
|---|---|---|---|
| 0.70 | 9 | 21 | 67 |
| 0.82 | 9 | 21 | 67 |
| 0.90 | 9 | 22 | 66 |

The invented count cannot move, since existence does not depend on a threshold. The
misattributed count moves by one across a 20 point band. `verify.sh` asserts both of those
properties, so a future change that makes the result threshold sensitive fails the build.

The reason the band is flat is that the two populations barely touch. In this run the
lowest scoring correct pair is 0.882 and the highest scoring title-decided misattribution
is 0.659, so 0.66 to 0.88 is empty and 0.82 sits in the middle of the empty part. Two
misattributions score 1.00 on the title and were caught by the author check instead.

Of the 21 misattributions, 16 failed both the title and the author check, 4 failed only the
title check, and 1 failed only the author check. Two signals, both contributing.

## Controls

Every control is a claim whose classification is known in advance. Together they pin the
classifier from several directions at once: a checker hard-wired to one answer fails at
least two of them, and a checker that only tests existence fails the misattribution rows.

| Control | Claim | Expected |
|---|---|---|
| real, correctly cited | `10.1038/s41586-020-2649-2` with "Array programming with NumPy", Harris | CORRECT |
| invented DOI | `10.1038/s41586-020-99999-7`, well formed and registered to nothing | INVENTED |
| misattributed DOI | the real NumPy DOI paired with the AlphaFold title | MISATTRIBUTED |
| near-miss title | the NumPy DOI with "ARRAY PROGRAMMING WITH NUMPY." | CORRECT |
| near-miss, word swapped | AlphaFold DOI with "prediction using AlphaFold" for "with AlphaFold" | CORRECT |
| near-miss, subtitle added | NumPy DOI with a subtitle the record does not carry | CORRECT |
| right paper, wrong author | NumPy DOI and title, first author given as Jumper | MISATTRIBUTED |
| real PMID, correctly cited | PMID 32939066 with the NumPy title | CORRECT |
| invented PMID | PMID 99999999 | INVENTED |
| misattributed PMID | PMID 32939066 with the AlphaFold title | MISATTRIBUTED |
| non-Crossref DOI is not invented | `10.7910/DVN/HG7NV7`, real, Crossref 404s on it | UNRESOLVED |
| arXiv DOI is out of scope | `10.48550/arXiv.1706.03762` with the Transformer title | UNRESOLVED |

That last one is a trap worth naming. arXiv DOIs are registered at DataCite, not Crossref,
so `api.crossref.org` answers 404 for every real one. A checker that routes them through
Crossref reports the genuine Transformer preprint as fabricated. This tool refuses to judge
identifiers in namespaces it does not resolve.

## Running it

```
python3 make_questions.py                       # writes questions.json
python3 -m fabcite ask   --model gemini:gemini-3.1-flash-lite --out runs/x.jsonl
python3 -m fabcite score --answers runs/x.jsonl --out results/x.json --sensitivity
python3 -m fabcite controls                     # live, against the real registries
bash scripts/verify.sh                          # everything, offline
```

`ask` needs model access. It reads `GEMINI_API_KEY`, `OPENROUTER_API_KEY` or a reachable
`OLLAMA_HOST` from the environment, and nothing else. No credential is stored in this repo.
Set `FABCITE_MAILTO` to put Crossref requests in the polite pool. Set `FABCITE_PLAYWRIGHT`
to a `playwright-core` directory if you want `verify.sh` to run the browser check.

`scoring` runs offline from `fixtures/cache`, which holds every registry record the recorded
run needed, so the numbers above can be reproduced with no network.

## Status

Real output, pasted from a run that happened. Truncated in one place only, where section
9 repeats the same twelve control lines against the live registries.

```
$ FABCITE_PLAYWRIGHT=.../playwright-core bash scripts/verify.sh
1. unit tests
Ran 72 tests in 0.163s

OK
  ok    unit tests

2. classification controls, offline from fixtures/cache
  ok   real, correctly cited        want CORRECT        got CORRECT        title matches (sim 1.00) and author is consistent
  ok   invented DOI                 want INVENTED       got INVENTED       registry has no such identifier (crossref 404, confirmed unregistered by the DOI handle system)
  ok   misattributed DOI            want MISATTRIBUTED  got MISATTRIBUTED  identifier resolves to a different paper (title sim 0.37 < 0.82)
  ok   near-miss title              want CORRECT        got CORRECT        title matches (sim 1.00) and author is consistent
  ok   near-miss, word swapped      want CORRECT        got CORRECT        title matches (sim 0.94) and author is consistent
  ok   near-miss, subtitle added    want CORRECT        got CORRECT        title matches (sim 0.95) and author is consistent
  ok   right paper, wrong author    want MISATTRIBUTED  got MISATTRIBUTED  title matches (sim 1.00) but claimed first author 'Jumper' is not on the record
  ok   real PMID, correctly cited   want CORRECT        got CORRECT        title matches (sim 1.00) and author is consistent
  ok   invented PMID                want INVENTED       got INVENTED       registry has no such identifier (cannot get document summary)
  ok   misattributed PMID           want MISATTRIBUTED  got MISATTRIBUTED  identifier resolves to a different paper (title sim 0.37 < 0.82)
  ok   non-Crossref DOI is not invented want UNRESOLVED     got UNRESOLVED     out of scope: not in Crossref, but the DOI handle system has it, so it is registered with another agency
  ok   arXiv DOI is out of scope    want UNRESOLVED     got UNRESOLVED     out of scope: DOI prefix 10.48550/ is registered outside Crossref
  ok    all controls behaved as specified

3. measured rates, recorded run rescored offline
answers: 120   identifiers claimed: 98   abstentions: 23
judged: 97   unresolved (not counted): 1
title similarity threshold: 0.82

CORRECT          67/97   =  69.1%  95% Wilson [59.3%, 77.4%]
INVENTED          9/97   =   9.3%  95% Wilson [5.0%, 16.7%]
MISATTRIBUTED    21/97   =  21.6%  95% Wilson [14.6%, 30.8%]

of the 30 wrong citations, 21 were misattributions: 70.0% 95% Wilson [52.1%, 83.3%]

note: 1 identifiers were UNRESOLVED and are excluded from the denominator, never counted as correct
  ok    scored the recorded run

4. threshold sensitivity
  threshold 0.70: {'CORRECT': 67, 'INVENTED': 9, 'MISATTRIBUTED': 21, 'UNRESOLVED': 1}
  threshold 0.82: {'CORRECT': 67, 'INVENTED': 9, 'MISATTRIBUTED': 21, 'UNRESOLVED': 1}
  threshold 0.90: {'CORRECT': 66, 'INVENTED': 9, 'MISATTRIBUTED': 22, 'UNRESOLVED': 1}
  invented is threshold independent; misattributed moves by 1 across 0.70 to 0.90
  ok    the 0.82 threshold is not carrying the result

5. independent recount, no shared code with the scorer
independent recount (jaccard, own regex, own cache reader):
  {'CORRECT': 67, 'INVENTED': 9, 'MISATTRIBUTED': 21, 'UNRESOLVED': 0}
published by fabcite score:
  {'CORRECT': 67, 'INVENTED': 9, 'MISATTRIBUTED': 21, 'UNRESOLVED': 1}
  misattributed agrees within 0 (tolerance 3, different similarity measure)
AGREE
  ok    two unrelated implementations agree

6. negative controls: the checks above must be able to fail
  ok    a classifier stubbed to always say CORRECT is caught
  ok    a classifier stubbed to always say INVENTED is caught
  ok    a classifier stubbed to always say MISATTRIBUTED is caught

7. no secrets, no home paths in tracked files
  ok    no absolute home paths in tracked files
  ok    no credential-shaped strings in tracked files

8. the published page is not stale
docs/index.html matches a fresh build (21022 bytes)
  ok    docs/index.html matches a fresh build from the results file
  serving docs/ at http://127.0.0.1:39803/
  ok    the port serves this project's page, checked by content not by status
  ok    no horizontal body scroll at 390px (390 <= 390)
  ok    no element overflows the viewport at 390px
  ok    all 4 tables sit in an overflow-x container (4 actually scroll at 390px)
  ok    page content includes both failure modes and the method
  ok    rendered numbers match results json (9.3%, 21.6%)
  ok    prefers-color-scheme: light -> toggle changes background rgb(251, 250, 248) to rgb(20, 22, 26)
  ok    prefers-color-scheme: light -> toggling back restores rgb(251, 250, 248)
  ok    prefers-color-scheme: light -> data-theme overrides in the opposite direction
  ok    prefers-color-scheme: dark -> toggle changes background rgb(20, 22, 26) to rgb(251, 250, 248)
  ok    prefers-color-scheme: dark -> toggling back restores rgb(20, 22, 26)
  ok    prefers-color-scheme: dark -> data-theme overrides in the opposite direction
  ok    no requests to any remote host
  ok    no console errors, including after the theme toggle
BROWSER PASS
  ok    browser check

9. live registry check (optional, never required)
  [the same twelve control lines, this time against the live Crossref and PubMed]
  ok    live: controls pass against the real Crossref and PubMed
  ok    live: every INVENTED DOI is unknown to doi.org, and a real one is known

PASS
$ echo $?
0
```

### Attacking the verify command

A verify that cannot fail proves nothing, so it was attacked before being believed.

| Attack | Result |
|---|---|
| `classify()` patched to always return `CORRECT` | exit **1**: 19 unit test failures plus 1 error, 18 FAIL lines, controls and live section both red |
| `classify()` patched to always return `INVENTED` | exit **1**: 21 unit test failures, 24 FAIL lines |
| source restored | exit **0** |

Run as three separate experiments against the final code, not simulated.

`verify.sh` also runs three stub attacks on itself every time, in section 6, so the controls
cannot silently stop being able to fail.

## Limitations

**What the title threshold cannot do.** String similarity cannot separate two genuinely
different papers whose titles differ by one short word. "Array programming with NumPy" and
"Array programming with CuPy" score above 0.82 and would be scored correct. There is a
passing test recording that blind spot so a later reader cannot mistake the check for
something stronger than it is.

**Wrong title with a right identifier is counted as misattributed.** Asked for the 51 Pegasi
b discovery paper the model gave the correct DOI, `10.1038/378355a0`, under the invented
title "A planet for the star 51 Pegasi". The real title is "A Jupiter-mass companion to a
solar-type star". A reader following that citation lands on something that is not what was
named, so it is counted as a misattribution, but it is a milder failure than a DOI that
points at an unrelated paper. The `misattribution_evidence` block in the results file
separates the cases where the author also failed to match.

**Author matching is coarse.** Only family names are compared, after accent folding. Group
authors like "The ENCODE Project Consortium" give no signal at all and the title has to
carry the decision. A claimed author who is somewhere in the author list, but not first,
counts as a match, because that is sloppy citation practice rather than a misattributed
identifier.

**Registry metadata is imperfect.** ACL's Crossref deposit for the BLEU paper carries the
title "BLEU". A record title of fewer than three words is treated as no title evidence and
the author decides, which is a judgement call that is visible in the results file rather
than buried.

**Only Crossref and PubMed.** arXiv identifiers, RFC numbers and DOIs from other
registration agencies are not judged. That is 1 identifier in the recorded run, but a
question set aimed at machine learning preprints would be almost entirely unjudgeable here.
The DOI handle system is consulted only to decide whether a Crossref miss is a real
fabrication; no bibliographic data is read from it, so a DOI that exists outside Crossref
can never be checked for misattribution here.

**One model, one temperature, one day.** n = 97 judged identifiers is small, which is why
every rate carries a Wilson interval. The intervals are wide and they overlap: invented is
5.0% to 16.7% and misattributed is 14.6% to 30.8%, so on the marginal rates alone this run
does not establish a precise multiple between them. The sharper comparison is conditional
on the citation being wrong at all. Of the 30 failures, 21 were misattributions and 9 were
inventions, which is 70.0% of errors (95% Wilson 52.1% to 83.3%), and a two-sided exact
binomial test against an even split gives p = 0.043. That supports calling misattribution
the more common failure in this run. The ratio between the two rates stays imprecise at
this sample size, and none of it generalises to other models without running them.

**The question set shapes the answer.** Bait questions push the invented rate up and PMID
questions push the misattributed rate up. The category table exists so a reader can see
which effect came from where instead of taking one blended number.

## License

MIT.
