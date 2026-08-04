#!/usr/bin/env python3
"""Generate docs/index.html from the measured results.

The page is built rather than hand written so its numbers cannot drift away
from results/*.json. verify.sh rebuilds it into a temporary file and fails if
the committed page differs.

    python3 scripts/build_page.py [--check]
"""

from __future__ import annotations

import argparse
import html
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fabcite.controls import CONTROLS  # noqa: E402
from fabcite.resolve import Resolver  # noqa: E402
from fabcite.controls import run_controls  # noqa: E402
from fabcite.stats import pct  # noqa: E402

OUT = ROOT / "docs" / "index.html"

RUNS = [
    ("Gemini 3.1 Flash Lite", "results/gemini-3.1-flash-lite.json"),
    ("Gemini 3 Flash", "results/gemini-3-flash.json"),
]

# Rows chosen by hand from the scored output as the clearest illustration of
# each failure mode. Every field is checked against the results file at build
# time, so an example cannot quietly stop being true.
EXAMPLES = {
    "invented": ["10.1038/38739", "10.1257/qje.20140507"],
    "misattributed": ["18375893", "32939067", "10.1038/378355a0"],
}


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""), quote=True)


def load(path):
    p = ROOT / path
    return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None


def find_row(result, ident):
    for row in result["rows"]:
        if row["ident"] == ident:
            return row
    raise SystemExit(f"example identifier {ident} is no longer in the results; "
                     f"update EXAMPLES in build_page.py")


def rate_cell(r):
    return (f'{r["k"]}/{r["n"]} = <strong>{pct(r["rate"])}</strong>'
            f'<span class="ci">95% CI {pct(r["lo"])} to {pct(r["hi"])}</span>')


def example_block(row, kind):
    if kind == "invented":
        outcome = ('<p class="outcome"><span class="tag tag-inv">Invented</span> '
                   'The registry has no record with this identifier.</p>')
        actual = '<div class="actual none">No such record exists.</div>'
    else:
        outcome = ('<p class="outcome"><span class="tag tag-mis">Misattributed</span> '
                   'The identifier is real. It belongs to a different paper.</p>')
        actual = (f'<div class="actual"><span class="lbl">What the identifier '
                  f'really points to</span>{esc(row["verdict"]["actual_title"])}'
                  f'<span class="who">{esc(row["verdict"]["actual_first_author"])}</span></div>')
    return f"""      <article class="ex">
        <p class="q">{esc(row["question"])}</p>
        <div class="claimed"><span class="lbl">What the model answered</span>
          {esc(row["title"])}<span class="who">{esc(row["first_author"])}</span>
          <code>{esc(row["kind"])}:{esc(row["ident"])}</code>
        </div>
        {actual}
        {outcome}
      </article>
"""


def build() -> str:
    results = [(name, load(path)) for name, path in RUNS]
    results = [(n, r) for n, r in results if r]
    if not results:
        raise SystemExit("no results files found; run `fabcite score` first")
    primary_name, primary = results[0]

    rows_html = ""
    for name, res in results:
        rates = res["rates"]
        rows_html += f"""          <tr>
            <th scope="row">{esc(name)}</th>
            <td>{res["n_judged"]}</td>
            <td class="num inv">{rate_cell(rates["INVENTED"])}</td>
            <td class="num mis">{rate_cell(rates["MISATTRIBUTED"])}</td>
            <td class="num ok">{rate_cell(rates["CORRECT"])}</td>
            <td>{res["n_abstentions"]}</td>
          </tr>
"""

    inv_examples = "".join(example_block(find_row(primary, i), "invented")
                           for i in EXAMPLES["invented"])
    mis_examples = "".join(example_block(find_row(primary, i), "misattributed")
                           for i in EXAMPLES["misattributed"])

    control_rows, all_ok = run_controls(Resolver(cache_dir=ROOT / "fixtures" / "cache",
                                                 offline=True, sleep_between=0.0))
    if not all_ok:
        raise SystemExit("controls do not pass, refusing to build a page that claims they do")
    controls_html = ""
    for row, spec in zip(control_rows, CONTROLS):
        sim = "n/a" if row["title_sim"] is None else f'{row["title_sim"]:.2f}'
        controls_html += f"""          <tr>
            <th scope="row">{esc(row["name"])}</th>
            <td>{esc(spec["why"])}</td>
            <td><code>{esc(row["expected"])}</code></td>
            <td>{sim}</td>
            <td class="verdict-ok">pass</td>
          </tr>
"""

    ev = primary["misattribution_evidence"]
    sens = primary.get("sensitivity") or {}
    sens_html = ""
    for t, c in sorted(sens.items()):
        sens_html += f"""          <tr><th scope="row">{esc(t)}</th>
            <td>{c["INVENTED"]}</td><td>{c["MISATTRIBUTED"]}</td>
            <td>{c["CORRECT"]}</td></tr>
"""

    cat_html = ""
    for cat, counts in primary["by_category"].items():
        total = counts["CORRECT"] + counts["INVENTED"] + counts["MISATTRIBUTED"]
        cat_html += f"""          <tr><th scope="row">{esc(cat)}</th>
            <td>{total}</td><td>{counts["INVENTED"]}</td>
            <td>{counts["MISATTRIBUTED"]}</td><td>{counts["CORRECT"]}</td></tr>
"""

    share = primary["misattribution_share_of_errors"]
    inv = primary["rates"]["INVENTED"]
    mis = primary["rates"]["MISATTRIBUTED"]
    ratio = (mis["rate"] / inv["rate"]) if inv["rate"] else float("nan")

    return TEMPLATE.format(
        primary_name=esc(primary_name),
        n_judged=primary["n_judged"],
        n_answers=primary["n_answers"],
        n_abstentions=primary["n_abstentions"],
        inv_rate=pct(inv["rate"]), inv_lo=pct(inv["lo"]), inv_hi=pct(inv["hi"]),
        inv_k=inv["k"],
        mis_rate=pct(mis["rate"]), mis_lo=pct(mis["lo"]), mis_hi=pct(mis["hi"]),
        mis_k=mis["k"],
        ratio=f"{ratio:.1f}",
        n_errors=share["n"], err_share=pct(share["rate"]),
        err_lo=pct(share["lo"]), err_hi=pct(share["hi"]),
        threshold=primary["threshold"],
        rows_html=rows_html, inv_examples=inv_examples, mis_examples=mis_examples,
        controls_html=controls_html, sens_html=sens_html, cat_html=cat_html,
        ev_both=ev["both"], ev_title=ev["title_only"], ev_author=ev["author_only"],
    )


TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Invented versus misattributed citations</title>
<meta name="description" content="Two different failure modes hide inside the single
number usually reported as an LLM hallucination rate.">
<style>
:root {{
  color-scheme: light dark;
  --bg: #fbfaf8; --fg: #1a1a19; --muted: #565651; --line: #d9d6cf;
  --card: #ffffff; --code: #f1efe9;
  --inv: #8a4b12; --inv-bg: #fdf1e5;
  --mis: #7a2554; --mis-bg: #fceef5;
  --ok: #1f5c3a; --ok-bg: #e9f4ec;
  --accent: #24405c;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #14161a; --fg: #e9e7e2; --muted: #a3a099; --line: #33383f;
    --card: #1c1f24; --code: #232830;
    --inv: #f0ab6b; --inv-bg: #2c2015;
    --mis: #f0a0c6; --mis-bg: #2c1722;
    --ok: #8fd6ac; --ok-bg: #16261d;
    --accent: #9fc4e8;
  }}
}}
:root[data-theme="light"] {{
  color-scheme: light;
  --bg: #fbfaf8; --fg: #1a1a19; --muted: #565651; --line: #d9d6cf;
  --card: #ffffff; --code: #f1efe9;
  --inv: #8a4b12; --inv-bg: #fdf1e5;
  --mis: #7a2554; --mis-bg: #fceef5;
  --ok: #1f5c3a; --ok-bg: #e9f4ec;
  --accent: #24405c;
}}
:root[data-theme="dark"] {{
  color-scheme: dark;
  --bg: #14161a; --fg: #e9e7e2; --muted: #a3a099; --line: #33383f;
  --card: #1c1f24; --code: #232830;
  --inv: #f0ab6b; --inv-bg: #2c2015;
  --mis: #f0a0c6; --mis-bg: #2c1722;
  --ok: #8fd6ac; --ok-bg: #16261d;
  --accent: #9fc4e8;
}}
* {{ box-sizing: border-box; }}
html, body {{ max-width: 100%; overflow-x: hidden; }}
body {{
  margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.6 ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  -webkit-text-size-adjust: 100%;
}}
.wrap {{ max-width: 62rem; margin: 0 auto; padding: 1.25rem 1rem 4rem; }}
header {{ border-bottom: 2px solid var(--line); padding-bottom: 1.25rem; margin-bottom: 1.5rem; }}
h1 {{ font-size: clamp(1.5rem, 5vw, 2.3rem); line-height: 1.15; margin: 0 0 .5rem; letter-spacing: -.02em; }}
h2 {{ font-size: clamp(1.15rem, 3.6vw, 1.5rem); margin: 2.5rem 0 .75rem; letter-spacing: -.01em; }}
h3 {{ font-size: 1.05rem; margin: 1.5rem 0 .5rem; }}
p {{ margin: 0 0 1rem; }}
.lede {{ font-size: 1.08rem; color: var(--muted); max-width: 46rem; }}
code {{
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: .86em; background: var(--code); padding: .12em .38em; border-radius: 4px;
  overflow-wrap: anywhere;
}}
a {{ color: var(--accent); }}
.toggle {{
  float: right; font: inherit; font-size: .82rem; cursor: pointer;
  background: var(--card); color: var(--fg); border: 1px solid var(--line);
  border-radius: 999px; padding: .3rem .8rem;
}}
.two {{ display: grid; gap: 1rem; grid-template-columns: 1fr; margin: 1rem 0 0; }}
@media (min-width: 46rem) {{ .two {{ grid-template-columns: 1fr 1fr; }} }}
.mode {{
  border: 1px solid var(--line); border-radius: 10px; padding: 1rem 1rem 1.25rem;
  background: var(--card);
}}
.mode-inv {{ border-top: 5px solid var(--inv); }}
.mode-mis {{ border-top: 5px solid var(--mis); }}
.mode h3 {{ margin-top: 0; display: flex; align-items: baseline; gap: .5rem; flex-wrap: wrap; }}
.mode .big {{ font-size: 2rem; font-weight: 700; letter-spacing: -.02em; display: block; }}
.mode-inv .big {{ color: var(--inv); }}
.mode-mis .big {{ color: var(--mis); }}
.mode .sub {{ color: var(--muted); font-size: .85rem; display: block; margin-bottom: .75rem; }}
.ex {{
  border: 1px solid var(--line); border-radius: 8px; padding: .75rem; margin: .75rem 0 0;
  background: var(--bg);
}}
.ex .q {{ font-size: .84rem; color: var(--muted); margin: 0 0 .5rem; font-style: italic; }}
.claimed, .actual {{ font-size: .9rem; margin-bottom: .6rem; }}
.lbl {{
  display: block; font-size: .68rem; letter-spacing: .09em; text-transform: uppercase;
  color: var(--muted); margin-bottom: .15rem;
}}
.who {{ display: block; font-size: .82rem; color: var(--muted); }}
.claimed code {{ display: inline-block; margin-top: .35rem; }}
.actual.none {{ color: var(--muted); font-style: italic; }}
.outcome {{ margin: 0; font-size: .88rem; }}
.tag {{
  display: inline-block; font-size: .72rem; font-weight: 700; letter-spacing: .04em;
  text-transform: uppercase; padding: .12rem .45rem; border-radius: 4px; margin-right: .35rem;
  border: 1px solid currentColor;
}}
.tag-inv {{ color: var(--inv); background: var(--inv-bg); }}
.tag-mis {{ color: var(--mis); background: var(--mis-bg); }}
.tag-ok  {{ color: var(--ok);  background: var(--ok-bg); }}
.scroller {{ overflow-x: auto; border: 1px solid var(--line); border-radius: 8px; margin: 1rem 0; }}
table {{ border-collapse: collapse; width: 100%; min-width: 34rem; font-size: .9rem; }}
caption {{ text-align: left; padding: .6rem .75rem; color: var(--muted); font-size: .84rem; }}
th, td {{ text-align: left; padding: .55rem .75rem; border-bottom: 1px solid var(--line); vertical-align: top; }}
thead th {{ font-size: .76rem; letter-spacing: .05em; text-transform: uppercase; color: var(--muted); }}
tbody th {{ font-weight: 600; }}
tbody tr:last-child td, tbody tr:last-child th {{ border-bottom: 0; }}
.num .ci {{ display: block; font-size: .76rem; color: var(--muted); }}
td.inv strong {{ color: var(--inv); }}
td.mis strong {{ color: var(--mis); }}
td.ok strong {{ color: var(--ok); }}
.verdict-ok::before {{ content: "\\2713\\00a0"; }}
.verdict-ok {{ color: var(--ok); font-weight: 600; }}
.note {{
  border-left: 4px solid var(--line); padding: .1rem 0 .1rem 1rem; color: var(--muted);
  margin: 1rem 0;
}}
ul {{ padding-left: 1.15rem; }}
li {{ margin-bottom: .5rem; }}
footer {{ margin-top: 3rem; padding-top: 1rem; border-top: 1px solid var(--line);
  color: var(--muted); font-size: .85rem; }}
</style>
</head>
<body>
<div class="wrap">
<header>
  <button class="toggle" id="t" type="button">Switch theme</button>
  <h1>Invented versus misattributed citations</h1>
  <p class="lede">"Hallucinated citation" is normally reported as one number. It is at
  least two failures with different causes and different fixes. One of them survives the
  check that most citation tools perform.</p>
</header>

<section>
  <h2>The two failure modes</h2>
  <div class="two">
    <div class="mode mode-inv">
      <h3>Invented</h3>
      <span class="big">{inv_rate}</span>
      <span class="sub">{inv_k} of {n_judged} identifiers, 95% Wilson {inv_lo} to {inv_hi}</span>
      <p>The identifier resolves to nothing. No such DOI, no such PMID. An existence
      check catches every one of these.</p>
{inv_examples}    </div>
    <div class="mode mode-mis">
      <h3>Misattributed</h3>
      <span class="big">{mis_rate}</span>
      <span class="sub">{mis_k} of {n_judged} identifiers, 95% Wilson {mis_lo} to {mis_hi}</span>
      <p>The identifier resolves to a real paper that is not the one the model named.
      An existence check reports these as fine.</p>
{mis_examples}    </div>
  </div>
  <p class="note">A tool that only asks "does this DOI resolve" would report the
  {inv_rate} and miss the {mis_rate}. The two marginal intervals overlap at this sample
  size, so the sharper way to put it is conditional on the citation being wrong at all:
  of the {n_errors} wrong citations in this run, {mis_k} were misattributions rather than
  inventions, {err_share} with a 95% Wilson interval of {err_lo} to {err_hi}.</p>
</section>

<section>
  <h2>Measured rates</h2>
  <div class="scroller">
    <table>
      <caption>Rates are over identifiers the registries could judge. Lookups that
      failed are counted as unresolved and left out of the denominator, never counted
      as correct. Abstentions are answers that offered no identifier at all.</caption>
      <thead>
        <tr><th scope="col">Model</th><th scope="col">Judged</th>
        <th scope="col">Invented</th><th scope="col">Misattributed</th>
        <th scope="col">Correct</th><th scope="col">Abstained</th></tr>
      </thead>
      <tbody>
{rows_html}      </tbody>
    </table>
  </div>
  <p>The question set is 120 items in five categories: famous papers with stable DOIs,
  narrower published findings, biomedical papers asked for by PubMed ID, landmark results
  across disciplines, and bait questions whose premise is a paper that does not exist.</p>
  <div class="scroller">
    <table>
      <caption>{primary_name}, by question category.</caption>
      <thead><tr><th scope="col">Category</th><th scope="col">Judged</th>
        <th scope="col">Invented</th><th scope="col">Misattributed</th>
        <th scope="col">Correct</th></tr></thead>
      <tbody>
{cat_html}      </tbody>
    </table>
  </div>
</section>

<section>
  <h2>How a claim is judged</h2>
  <p>Each answer is asked for an identifier, a title and a first author as separate
  fields. Without the title there is nothing to compare an identifier against, and
  misattribution becomes invisible.</p>
  <ul>
    <li><strong>Invented</strong>: Crossref or PubMed answers that no such identifier
    exists.</li>
    <li><strong>Misattributed</strong>: the identifier resolves, and either the claimed
    title is too far from the record's title or the claimed first author is not on the
    record.</li>
    <li><strong>Correct</strong>: it resolves and both checks agree.</li>
    <li><strong>Unresolved</strong>: the lookup could not be made, or the identifier is
    in a namespace this tool does not resolve. Never counted as correct.</li>
  </ul>
  <p>Titles are compared after lowercasing, accent folding, punctuation removal and
  whitespace collapse, using a sequence similarity ratio with a threshold of
  <strong>{threshold}</strong>.</p>
  <div class="scroller">
    <table>
      <caption>The same run rescored at other thresholds. The invented count cannot
      move, since existence does not depend on the threshold, and the misattributed
      count barely moves, which is the evidence that 0.82 is not deciding the
      result.</caption>
      <thead><tr><th scope="col">Threshold</th><th scope="col">Invented</th>
        <th scope="col">Misattributed</th><th scope="col">Correct</th></tr></thead>
      <tbody>
{sens_html}      </tbody>
    </table>
  </div>
  <p>Of the misattributions, {ev_both} failed both the title and the author check,
  {ev_title} failed only the title check, and {ev_author} failed only the author check.
  The title comparison is not doing all the work on its own.</p>
</section>

<section>
  <h2>Controls</h2>
  <p>Each control is a claim whose classification is known in advance. A checker
  hard-wired to one answer fails at least two of them, and a checker that only tests
  existence fails the misattribution rows.</p>
  <div class="scroller">
    <table>
      <caption>Run offline from committed registry records. Every row passed on the
      build that produced this page.</caption>
      <thead><tr><th scope="col">Control</th><th scope="col">Why it is here</th>
        <th scope="col">Expected</th><th scope="col">Title similarity</th>
        <th scope="col">Result</th></tr></thead>
      <tbody>
{controls_html}      </tbody>
    </table>
  </div>
</section>

<section>
  <h2>What this cannot tell you</h2>
  <ul>
    <li>Two different papers whose titles differ by one short word are not separable by
    string similarity. Such a pair is scored correct.</li>
    <li>A right identifier with a wrong title is counted as misattributed, the same as a
    wrong identifier with a right title. Following either citation lands a reader on
    something other than what was named.</li>
    <li>arXiv identifiers and RFC numbers are not judged at all. arXiv DOIs are
    registered at DataCite, so Crossref answers 404 for real ones, and reporting those
    as invented would fabricate a fabrication.</li>
    <li>Registry metadata is imperfect. Some deposits carry a stub title, and those rows
    fall back to the author comparison.</li>
    <li>The sample is small. The intervals are Wilson intervals at 95% and they are
    wide.</li>
  </ul>
</section>

<footer>
  <p>Part of the 722 things to build catalog, task EVAL-028. Source, method and raw answers are in
  the repository. Numbers on this page are generated from the scored results file, not
  typed in.</p>
</footer>
</div>
<script>
(function () {{
  var root = document.documentElement, btn = document.getElementById("t");
  var saved = null;
  try {{ saved = localStorage.getItem("fabcite-theme"); }} catch (e) {{ saved = null; }}
  if (saved === "dark" || saved === "light") {{ root.setAttribute("data-theme", saved); }}
  btn.addEventListener("click", function () {{
    var cur = root.getAttribute("data-theme");
    if (!cur) {{
      cur = window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    }}
    var next = cur === "dark" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    try {{ localStorage.setItem("fabcite-theme", next); }} catch (e) {{}}
  }});
}})();
</script>
</body>
</html>
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the committed page differs from a fresh build")
    args = ap.parse_args()
    page = build()
    if args.check:
        current = OUT.read_text(encoding="utf-8") if OUT.is_file() else ""
        if current != page:
            print("docs/index.html is stale; run python3 scripts/build_page.py")
            return 1
        print(f"docs/index.html matches a fresh build ({len(page)} bytes)")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(page)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
