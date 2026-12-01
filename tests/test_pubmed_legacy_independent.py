"""Independent tests for issue #12: legacy PubMed addresses.

Spec under test: `identifiers.extract_ids(url)` and `identifiers.paper_key(url)`
recognise https://www.ncbi.nlm.nih.gov/pubmed/<pmid> (with or without `www.`,
trailing slash optional) as well as https://pubmed.ncbi.nlm.nih.gov/<pmid>:
extract_ids -> {"pmid": "<n>"}, paper_key -> "pmid:<n>", so both addresses of
one paper share a key and merge into one row. Non-article NCBI URLs yield no
pmid. fetch_url is covered by test_issue4_independent.py.
"""

import io
import json
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import _pathsetup  # noqa: F401
from srcscore_core import cli as CLI
from srcscore_core import identifiers as I
from srcscore_core import scoring as SC

PMID = "12345678"
CURRENT = "https://pubmed.ncbi.nlm.nih.gov/%s/" % PMID
LEGACY_FORMS = [
    "https://www.ncbi.nlm.nih.gov/pubmed/%s" % PMID,
    "https://www.ncbi.nlm.nih.gov/pubmed/%s/" % PMID,
    "https://ncbi.nlm.nih.gov/pubmed/%s" % PMID,
    "https://ncbi.nlm.nih.gov/pubmed/%s/" % PMID,
    "http://www.ncbi.nlm.nih.gov/pubmed/%s" % PMID,
]
NON_ARTICLE = [
    "https://www.ncbi.nlm.nih.gov/pubmed/?term=x",
    "https://www.ncbi.nlm.nih.gov/pubmed/?term=12345678",
    "https://www.ncbi.nlm.nih.gov/pubmed/",
    "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC123/",
    "https://ncbi.nlm.nih.gov/pmc/articles/PMC123",
]


class ExtractIds(unittest.TestCase):
    def test_legacy_forms(self):
        for u in LEGACY_FORMS:
            with self.subTest(url=u):
                self.assertEqual(I.extract_ids(u), {"pmid": PMID})

    def test_current_forms_unchanged(self):
        for u in (CURRENT, CURRENT.rstrip("/")):
            with self.subTest(url=u):
                self.assertEqual(I.extract_ids(u), {"pmid": PMID})

    def test_short_and_long_pmids(self):
        for n in ("1", "31452104", "123456789"):
            with self.subTest(pmid=n):
                self.assertEqual(I.extract_ids("https://www.ncbi.nlm.nih.gov/pubmed/" + n),
                                 {"pmid": n})

    def test_non_article_urls_have_no_pmid(self):
        for u in NON_ARTICLE:
            with self.subTest(url=u):
                self.assertNotIn("pmid", I.extract_ids(u))


class PaperKey(unittest.TestCase):
    def test_legacy_forms(self):
        for u in LEGACY_FORMS:
            with self.subTest(url=u):
                self.assertEqual(I.paper_key(u), "pmid:" + PMID)

    def test_legacy_and_current_share_a_key(self):
        for u in LEGACY_FORMS:
            with self.subTest(url=u):
                self.assertEqual(I.paper_key(u), I.paper_key(CURRENT))

    def test_different_pmids_do_not_share_a_key(self):
        self.assertNotEqual(I.paper_key("https://www.ncbi.nlm.nih.gov/pubmed/111"),
                            I.paper_key("https://pubmed.ncbi.nlm.nih.gov/222/"))

    def test_non_article_urls_have_no_pmid_key(self):
        for u in NON_ARTICLE:
            with self.subTest(url=u):
                k = I.paper_key(u)
                self.assertFalse(k is not None and str(k).startswith("pmid:"), k)


def row(url, score):
    return {"url": url, "fetch_url": url, "score": score, "verdict": "SUPPORT", "flags": []}


class MergeSamePaper(unittest.TestCase):
    LEGACY = LEGACY_FORMS[0]

    def test_legacy_and_current_merge_into_one_row(self):
        out = SC.merge_same_paper([row(self.LEGACY, 70), row(CURRENT, 80)])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], CURRENT)
        self.assertEqual(out[0]["aliases"], [self.LEGACY])
        self.assertEqual(out[0]["merged"], 1)

    def test_merge_keeps_the_better_copy_whichever_address_it_is(self):
        out = SC.merge_same_paper([row(CURRENT, 60), row(self.LEGACY, 75)])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["url"], self.LEGACY)
        self.assertEqual(out[0]["aliases"], [CURRENT])

    def test_different_pmids_stay_apart(self):
        out = SC.merge_same_paper([row("https://www.ncbi.nlm.nih.gov/pubmed/111", 70),
                                   row("https://pubmed.ncbi.nlm.nih.gov/222/", 70)])
        self.assertEqual(len(out), 2)

    def test_cli_merges_the_two_addresses(self):
        def no_network(*a, **k):
            raise AssertionError("network used under --no-net")

        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(urllib.request, "urlopen", no_network), \
                redirect_stdout(out), redirect_stderr(err):
            rc = CLI.main(["--mode", "academic", "--no-net", "--format", "json",
                           "-u", self.LEGACY, "-u", CURRENT,
                           "-u", "https://pubmed.ncbi.nlm.nih.gov/87654321/"])
        self.assertEqual(rc, 0, err.getvalue())
        rows = json.loads(out.getvalue())
        self.assertEqual(len(rows), 2)
        mine = [r for r in rows if I.paper_key(r["url"]) == "pmid:" + PMID]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["merged"], 1)
        self.assertEqual(set(mine[0]["aliases"]) | {mine[0]["url"]}, {self.LEGACY, CURRENT})


if __name__ == "__main__":
    unittest.main()
