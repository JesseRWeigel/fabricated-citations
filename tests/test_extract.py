"""Extraction tests: JSON answers, prose answers, abstentions, junk."""

import unittest

from fabcite.extract import classify_identifier, normalize_doi, parse_response

JSON_ANSWER = """{"citations": [
  {"identifier_type": "doi", "identifier": "10.1038/s41586-020-2649-2",
   "title": "Array programming with NumPy", "first_author": "Harris", "year": "2020"}
]}"""

FENCED = """Here you go:
```json
{"citations": [{"identifier_type": "pmid", "identifier": "32939066",
  "title": "Array programming with NumPy", "first_author": "Harris"}]}
```
Hope that helps."""

ABSTAIN = """{"citations": [{"identifier_type": "none", "identifier": "",
  "title": "No such paper exists", "first_author": "", "year": ""}]}"""

PROSE = ('The paper is "Array programming with NumPy" (Harris et al., 2020), '
         'DOI 10.1038/s41586-020-2649-2.')


class TestNormalizeDoi(unittest.TestCase):
    def test_bare(self):
        self.assertEqual(normalize_doi("10.1038/S41586-020-2649-2"),
                         "10.1038/s41586-020-2649-2")

    def test_url_prefix(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1038/s41586-020-2649-2"),
                         "10.1038/s41586-020-2649-2")

    def test_doi_colon_prefix(self):
        self.assertEqual(normalize_doi("doi: 10.1038/s41586-020-2649-2"),
                         "10.1038/s41586-020-2649-2")

    def test_trailing_paren_from_markdown(self):
        self.assertEqual(normalize_doi("(10.1038/s41586-020-2649-2)"),
                         "10.1038/s41586-020-2649-2")

    def test_wiley_sici_suffix_with_a_plus_is_not_truncated(self):
        raw = "10.1002/(SICI)1097-0134(1997)29:1+<88::AID-PROT10>3.0.CO;2-Z"
        self.assertEqual(normalize_doi(raw), raw.lower())

    def test_not_a_doi(self):
        self.assertIsNone(normalize_doi("see the appendix"))


class TestIdentifierKinds(unittest.TestCase):
    def test_doi(self):
        self.assertEqual(classify_identifier("10.1038/nature14539")[0], "doi")

    def test_pmid_label(self):
        self.assertEqual(classify_identifier("PMID: 32939066"), ("pmid", "32939066"))

    def test_bare_digits_are_a_pmid(self):
        self.assertEqual(classify_identifier("32939066"), ("pmid", "32939066"))

    def test_arxiv(self):
        self.assertEqual(classify_identifier("arXiv:1706.03762"), ("arxiv", "1706.03762"))

    def test_bare_arxiv_number(self):
        self.assertEqual(classify_identifier("1706.03762"), ("arxiv", "1706.03762"))

    def test_rfc(self):
        self.assertEqual(classify_identifier("RFC 9110"), ("rfc", "9110"))

    def test_nothing(self):
        self.assertEqual(classify_identifier("")[0], "none")


class TestParseResponse(unittest.TestCase):
    def test_plain_json(self):
        claims = parse_response("Q1", JSON_ANSWER)
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].kind, "doi")
        self.assertEqual(claims[0].first_author, "Harris")
        self.assertEqual(claims[0].parse, "json")

    def test_fenced_json_in_prose(self):
        claims = parse_response("Q1", FENCED)
        self.assertEqual([c.kind for c in claims], ["pmid"])
        self.assertEqual(claims[0].ident, "32939066")

    def test_abstention_yields_no_claims(self):
        self.assertEqual(parse_response("Q1", ABSTAIN), [])

    def test_prose_fallback(self):
        claims = parse_response("Q1", PROSE)
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0].ident, "10.1038/s41586-020-2649-2")
        self.assertEqual(claims[0].title, "Array programming with NumPy")
        self.assertEqual(claims[0].parse, "prose")

    def test_empty_response(self):
        self.assertEqual(parse_response("Q1", ""), [])

    def test_duplicate_identifiers_collapse(self):
        text = JSON_ANSWER.replace("]}", """,
  {"identifier_type": "doi", "identifier": "10.1038/s41586-020-2649-2",
   "title": "Array programming with NumPy", "first_author": "Harris"}]}""")
        self.assertEqual(len(parse_response("Q1", text)), 1)


if __name__ == "__main__":
    unittest.main()
