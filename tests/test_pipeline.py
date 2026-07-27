"""End to end over the committed run, replayed from the committed cache.

No network. If these numbers change, either the recorded answers changed or the
classifier did, and both deserve a look before the README is updated.
"""

import json
import pathlib
import tempfile
import unittest

from fabcite.classify import CORRECT, INVENTED, MISATTRIBUTED, UNRESOLVED
from fabcite.controls import run_controls
from fabcite.resolve import Resolver
from fabcite.score import score_answers, sensitivity

ROOT = pathlib.Path(__file__).resolve().parent.parent
RUN = ROOT / "runs" / "gemini-3.1-flash-lite.jsonl"
CACHE = ROOT / "fixtures" / "cache"

EXPECTED = {CORRECT: 67, INVENTED: 9, MISATTRIBUTED: 21, UNRESOLVED: 1}
EXPECTED_JUDGED = 97
EXPECTED_ABSTENTIONS = 23


def load_answers():
    return [json.loads(line) for line in RUN.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def offline_resolver(cache=CACHE):
    return Resolver(cache_dir=cache, offline=True, sleep_between=0.0)


class TestRecordedRun(unittest.TestCase):
    def setUp(self):
        self.answers = load_answers()

    def test_run_is_complete(self):
        self.assertEqual(len(self.answers), 120)
        self.assertTrue(all(not a.get("error") for a in self.answers))

    def test_counts_match_the_published_numbers(self):
        result = score_answers(self.answers, offline_resolver())
        self.assertEqual(result["counts"], EXPECTED)
        self.assertEqual(result["n_judged"], EXPECTED_JUDGED)
        self.assertEqual(result["n_abstentions"], EXPECTED_ABSTENTIONS)

    def test_unresolved_is_outside_the_denominator(self):
        result = score_answers(self.answers, offline_resolver())
        total_judged = sum(result["rates"][k]["k"] for k in (CORRECT, INVENTED, MISATTRIBUTED))
        self.assertEqual(total_judged, result["n_judged"])
        self.assertEqual(result["rates"][CORRECT]["n"], EXPECTED_JUDGED)

    def test_invented_and_misattributed_are_both_present(self):
        # A run with zero of either would make the project's central claim
        # untestable, so the fixture has to contain both failure modes.
        result = score_answers(self.answers, offline_resolver())
        self.assertGreater(result["counts"][INVENTED], 0)
        self.assertGreater(result["counts"][MISATTRIBUTED], 0)

    def test_misattribution_is_not_only_the_title_check(self):
        result = score_answers(self.answers, offline_resolver())
        evidence = result["misattribution_evidence"]
        self.assertGreater(evidence["both"] + evidence["author_only"], 0,
                           "every misattribution came from the title alone")

    def test_threshold_band_does_not_move_the_answer(self):
        counts = sensitivity(self.answers, offline_resolver())
        invented = {c[INVENTED] for c in counts.values()}
        self.assertEqual(len(invented), 1, f"invented count moved with threshold: {counts}")
        mis = [c[MISATTRIBUTED] for c in counts.values()]
        self.assertLessEqual(max(mis) - min(mis), 2,
                             f"misattributed count is threshold sensitive: {counts}")

    def test_every_row_carries_its_evidence(self):
        result = score_answers(self.answers, offline_resolver())
        for row in result["rows"]:
            self.assertIn(row["verdict"]["label"], EXPECTED)
            self.assertTrue(row["verdict"]["reason"])
            if row["verdict"]["label"] in (CORRECT, MISATTRIBUTED):
                self.assertTrue(row["verdict"]["actual_title"] or
                                row["verdict"]["actual_first_author"],
                                f"{row['ident']} has a verdict but no record to justify it")


class TestOfflineCannotFakeAPass(unittest.TestCase):
    """A dead registry must produce UNRESOLVED, never CORRECT."""

    def test_empty_cache_gives_no_correct_and_no_invented(self):
        answers = load_answers()
        with tempfile.TemporaryDirectory() as tmp:
            result = score_answers(answers, offline_resolver(pathlib.Path(tmp)))
        self.assertEqual(result["counts"][CORRECT], 0)
        self.assertEqual(result["counts"][INVENTED], 0)
        self.assertEqual(result["counts"][MISATTRIBUTED], 0)
        self.assertEqual(result["n_judged"], 0)
        self.assertGreater(result["counts"][UNRESOLVED], 90)


class TestControlsOffline(unittest.TestCase):
    def test_all_controls_pass_from_the_committed_cache(self):
        rows, ok = run_controls(offline_resolver())
        failed = [r["name"] for r in rows if not r["pass"]]
        self.assertTrue(ok, f"controls failed: {failed}")
        self.assertGreaterEqual(len(rows), 9)

    def test_controls_cover_every_label(self):
        rows, _ = run_controls(offline_resolver())
        self.assertEqual({r["expected"] for r in rows},
                         {CORRECT, INVENTED, MISATTRIBUTED, UNRESOLVED})


if __name__ == "__main__":
    unittest.main()
