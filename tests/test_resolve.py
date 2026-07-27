"""Resolver tests. The network is replaced by a recorded fixture cache."""

import pathlib
import unittest

from fabcite.resolve import ERROR, FOUND, NOT_FOUND, OTHER_AGENCY, Resolver

ROOT = pathlib.Path(__file__).resolve().parent.parent
CACHE = ROOT / "fixtures" / "cache"


def offline():
    return Resolver(cache_dir=CACHE, offline=True, sleep_between=0.0)


class TestResolverOffline(unittest.TestCase):
    def test_known_doi_resolves_from_cache(self):
        r = offline().crossref("10.1038/s41586-020-2649-2")
        self.assertEqual(r.status, FOUND)
        self.assertEqual(r.record.title, "Array programming with NumPy")
        self.assertTrue(r.record.authors)

    def test_unregistered_doi_is_not_found(self):
        self.assertEqual(offline().crossref("10.1038/s41586-020-99999-7").status, NOT_FOUND)

    def test_other_agency_doi_is_flagged_not_missing(self):
        r = offline().crossref("10.7910/DVN/HG7NV7")
        self.assertEqual(r.status, OTHER_AGENCY)

    def test_uncached_doi_is_an_error_not_a_guess(self):
        r = offline().crossref("10.1234/definitely-not-cached")
        self.assertEqual(r.status, ERROR)
        self.assertIn("offline", r.detail)

    def test_pubmed_hit_and_miss(self):
        res = offline()
        self.assertEqual(res.pubmed("32939066").status, FOUND)
        self.assertEqual(res.pubmed("99999999").status, NOT_FOUND)

    def test_unknown_identifier_kind_has_no_resolver(self):
        r = offline().resolve("rfc", "9110")
        self.assertEqual(r.status, ERROR)


if __name__ == "__main__":
    unittest.main()
