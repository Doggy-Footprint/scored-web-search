"""Independent tests for GITHUB_TOKEN authentication in srcscore_core.fetchers, written
from the spec: github_repo sends `Authorization: Bearer <token>` (token stripped, read at
call time) only to api.github.com; every other lookup stays unauthenticated; http_json
merges extra headers onto its User-Agent/Accept defaults with unchanged error semantics.

The network is stubbed at `urllib.request.urlopen`, so http_json builds the real Request
and the header merge is exercised. urllib capitalises header names (`User-agent`)."""

import json
import os
import unittest
import urllib.error
from unittest import mock

import _pathsetup  # noqa: F401
from srcscore_core import fetchers


class _Resp:
    def __init__(self, payload, status=200):
        self.status = status
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Recorder:
    """urlopen stand-in: records each Request and answers from `responder(url)`."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []

    def __call__(self, req, timeout=None, **kw):
        self.requests.append(req)
        out = self.responder(req.full_url)
        if isinstance(out, BaseException):
            raise out
        return out


class _DictCache:
    def __init__(self):
        self.data = {}
        self.gets = []

    def get(self, key):
        self.gets.append(key)
        return self.data.get(key)

    def put(self, key, value):
        self.data[key] = value

    def flush(self):
        pass


GH_PAYLOAD = {"stargazers_count": 1234, "forks_count": 56, "archived": True,
              "pushed_at": "2026-10-01T00:00:00Z", "full_name": "Owner/Repo"}
GH_EXPECTED = {"stars": 1234, "forks": 56, "archived": True, "pushed_at": "2026-10-01T00:00:00Z"}


def _gh_ok(url):
    return _Resp(GH_PAYLOAD)


class _EnvMixin:
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop("GITHUB_TOKEN", None)
        self.addCleanup(self._env.stop)

    def run_gh(self, owner="Owner", repo="Repo", responder=_gh_ok, cache=None):
        rec = _Recorder(responder)
        cache = cache if cache is not None else fetchers.NullCache()
        with mock.patch("urllib.request.urlopen", rec):
            out = fetchers.github_repo(owner, repo, cache, 5.0)
        return out, rec


class GithubRepoTokenTest(_EnvMixin, unittest.TestCase):
    def test_token_sent_as_bearer(self):
        os.environ["GITHUB_TOKEN"] = "ghp_abc123"
        out, rec = self.run_gh()
        self.assertEqual(len(rec.requests), 1)
        req = rec.requests[0]
        self.assertEqual(req.full_url, "https://api.github.com/repos/Owner/Repo")
        self.assertEqual(req.get_header("Authorization"), "Bearer ghp_abc123")
        self.assertEqual(out, GH_EXPECTED)

    def test_token_whitespace_stripped(self):
        os.environ["GITHUB_TOKEN"] = "  \tghp_xyz \n"
        _, rec = self.run_gh()
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer ghp_xyz")

    def test_defaults_still_present_with_token(self):
        os.environ["GITHUB_TOKEN"] = "tok"
        _, rec = self.run_gh()
        req = rec.requests[0]
        self.assertEqual(req.get_header("User-agent"), fetchers.UA)
        self.assertEqual(req.get_header("Accept"), "application/json")

    def test_token_read_at_call_time(self):
        # Module already imported with no token; set, change and clear between calls.
        _, rec = self.run_gh()
        self.assertFalse(rec.requests[0].has_header("Authorization"))
        os.environ["GITHUB_TOKEN"] = "first"
        _, rec = self.run_gh()
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer first")
        os.environ["GITHUB_TOKEN"] = "second"
        _, rec = self.run_gh()
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer second")
        del os.environ["GITHUB_TOKEN"]
        _, rec = self.run_gh()
        self.assertFalse(rec.requests[0].has_header("Authorization"))

    def test_no_auth_when_unset_empty_or_blank(self):
        for value in (None, "", "   ", "\t\n "):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop("GITHUB_TOKEN", None)
                else:
                    os.environ["GITHUB_TOKEN"] = value
                out, rec = self.run_gh()
                req = rec.requests[0]
                self.assertFalse(req.has_header("Authorization"))
                self.assertIsNone(req.get_header("Authorization"))
                self.assertEqual(req.get_header("User-agent"), fetchers.UA)
                self.assertEqual(req.get_header("Accept"), "application/json")
                self.assertEqual(out, GH_EXPECTED)

    def test_parsing_and_cache_unchanged_with_token(self):
        os.environ["GITHUB_TOKEN"] = "tok"
        cache = _DictCache()
        out, rec = self.run_gh("MyOrg", "MyRepo", cache=cache)
        self.assertEqual(out, GH_EXPECTED)
        self.assertEqual(cache.data, {"gh:v2:myorg/myrepo": GH_EXPECTED})
        # Second call is a cache hit: no request at all.
        out2, rec2 = self.run_gh("MyOrg", "MyRepo", cache=cache)
        self.assertEqual(out2, GH_EXPECTED)
        self.assertEqual(rec2.requests, [])

    def test_missing_stars_caches_empty_and_returns_none(self):
        os.environ["GITHUB_TOKEN"] = "tok"
        cache = _DictCache()
        out, _ = self.run_gh(responder=lambda u: _Resp({"message": "odd"}), cache=cache)
        self.assertIsNone(out)
        self.assertEqual(cache.data, {"gh:v2:owner/repo": {}})

    def test_403_with_token_is_fetch_failed(self):
        os.environ["GITHUB_TOKEN"] = "bad"
        url = "https://api.github.com/repos/Owner/Repo"
        before = fetchers.FAILURES[("api.github.com", "http-403")]
        cache = _DictCache()
        out, rec = self.run_gh(
            responder=lambda u: urllib.error.HTTPError(u, 403, "Forbidden", {}, None), cache=cache)
        self.assertIs(out, fetchers.FETCH_FAILED)
        self.assertEqual(rec.requests[0].full_url, url)
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer bad")
        self.assertEqual(fetchers.FAILURES[("api.github.com", "http-403")], before + 1)
        self.assertEqual(cache.data, {})  # a failure is not cached


class HttpJsonHeadersTest(_EnvMixin, unittest.TestCase):
    URL = "https://api.example.test/thing"

    def call(self, responder, **kw):
        rec = _Recorder(responder)
        with mock.patch("urllib.request.urlopen", rec):
            out = fetchers.http_json(self.URL, **kw)
        return out, rec

    def test_default_timeout_and_no_extra_headers(self):
        seen = {}

        def fake(req, timeout=None, **kw):
            seen["req"], seen["timeout"] = req, timeout
            return _Resp({"ok": 1})

        with mock.patch("urllib.request.urlopen", fake):
            out = fetchers.http_json(self.URL)
        self.assertEqual(out, {"ok": 1})
        self.assertEqual(seen["timeout"], 12.0)
        req = seen["req"]
        self.assertEqual(req.get_header("User-agent"), fetchers.UA)
        self.assertEqual(req.get_header("Accept"), "application/json")
        self.assertFalse(req.has_header("Authorization"))

    def test_headers_none_explicit(self):
        out, rec = self.call(lambda u: _Resp([1, 2]), headers=None)
        self.assertEqual(out, [1, 2])
        self.assertEqual(set(h for h, _ in rec.requests[0].header_items()),
                         {"User-agent", "Accept"})

    def test_extra_headers_merged_onto_defaults(self):
        out, rec = self.call(lambda u: _Resp({"a": 1}), timeout=3.0,
                             headers={"Authorization": "Bearer t", "X-Extra": "yes"})
        self.assertEqual(out, {"a": 1})
        req = rec.requests[0]
        self.assertEqual(req.get_header("Authorization"), "Bearer t")
        self.assertEqual(req.get_header("X-extra"), "yes")
        self.assertEqual(req.get_header("User-agent"), fetchers.UA)
        self.assertEqual(req.get_header("Accept"), "application/json")

    def test_positional_headers_argument(self):
        rec = _Recorder(lambda u: _Resp({}))
        with mock.patch("urllib.request.urlopen", rec):
            fetchers.http_json(self.URL, 4.0, {"Authorization": "Bearer p"})
        self.assertEqual(rec.requests[0].get_header("Authorization"), "Bearer p")

    def test_error_semantics_with_headers(self):
        host = "api.example.test"
        cases = [(403, fetchers.FETCH_FAILED, "http-403"),
                 (401, fetchers.FETCH_FAILED, "http-401"),
                 (429, fetchers.FETCH_FAILED, "http-429"),
                 (503, fetchers.FETCH_FAILED, "http-503"),
                 (404, None, None)]
        for code, expected, reason in cases:
            with self.subTest(code=code):
                before = dict(fetchers.FAILURES)
                out, _ = self.call(
                    lambda u, c=code: urllib.error.HTTPError(u, c, "x", {}, None),
                    headers={"Authorization": "Bearer t"})
                self.assertIs(out, expected)
                if reason:
                    self.assertEqual(fetchers.FAILURES[(host, reason)],
                                     before.get((host, reason), 0) + 1)
                else:
                    self.assertEqual(dict(fetchers.FAILURES), before)


class OtherLookupsNeverAuthTest(_EnvMixin, unittest.TestCase):
    """With GITHUB_TOKEN set, non-GitHub lookups must not carry Authorization."""

    def setUp(self):
        super().setUp()
        os.environ["GITHUB_TOKEN"] = "ghp_secret_should_not_leak"

    def run_lookup(self, fn, *args, responder):
        rec = _Recorder(responder)
        with mock.patch("urllib.request.urlopen", rec):
            out = fn(*args, fetchers.NullCache(), 5.0)
        self.assertTrue(rec.requests, "expected at least one request")
        for req in rec.requests:
            self.assertNotIn("api.github.com", req.full_url)
            self.assertFalse(req.has_header("Authorization"), req.full_url)
            self.assertNotIn("ghp_secret_should_not_leak", json.dumps(req.header_items()))
            self.assertEqual(req.get_header("User-agent"), fetchers.UA)
            self.assertEqual(req.get_header("Accept"), "application/json")
        return out, rec

    def test_openalex_by_doi(self):
        _, rec = self.run_lookup(fetchers.openalex_by_doi, "10.1000/xyz",
                                 responder=lambda u: _Resp({"id": "W1", "display_name": "T"}))
        self.assertIn("api.openalex.org", rec.requests[0].full_url)

    def test_openalex_by_pmid(self):
        _, rec = self.run_lookup(fetchers.openalex_by_pmid, "123456",
                                 responder=lambda u: _Resp({"id": "W1", "display_name": "T"}))
        self.assertIn("api.openalex.org", rec.requests[0].full_url)

    def test_s2_by_arxiv(self):
        _, rec = self.run_lookup(fetchers.s2_by_arxiv, "2101.00001",
                                 responder=lambda u: _Resp({"paperId": "p", "title": "T"}))
        self.assertIn("api.semanticscholar.org", rec.requests[0].full_url)

    def test_arxiv_lookup_both_hosts(self):
        def responder(url):
            if "openalex" in url:
                return urllib.error.HTTPError(url, 404, "nf", {}, None)
            return _Resp({"paperId": "p", "title": "T", "year": 2021})

        _, rec = self.run_lookup(fetchers.arxiv_lookup, "2101.00001", responder=responder)
        hosts = [r.host for r in rec.requests]
        self.assertIn("api.openalex.org", hosts)
        self.assertIn("api.semanticscholar.org", hosts)

    def test_hn_item(self):
        _, rec = self.run_lookup(fetchers.hn_item, "42",
                                 responder=lambda u: _Resp({"points": 5, "children": []}))
        self.assertIn("hn.algolia.com", rec.requests[0].full_url)

    def test_hn_points(self):
        _, rec = self.run_lookup(fetchers.hn_points, "https://example.com/a",
                                 responder=lambda u: _Resp({"hits": [{"points": 3}]}))
        self.assertIn("hn.algolia.com", rec.requests[0].full_url)

    def test_doi_target(self):
        payload = {"values": [{"type": "URL", "data": {"value": "https://pub.example/x"}}]}
        out, rec = self.run_lookup(fetchers.doi_target, "10.1000/xyz",
                                   responder=lambda u: _Resp(payload))
        self.assertEqual(out, "https://pub.example/x")
        self.assertIn("doi.org", rec.requests[0].full_url)


if __name__ == "__main__":
    unittest.main()
