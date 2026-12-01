"""Independent tests for the 2026-12-01 decision: official-docs has no
SEO/commentary path penalty.

Spec under test (black box, through policy.load_policy/apply_mode,
scoring.score_one, scoring.match_tier and the CLI):

* In official-docs `seo_path_patterns` is empty; no URL path gets an
  SEO/commentary/listicle penalty, and neither `off-reference-path` nor
  `seo-path` is ever flagged. Signals are all off in this mode, so a URL that
  trips no other penalty scores exactly its tier base.
* The other path reads still apply in official-docs: stale-version,
  non-content, wrong-variant.
* The other modes keep the base listicle read: -6 with flag `seo-path`.
"""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _pathsetup  # noqa: F401
from srcscore_core import cli as CLI
from srcscore_core import policy as P
from srcscore_core import scoring as SC

OD = "official-docs"
OTHER_MODES = ["academic", "non-academic", "community-opinion", "news"]
PATH_READ_FLAGS = ("off-reference-path", "seo-path")

# Every segment the removed official-docs commentary read used to match.
FORMER_OD_PATTERNS = [
    "/blog/", "/blogs/", "/news/", "/newsroom/", "/press/", "/customers/",
    "/customer-stories/", "/case-studies/", "/case-study/", "/success-stories/",
    "/testimonials/", "/pricing/", "/webinars/", "/podcast/", "/announcements/",
    "/releases/tag/", "/best-", "/top-10", "/top-5", "/top-7", "/ultimate-guide",
    "/everything-you-need-to-know", "-in-2023", "-in-2024", "/what-is-",
    "/complete-guide-to", "/beginners-guide",
]


class NullCache:
    def get(self, k):
        return None

    def put(self, k, v):
        pass


def merged(mode):
    return P.apply_mode(P.load_policy(), mode)


def score(policy, url, field="cs"):
    return SC.score_one({"url": url}, policy, NullCache(), field, False, {})


def url_with(host, frag):
    """A URL on `host` whose path carries `frag` and nothing else that a
    version/non-content read could pick up."""
    path = frag if frag.startswith("/") else "/post" + frag
    return "https://%s%sx/" % (host, path)


def cli_rows(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = CLI.main(list(args) + ["--no-net", "--format", "json"])
    if rc != 0:
        raise AssertionError("srcscore exit %d: %s" % (rc, err.getvalue()))
    return {r["url"]: r for r in json.loads(out.getvalue())}


class OfficialDocsHasNoSeoRead(unittest.TestCase):
    def setUp(self):
        self.od = merged(OD)
        self.t1 = P.tier_base(self.od, "1")

    def test_seo_path_patterns_is_an_empty_list(self):
        self.assertIsInstance(self.od["seo_path_patterns"], list)
        self.assertEqual(self.od["seo_path_patterns"], [])

    def test_merged_policy_validates(self):
        P.validate_policy(self.od)

    def test_off_reference_path_is_not_a_configured_flag_in_any_mode(self):
        for mode in [OD] + OTHER_MODES:
            pens = merged(mode)["penalties"]
            with self.subTest(mode=mode):
                self.assertNotIn("off-reference-path",
                                 [c.get("flag") for c in pens.values()
                                  if isinstance(c, dict)])

    def test_named_vendor_blogs_score_the_tier_one_base(self):
        for url in ("https://cloud.google.com/blog/x",
                    "https://supabase.com/customers/x",
                    "https://react.dev/blog/x",
                    "https://claude.com/blog/x"):
            with self.subTest(url=url):
                r = score(self.od, url)
                self.assertEqual(r["tier"], "1")
                self.assertEqual(r["score"], self.t1)
                self.assertEqual(r["score"], 88.0)
                self.assertEqual(r["verdict"], "PRIMARY")
                for f in PATH_READ_FLAGS:
                    self.assertNotIn(f, r["flags"])

    def test_no_former_commentary_segment_costs_anything(self):
        for host in ("react.dev", "cloud.google.com", "kubernetes.io"):
            for frag in FORMER_OD_PATTERNS:
                url = url_with(host, frag)
                with self.subTest(url=url):
                    r = score(self.od, url)
                    self.assertEqual(r["tier"], "1")
                    self.assertEqual(r["score"], self.t1)
                    for f in PATH_READ_FLAGS:
                        self.assertNotIn(f, r["flags"])

    def test_no_base_listicle_slug_costs_anything(self):
        """The base listicle read (-6) does not leak into this mode either."""
        for frag in P.load_policy()["seo_path_patterns"]:
            url = url_with("react.dev", frag)
            with self.subTest(url=url):
                r = score(self.od, url)
                self.assertEqual(r["score"], self.t1)
                self.assertNotIn("seo-path", r["flags"])

    def test_path_penalty_helper_finds_nothing_with_this_modes_patterns(self):
        cfg = self.od["penalties"].get("seo_path")
        for frag in FORMER_OD_PATTERNS:
            with self.subTest(frag=frag):
                self.assertEqual(
                    SC.path_penalty(url_with("react.dev", frag),
                                    self.od["seo_path_patterns"], cfg),
                    (0.0, None))

    def test_docs_prefix_host_blog_scores_its_host_tier_base(self):
        """Hosts filed at 3 with a tier-1 /docs prefix: the blog gets the
        tier-3 base (60 SKIM), the docs stay tier 1 PRIMARY."""
        for off, ref in (("https://www.mongodb.com/blog/post/some-announcement",
                          "https://www.mongodb.com/docs/manual/introduction/"),
                         ("https://vercel.com/blog/some-post",
                          "https://vercel.com/docs/functions")):
            with self.subTest(url=off):
                hit, clean = score(self.od, off), score(self.od, ref)
                self.assertEqual(SC.match_tier(ref, self.od)[0], "1")
                self.assertEqual(clean["verdict"], "PRIMARY")
                self.assertEqual(hit["tier"], "3")
                self.assertEqual(hit["score"], P.tier_base(self.od, "3"))
                self.assertEqual(hit["score"], 60.0)
                self.assertEqual(hit["verdict"], "SKIM")
                for f in PATH_READ_FLAGS:
                    self.assertNotIn(f, hit["flags"])

    def test_cli_end_to_end(self):
        urls = ["https://cloud.google.com/blog/x", "https://react.dev/blog/x",
                "https://supabase.com/customers/x", "https://claude.com/blog/x",
                "https://react.dev/blog/top-10-hooks"]
        args = ["--mode", OD]
        for u in urls:
            args += ["-u", u]
        rows = cli_rows(*args)
        for u in urls:
            with self.subTest(url=u):
                self.assertEqual(rows[u]["score"], 88.0)
                self.assertEqual(rows[u]["verdict"], "PRIMARY")
                for f in PATH_READ_FLAGS:
                    self.assertNotIn(f, rows[u]["flags"])

    def test_loading_the_mode_does_not_empty_the_base_list(self):
        base = P.load_policy()
        before = list(base["seo_path_patterns"])
        P.apply_mode(base, OD)
        self.assertEqual(base["seo_path_patterns"], before)
        self.assertTrue(before)


class OfficialDocsOtherPathReadsStillApply(unittest.TestCase):
    def setUp(self):
        self.od = merged(OD)
        self.t1 = P.tier_base(self.od, "1")

    def assert_penalised(self, r, flag, cfg_key):
        self.assertIn(flag, r["flags"])
        self.assertEqual(r["score"],
                         self.t1 + float(self.od["penalties"][cfg_key]["points"]))
        for f in PATH_READ_FLAGS:
            self.assertNotIn(f, r["flags"])

    def test_stale_version_bare_major(self):
        r = score(self.od, "https://nextjs.org/docs/13/pages/api-reference/next-config-js")
        self.assert_penalised(r, "stale-version", "version_path")

    def test_stale_version_literal_marker(self):
        r = score(self.od, "https://kubernetes.io/docs/legacy/x")
        self.assert_penalised(r, "stale-version", "version_path")

    def test_stale_version_still_fires_on_a_blog_path(self):
        """Removing the commentary read must not take the stale read with it
        when both shapes sit in one path."""
        r = score(self.od, "https://react.dev/blog/archive/x")
        self.assert_penalised(r, "stale-version", "version_path")

    def test_non_content(self):
        r = score(self.od, "https://cloud.google.com/search?q=x")
        self.assert_penalised(r, "non-content", "non_content_path")

    def test_wrong_variant(self):
        pages = "https://nextjs.org/docs/pages/building-your-application/routing"
        app = "https://nextjs.org/docs/app/building-your-application/routing"
        rows = cli_rows("--mode", OD, "--doc-variant", "nextjs.org=app",
                        "-u", pages, "-u", app)
        self.assertIn("wrong-variant", rows[pages]["flags"])
        self.assertEqual(rows[pages]["score"],
                         self.t1 + float(self.od["penalties"]["wrong_variant"]["points"]))
        self.assertNotIn("wrong-variant", rows[app]["flags"])
        self.assertEqual(rows[app]["score"], self.t1)

    def test_these_penalties_are_one_band_out_of_citable(self):
        for key in ("version_path", "non_content_path", "wrong_variant"):
            with self.subTest(key=key):
                self.assertEqual(float(self.od["penalties"][key]["points"]), -28.0)


class OtherModesKeepTheBaseSeoRead(unittest.TestCase):
    HOST = "unregistered-tech-site.example"

    def test_config_is_the_base_read(self):
        base = P.load_policy()
        for mode in OTHER_MODES:
            m = merged(mode)
            with self.subTest(mode=mode):
                self.assertEqual(m["penalties"]["seo_path"]["points"], -6.0)
                self.assertEqual(m["penalties"]["seo_path"]["flag"], "seo-path")
                self.assertTrue(m["seo_path_patterns"])
                self.assertEqual(m["seo_path_patterns"], base["seo_path_patterns"])

    def test_listicle_slug_costs_six_and_is_flagged(self):
        clean = "https://%s/laptops-reviewed" % self.HOST
        for mode in OTHER_MODES:
            m = merged(mode)
            for slug in ("/best-laptops", "/top-10-laptops", "/what-is-a-laptop"):
                url = "https://%s%s" % (self.HOST, slug)
                with self.subTest(mode=mode, url=url):
                    hit, ok = score(m, url), score(m, clean)
                    self.assertIn("seo-path", hit["flags"])
                    self.assertNotIn("seo-path", ok["flags"])
                    self.assertAlmostEqual(hit["score"] - ok["score"], -6.0, places=6)
                    self.assertNotIn("off-reference-path", hit["flags"])

    def test_blog_path_is_not_seo_in_other_modes(self):
        for mode in OTHER_MODES:
            r = score(merged(mode), "https://%s/blog/some-post" % self.HOST)
            with self.subTest(mode=mode):
                for f in PATH_READ_FLAGS:
                    self.assertNotIn(f, r["flags"])


if __name__ == "__main__":
    unittest.main()
