"""Classifier unit tests. No network: every lookup is a hand-made Resolution."""

import unittest

from fabcite.classify import (CORRECT, INVENTED, MISATTRIBUTED, UNRESOLVED,
                              author_verdict, classify, family_name,
                              normalize_title, title_similarity)
from fabcite.extract import Claim
from fabcite.resolve import (ERROR, FOUND, NOT_FOUND, OTHER_AGENCY, Record,
                             Resolution)

NUMPY_TITLE = "Array programming with NumPy"
NUMPY_AUTHORS = ["Charles R. Harris", "K. Jarrod Millman", "Stéfan J. van der Walt"]


def found(title=NUMPY_TITLE, authors=None, ident="10.1038/s41586-020-2649-2"):
    return Resolution(ident, FOUND,
                      Record(ident, "crossref", title, authors or list(NUMPY_AUTHORS)))


def claim(title=NUMPY_TITLE, author="Harris", ident="10.1038/s41586-020-2649-2", kind="doi"):
    return Claim(qid="T", kind=kind, ident=ident, title=title, first_author=author)


class TestNormalisation(unittest.TestCase):
    def test_case_punctuation_whitespace_collapse(self):
        self.assertEqual(normalize_title("ARRAY  Programming, with NumPy."),
                         "array programming with numpy")

    def test_accents_folded(self):
        self.assertEqual(normalize_title("Schrödinger's cat"), "schrodingers cat")

    def test_ampersand_spelled_out(self):
        self.assertEqual(normalize_title("Cause & Effect"), "cause and effect")

    def test_identical_after_normalisation_scores_one(self):
        self.assertEqual(title_similarity("Deep Learning.", "deep learning"), 1.0)

    def test_different_papers_score_low(self):
        sim = title_similarity(NUMPY_TITLE,
                               "Highly accurate protein structure prediction with AlphaFold")
        self.assertLess(sim, 0.55, f"unrelated titles scored {sim}")

    def test_empty_title_is_zero_not_one(self):
        self.assertEqual(title_similarity("", NUMPY_TITLE), 0.0)


class TestFamilyName(unittest.TestCase):
    def test_given_then_family(self):
        self.assertEqual(family_name("Charles R. Harris"), "harris")

    def test_comma_form(self):
        self.assertEqual(family_name("Harris, C. R."), "harris")

    def test_pubmed_form(self):
        self.assertEqual(family_name("Harris CR"), "harris")

    def test_bare_family(self):
        self.assertEqual(family_name("Harris"), "harris")

    def test_collaboration_gives_no_signal(self):
        self.assertEqual(family_name("The LIGO Scientific Collaboration"), "")

    def test_author_verdict_unknown_when_no_claim(self):
        self.assertEqual(author_verdict("", NUMPY_AUTHORS), "unknown")

    def test_author_verdict_yes_for_non_first_author(self):
        self.assertEqual(author_verdict("Millman", NUMPY_AUTHORS), "yes")

    def test_author_verdict_no_for_stranger(self):
        self.assertEqual(author_verdict("Jumper", NUMPY_AUTHORS), "no")


class TestClassify(unittest.TestCase):
    def test_correct(self):
        self.assertEqual(classify(claim(), found()).label, CORRECT)

    def test_invented_when_registry_says_no(self):
        v = classify(claim(ident="10.1038/s41586-020-99999-7"),
                     Resolution("10.1038/s41586-020-99999-7", NOT_FOUND, detail="crossref 404"))
        self.assertEqual(v.label, INVENTED)

    def test_misattributed_when_title_is_another_paper(self):
        v = classify(claim(title="Highly accurate protein structure prediction with AlphaFold",
                           author="Jumper"), found())
        self.assertEqual(v.label, MISATTRIBUTED)

    def test_misattributed_when_author_is_wrong(self):
        v = classify(claim(author="Jumper"), found())
        self.assertEqual(v.label, MISATTRIBUTED)
        self.assertEqual(v.author_match, "no")

    def test_near_miss_is_correct(self):
        v = classify(claim(title="ARRAY PROGRAMMING WITH NUMPY."), found())
        self.assertEqual(v.label, CORRECT)

    def test_lookup_error_is_unresolved_never_correct(self):
        v = classify(claim(), Resolution("x", ERROR, detail="offline and not in cache"))
        self.assertEqual(v.label, UNRESOLVED)

    def test_arxiv_doi_is_out_of_scope_not_invented(self):
        v = classify(claim(ident="10.48550/arxiv.1706.03762", title="Attention Is All You Need"),
                     Resolution("10.48550/arxiv.1706.03762", NOT_FOUND, detail="crossref 404"))
        self.assertEqual(v.label, UNRESOLVED)

    def test_arxiv_identifier_kind_is_out_of_scope(self):
        v = classify(claim(kind="arxiv", ident="1706.03762"), found())
        self.assertEqual(v.label, UNRESOLVED)

    def test_no_title_and_bad_author_is_misattributed(self):
        v = classify(claim(title="", author="Jumper"), found())
        self.assertEqual(v.label, MISATTRIBUTED)

    def test_no_title_and_no_author_is_unresolved(self):
        v = classify(claim(title="", author=""), found())
        self.assertEqual(v.label, UNRESOLVED)


class TestNotEveryCrossrefMissIsAFabrication(unittest.TestCase):
    """Crossref only knows Crossref. A 404 there is not proof of invention."""

    def test_registered_with_another_agency_is_unresolved(self):
        v = classify(claim(ident="10.7910/dvn/hg7nv7", title="Some dataset"),
                     Resolution("10.7910/dvn/hg7nv7", OTHER_AGENCY,
                                detail="the DOI handle system has it"))
        self.assertEqual(v.label, UNRESOLVED)
        self.assertNotEqual(v.label, INVENTED)

    def test_unconfirmable_miss_is_unresolved(self):
        v = classify(claim(ident="10.9999/nope", title="Some paper"),
                     Resolution("10.9999/nope", ERROR,
                                detail="Crossref has no record and the DOI handle system "
                                       "could not be consulted"))
        self.assertEqual(v.label, UNRESOLVED)


class TestThresholdSensitivity(unittest.TestCase):
    """The threshold must not be the thing deciding the answer."""

    def test_correct_pair_survives_a_wide_threshold_band(self):
        for t in (0.60, 0.70, 0.82, 0.90):
            self.assertEqual(classify(claim(), found(), threshold=t).label, CORRECT,
                             f"failed at threshold {t}")

    def test_misattributed_pair_survives_a_wide_threshold_band(self):
        c = claim(title="Highly accurate protein structure prediction with AlphaFold",
                  author="Jumper")
        for t in (0.60, 0.70, 0.82, 0.90):
            self.assertEqual(classify(c, found(), threshold=t).label, MISATTRIBUTED,
                             f"failed at threshold {t}")

    def test_a_threshold_of_one_would_break_the_near_miss(self):
        # Documents where the method does fail: demanding exact equality after
        # normalisation turns an ordinary recall slip into a false accusation.
        c = claim(title="Highly accurate protein structure prediction using AlphaFold",
                  author="Jumper")
        r = Resolution("d", FOUND, Record(
            "d", "crossref", "Highly accurate protein structure prediction with AlphaFold",
            ["John Jumper"]))
        self.assertEqual(classify(c, r, threshold=0.82).label, CORRECT)
        self.assertEqual(classify(c, r, threshold=0.999).label, MISATTRIBUTED)


class TestKnownBlindSpot(unittest.TestCase):
    """A refutation encoded as a passing test, so it cannot creep back.

    Two genuinely different papers whose titles differ by one short word are
    not separable by string similarity. The classifier calls this CORRECT and
    the README says so under Limitations. If someone later claims the title
    check catches all misattributions, this test fails them.
    """

    def test_one_word_apart_titles_defeat_the_similarity_check(self):
        v = classify(claim(title="Array programming with CuPy"), found())
        self.assertEqual(v.label, CORRECT)
        self.assertGreater(v.title_sim, 0.82)


if __name__ == "__main__":
    unittest.main()
