"""Independent tests for `*` wildcard domain patterns, wildcard precedence,
wildcard validation, and the claude.com policy-data change. Written from the
spec, treating the scorer as a black box."""

import copy
import json
import os
import subprocess
import sys
import unittest

import _pathsetup  # noqa: F401
import srcscore as S

UNREG = "U"


def pol(**tiers):
    """Synthetic policy: tier name -> list of patterns."""
    return {"domains": {k: list(v) for k, v in tiers.items()},
            "defaults": {"unregistered_tier": UNREG}}


def tier_of(url, policy):
    return S.match_tier(url, policy)


class Base(unittest.TestCase):
    def assertMatch(self, url, policy, tier, pattern):
        self.assertEqual(tier_of(url, policy), (tier, pattern), url)

    def assertNoMatch(self, url, policy):
        self.assertEqual(tier_of(url, policy), (UNREG, None), url)


class LiteralBehaviourUnchangedTests(Base):
    def setUp(self):
        self.p = pol(A=["x.com"])

    def test_host_only_matches_itself_and_subdomains(self):
        for u in ("https://x.com/", "https://a.x.com/p", "https://a.b.x.com"):
            self.assertMatch(u, self.p, "A", "x.com")

    def test_host_only_rejects_lookalikes(self):
        self.assertNoMatch("https://notx.com/", self.p)
        self.assertNoMatch("https://x.com.evil.com/", self.p)

    def test_www_stripped(self):
        self.assertMatch("https://www.x.com/page", self.p, "A", "x.com")
        p = pol(A=["y.org/docs"])
        self.assertMatch("https://www.y.org/docs/z", p, "A", "y.org/docs")

    def test_path_pattern_is_prefix_without_subdomain_inheritance(self):
        p = pol(A=["y.org/docs"])
        self.assertMatch("https://y.org/docs", p, "A", "y.org/docs")
        self.assertMatch("https://y.org/docs/a/b", p, "A", "y.org/docs")
        self.assertNoMatch("https://y.org/blog", p)
        self.assertNoMatch("https://sub.y.org/docs/a", p)

    def test_longest_pattern_wins(self):
        p = pol(A=["x.com"], B=["a.x.com"])
        self.assertMatch("https://a.x.com/", p, "B", "a.x.com")
        self.assertMatch("https://b.x.com/", p, "A", "x.com")
        p = pol(A=["y.org/docs"], B=["y.org/docs/v2"])
        self.assertMatch("https://y.org/docs/v2/x", p, "B", "y.org/docs/v2")
        self.assertMatch("https://y.org/docs/v1/x", p, "A", "y.org/docs")

    def test_any_path_pattern_beats_any_host_pattern(self):
        p = pol(A=["very.long.subdomain.x.com"], B=["x.com/a"])
        self.assertMatch("https://very.long.subdomain.x.com/zz", p, "A",
                         "very.long.subdomain.x.com")
        p = pol(A=["very.long.subdomain.x.com"], B=["very.long.subdomain.x.com/a"])
        self.assertMatch("https://very.long.subdomain.x.com/a/b", p, "B",
                         "very.long.subdomain.x.com/a")
        p = pol(A=["aaaaaaaaaaaaaaaaaaaaaaaaaaaa.x.com"], B=["aaaaaaaaaaaaaaaaaaaaaaaaaaaa.x.com/p"])
        self.assertMatch("https://aaaaaaaaaaaaaaaaaaaaaaaaaaaa.x.com/p", p, "B",
                         "aaaaaaaaaaaaaaaaaaaaaaaaaaaa.x.com/p")

    def test_path_pattern_beats_longer_host_pattern(self):
        # Only possible with a wildcard: host-only pattern is more specific
        # than the path pattern, yet the path pattern must still win.
        p = pol(A=["a.b.c.d.x.com"], B=["*.x.com/p"])
        self.assertMatch("https://a.b.c.d.x.com/p/q", p, "B", "*.x.com/p")
        self.assertMatch("https://a.b.c.d.x.com/other", p, "A", "a.b.c.d.x.com")


class HostWildcardTests(Base):
    def test_leading_wildcard(self):
        p = pol(A=["*.claude.com"])
        self.assertMatch("https://code.claude.com/x", p, "A", "*.claude.com")
        self.assertMatch("https://a.b.claude.com/", p, "A", "*.claude.com")
        self.assertMatch("https://www.code.claude.com/", p, "A", "*.claude.com")

    def test_leading_wildcard_needs_a_label(self):
        p = pol(A=["*.claude.com"])
        self.assertNoMatch("https://claude.com/", p)
        self.assertNoMatch("https://www.claude.com/", p)  # www stripped -> claude.com
        self.assertNoMatch("https://notclaude.com/", p)
        self.assertNoMatch("https://claude.com.evil.com/", p)

    def test_middle_wildcard(self):
        p = pol(A=["docs.*.com"])
        for u in ("https://docs.foo.com/", "https://docs.foo.bar.com/x",
                  "https://x.docs.foo.com/"):
            self.assertMatch(u, p, "A", "docs.*.com")

    def test_middle_wildcard_negatives(self):
        p = pol(A=["docs.*.com"])
        self.assertNoMatch("https://xdocs.foo.com/", p)
        self.assertNoMatch("https://docs.com/", p)
        self.assertNoMatch("https://docs.foo.org/", p)
        self.assertNoMatch("https://docs.foo.com.evil.net/", p)

    def test_wildcard_host_only_inherits_subdomains(self):
        p = pol(A=["*.claude.com"])
        self.assertMatch("https://deep.er.code.claude.com/", p, "A", "*.claude.com")


class PathWildcardTests(Base):
    def test_path_wildcard_one_or_more_segments(self):
        p = pol(A=["claude.com/*/docs/"])
        self.assertMatch("https://claude.com/en/docs/x", p, "A", "claude.com/*/docs/")
        self.assertMatch("https://claude.com/a/b/docs/x", p, "A", "claude.com/*/docs/")

    def test_path_wildcard_never_empty(self):
        p = pol(A=["claude.com/*/docs/"])
        self.assertNoMatch("https://claude.com/docs/x", p)

    def test_path_wildcard_whole_segment_only(self):
        p = pol(A=["claude.com/*/docs/"])
        self.assertNoMatch("https://claude.com/en/xdocs/x", p)

    def test_trailing_path_wildcard(self):
        p = pol(A=["example.org/a/*"])
        self.assertMatch("https://example.org/a/b", p, "A", "example.org/a/*")
        self.assertMatch("https://example.org/a/b/c", p, "A", "example.org/a/*")
        self.assertNoMatch("https://example.org/a/", p)
        self.assertNoMatch("https://example.org/a", p)

    def test_path_wildcard_no_subdomain_inheritance(self):
        p = pol(A=["claude.com/*/docs/"])
        self.assertNoMatch("https://sub.claude.com/en/docs/x", p)

    def test_wildcard_in_host_and_path(self):
        p = pol(A=["*.claude.com/*/docs/"])
        self.assertMatch("https://code.claude.com/en/docs/x", p, "A",
                         "*.claude.com/*/docs/")
        self.assertNoMatch("https://claude.com/en/docs/x", p)
        self.assertNoMatch("https://code.claude.com/docs/x", p)


class PrecedenceTests(Base):
    def setUp(self):
        self.p = pol(T1=["claude.com"], T2=["*.claude.com"], T3=["docs.claude.com"])

    def test_spec_example(self):
        self.assertMatch("https://claude.com/x", self.p, "T1", "claude.com")
        self.assertMatch("https://code.claude.com/x", self.p, "T2", "*.claude.com")
        self.assertMatch("https://docs.claude.com/x", self.p, "T3", "docs.claude.com")

    def test_order_independent(self):
        p = pol(T3=["docs.claude.com"], T2=["*.claude.com"], T1=["claude.com"])
        self.assertMatch("https://claude.com/x", p, "T1", "claude.com")
        self.assertMatch("https://code.claude.com/x", p, "T2", "*.claude.com")
        self.assertMatch("https://docs.claude.com/x", p, "T3", "docs.claude.com")

    def test_literal_wins_tie_with_wildcard(self):
        # host s.xy.com: "s.*.com" minus '*' is "s..com" (6) == "xy.com" (6)
        p = pol(W=["s.*.com"], L=["xy.com"])
        self.assertMatch("https://s.xy.com/", p, "L", "xy.com")
        p = pol(L=["xy.com"], W=["s.*.com"])
        self.assertMatch("https://s.xy.com/", p, "L", "xy.com")

    def test_wildcard_more_specific_beats_shorter_literal(self):
        # "s.*.com" minus '*' is 6; literal "y.com" is 5 -> wildcard wins
        p = pol(L=["y.com"], W=["s.*.com"])
        self.assertMatch("https://s.xy.com/", p, "W", "s.*.com")

    def test_literal_longer_beats_wildcard(self):
        p = pol(W=["*.x.com"], L=["deep.a.x.com"])
        self.assertMatch("https://deep.a.x.com/", p, "L", "deep.a.x.com")
        self.assertMatch("https://other.x.com/", p, "W", "*.x.com")

    def test_path_wildcard_beats_longer_host_literal(self):
        p = pol(H=["very.long.host.name.claude.com", "claude.com"], P=["claude.com/*/d"])
        self.assertMatch("https://claude.com/en/d/x", p, "P", "claude.com/*/d")

    def test_path_literal_ties_path_wildcard(self):
        # "x.com/a/*" -> "x.com/a/" (8) vs literal "x.com/a/" (8): literal wins
        p = pol(W=["x.com/a/*"], L=["x.com/a/"])
        self.assertMatch("https://x.com/a/b", p, "L", "x.com/a/")
        p = pol(L=["x.com/a/"], W=["x.com/a/*"])
        self.assertMatch("https://x.com/a/b", p, "L", "x.com/a/")

    def test_longer_path_wildcard_beats_shorter_path_literal(self):
        p = pol(L=["x.com/a"], W=["x.com/*/b/c"])
        self.assertMatch("https://x.com/a/b/c/d", p, "W", "x.com/*/b/c")


def load_raw_policy():
    with open(S.POLICY_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.base = load_raw_policy()
        S.validate_policy(copy.deepcopy(self.base), "base")  # sanity

    def with_pattern(self, pat):
        p = copy.deepcopy(self.base)
        p["domains"]["3"].append(pat)
        return p

    def test_partial_label_wildcards_rejected(self):
        for pat in ("docs-*.x.com", "*docs.x.com", "docs*.x.com", "x.*com",
                    "a.b*c.com"):
            with self.subTest(pat=pat):
                with self.assertRaises(S.PolicyError):
                    S.validate_policy(self.with_pattern(pat), "t")

    def test_partial_segment_wildcards_rejected(self):
        for pat in ("x.com/v*/", "x.com/*v/y", "x.com/a/b*", "x.com/a-*-b/"):
            with self.subTest(pat=pat):
                with self.assertRaises(S.PolicyError):
                    S.validate_policy(self.with_pattern(pat), "t")

    def test_whole_label_and_segment_wildcards_accepted(self):
        for pat in ("*.wildtest-x.com", "docs.*.wildtest-y.com",
                    "wildtest-z.com/*/y", "wildtest-w.org/a/*",
                    "*.wildtest-v.com/*/docs/"):
            with self.subTest(pat=pat):
                S.validate_policy(self.with_pattern(pat), "t")


class RealPolicyClaudeTests(unittest.TestCase):
    SUBS = ("code.claude.com", "support.claude.com", "platform.claude.com",
            "docs.claude.com")

    def test_base_policy_claude_is_tier3(self):
        p = S.load_policy()
        self.assertEqual(S.match_tier("https://claude.com/x", p)[0], "3")
        for h in self.SUBS:
            with self.subTest(host=h):
                self.assertEqual(S.match_tier("https://%s/x" % h, p)[0], "3")

    def test_official_docs_claude_is_tier1(self):
        p = S.apply_mode(S.load_policy(), "official-docs")
        self.assertEqual(S.match_tier("https://claude.com/x", p)[0], "1")
        for h in self.SUBS:
            with self.subTest(host=h):
                self.assertEqual(S.match_tier("https://%s/docs/en/x" % h, p)[0], "1")

    def _all_strings(self, obj):
        if isinstance(obj, str):
            yield obj
        elif isinstance(obj, dict):
            for k, v in obj.items():
                yield k
                yield from self._all_strings(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from self._all_strings(v)

    def test_docs_claude_com_not_listed(self):
        mode_path = os.path.join(os.path.dirname(S.POLICY_PATH), "modes",
                                 "official_docs.json")
        for path in (S.POLICY_PATH, mode_path):
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            with self.subTest(path=os.path.basename(path)):
                self.assertNotIn("docs.claude.com", set(self._all_strings(data)))

    def test_check_policy_script_exits_zero(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        r = subprocess.run([sys.executable, os.path.join(root, "scripts", "check_policy.py")],
                           cwd=root, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
