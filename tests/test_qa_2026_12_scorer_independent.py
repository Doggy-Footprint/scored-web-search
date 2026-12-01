"""Independent tests for the qa-2026-12 scorer fix spec (items S1, B1-B11), written from the
spec alone, without the implementation diff.

No real network: CLI runs either pass --no-net, or go through a small driver that replaces
`urllib.request.urlopen` and `time.sleep` before importing the scorer and then calls
`srcscore_core.cli.main` (several times when a test needs one process). Every CLI run gets its
own temporary SRCSCORE_CACHE directory unless a test shares one on purpose."""

import contextlib
import email.message
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from unittest import mock

import _pathsetup  # noqa: F401
from srcscore_core import fetchers, identifiers, util

SCRIPTS = _pathsetup.SCRIPTS
SRCSCORE = os.path.join(SCRIPTS, "srcscore.py")

YEAR_S = 365.25 * 86400


# --------------------------------------------------------------------------- helpers

def _env(cache_dir):
    env = dict(os.environ, SRCSCORE_CACHE=cache_dir)
    env.pop("GITHUB_TOKEN", None)
    return env


def run_cli(args, stdin=None, cache_dir=None):
    """Real CLI subprocess. Only for --no-net runs (or runs that fail before any lookup)."""
    with tempfile.TemporaryDirectory() as tmp:
        p = subprocess.run([sys.executable, SRCSCORE] + list(args), input=stdin or "",
                           capture_output=True, text=True, timeout=60,
                           env=_env(cache_dir or tmp))
    return p.returncode, p.stdout, p.stderr


def rows_of(stdout):
    return json.loads(stdout)


DRIVER = r'''
import contextlib, email.message, io, json, sys, threading, time, traceback
import urllib.error, urllib.request

spec = json.load(open(sys.argv[1], encoding="utf-8"))
sys.path.insert(0, spec["scripts"])
lock = threading.Lock()
calls, sleeps, counters = [], [], {}


class Resp:
    def __init__(self, payload):
        self.status = self.code = 200
        self._b = json.dumps(payload).encode("utf-8")
        self.headers = email.message.Message()

    def read(self, *a):
        return self._b

    def getcode(self):
        return 200

    def __enter__(self):
        return self

    def __exit__(self, *e):
        return False


def behave(url):
    with lock:
        calls.append(url)
        for i, (sub, seq) in enumerate(spec["routes"]):
            if sub in url:
                n = counters.get(i, 0)
                counters[i] = n + 1
                return seq[min(n, len(seq) - 1)]
        return spec["default"]


def fake_urlopen(req, *a, **kw):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    b = behave(url)
    if "json" in b:
        return Resp(b["json"])
    if "code" in b:
        h = email.message.Message()
        if b.get("retry_after") is not None:
            h["Retry-After"] = str(b["retry_after"])
        raise urllib.error.HTTPError(url, b["code"], "status %d" % b["code"], h, io.BytesIO(b""))
    raise urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))


def fake_sleep(s):
    with lock:
        sleeps.append(s)


urllib.request.urlopen = fake_urlopen
time.sleep = fake_sleep
from srcscore_core.cli import main

runs = []
for r in spec["runs"]:
    out, err = io.StringIO(), io.StringIO()
    sys.stdin = io.StringIO(r.get("stdin", ""))
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = main(r["argv"])
        except SystemExit as e:
            rc = e.code
        except Exception:
            rc = "exception"
            err.write(traceback.format_exc())
    runs.append({"rc": rc, "stdout": out.getvalue(), "stderr": err.getvalue()})
with open(spec["out"], "w", encoding="utf-8") as f:
    json.dump({"runs": runs, "calls": calls, "sleeps": sleeps}, f)
'''


def drive(runs, routes=(), default=None, cache_dir=None):
    """Run `main(argv)` for each run in one fresh process with a stubbed network.

    routes: [(url substring, [behaviour, ...])]; the n-th call matching a route gets the n-th
    behaviour (the last one repeats). A behaviour is {"json": payload} (HTTP 200),
    {"code": N, "retry_after": S} (HTTPError) or {"error": "unreachable"} (URLError).
    Unmatched URLs get `default` (404). Returns {"runs": [...], "calls": [...], "sleeps": [...]}.
    """
    with tempfile.TemporaryDirectory() as tmp:
        spec = {"scripts": SCRIPTS, "routes": [[s, list(seq)] for s, seq in routes],
                "default": default or {"code": 404}, "runs": runs,
                "out": os.path.join(tmp, "out.json")}
        spec_path = os.path.join(tmp, "spec.json")
        drv = os.path.join(tmp, "driver.py")
        with open(spec_path, "w", encoding="utf-8") as f:
            json.dump(spec, f)
        with open(drv, "w", encoding="utf-8") as f:
            f.write(DRIVER)
        p = subprocess.run([sys.executable, drv, spec_path], capture_output=True, text=True,
                           timeout=120, env=_env(cache_dir or os.path.join(tmp, "cache")))
        if p.returncode != 0 or not os.path.exists(spec["out"]):
            raise AssertionError("driver crashed:\n%s\n%s" % (p.stdout, p.stderr))
        with open(spec["out"], encoding="utf-8") as f:
            res = json.load(f)
    for r in res["runs"]:
        if r["rc"] == "exception":
            raise AssertionError("main() raised:\n" + r["stderr"])
    return res


def oa_record(cites=50, year=2020, date="2020-01-01"):
    return {"id": "https://openalex.org/W1", "display_name": "A paper", "cited_by_count": cites,
            "publication_year": year, "publication_date": date, "is_retracted": False,
            "primary_location": {"source": {"display_name": "J", "type": "journal"}},
            "locations": [{"source": {"display_name": "J", "type": "journal"}}]}


def doi_url(tag):
    """A publisher page whose only identifier is DOI 10.1000/<tag> (no doi.org handle lookup)."""
    return "https://journals.example.org/doi/10.1000/" + tag


def academic(*urls, extra=()):
    argv = ["--mode", "academic", "--format", "json", "--workers", "1"] + list(extra)
    for u in urls:
        argv += ["-u", u]
    return argv


OK = {"json": oa_record()}
R429 = {"code": 429}
R503 = {"code": 503}
DOWN = {"error": "unreachable"}

RATE_LIMIT_RE = re.compile(r"rate[- ]?limit", re.I)


def http_error(code, retry_after=None):
    h = email.message.Message()
    if retry_after is not None:
        h["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError("https://api.openalex.org/works/x", code, "status %d" % code, h,
                                  io.BytesIO(b""))


# --------------------------------------------------------------------------- S1: throttling

class S1Exit4MessageTest(unittest.TestCase):
    """The exit-4 message blames rate limiting when at least half the failures are http-429."""

    def check_rate_limited(self, run, host_count_re):
        err = run["stderr"]
        self.assertEqual(run["rc"], 4, err)
        self.assertRegex(err, RATE_LIMIT_RE)
        self.assertRegex(err, re.compile(r"minute", re.I))
        self.assertRegex(err, re.compile(r"again", re.I))
        self.assertIn("srcscore: failed lookups:", err)
        self.assertRegex(err, host_count_re)
        low = err.lower()  # waiting comes first; allowing hosts is only the fallback
        self.assertTrue(low.find("allow network access") == -1 or low.find("allow network access") > low.find("minute"), err)

    def check_network_message(self, run):
        err = run["stderr"]
        self.assertEqual(run["rc"], 4, err)
        self.assertIn("Allow network access", err)
        self.assertIn("srcscore: failed lookups:", err)
        self.assertNotRegex(err, RATE_LIMIT_RE)

    def test_all_429_says_rate_limited(self):
        urls = [doi_url("qa-k%02d" % i) for i in range(1, 5)]
        res = drive([{"argv": academic(*urls)}], routes=[("api.openalex.org", [R429])])
        self.check_rate_limited(res["runs"][0], r"api\.openalex\.org http-429 x4\b")

    def test_exactly_half_429_says_rate_limited(self):
        res = drive([{"argv": academic(doi_url("qa-k01"), doi_url("qa-k02"))}],
                    routes=[("qa-k01", [R429]), ("qa-k02", [DOWN])])
        self.check_rate_limited(res["runs"][0], r"api\.openalex\.org http-429 x1\b")

    def test_arxiv_hosts_named_when_both_apis_throttle(self):
        res = drive([{"argv": academic("https://arxiv.org/abs/2401.00001",
                                       "https://arxiv.org/abs/2401.00002")}],
                    routes=[("api.openalex.org", [R429]), ("api.semanticscholar.org", [R429])])
        run = res["runs"][0]
        self.check_rate_limited(run, r"api\.openalex\.org http-429 x\d+")
        self.assertRegex(run["stderr"], r"api\.semanticscholar\.org http-429 x\d+")

    def test_minority_429_keeps_network_message(self):
        res = drive([{"argv": academic(doi_url("qa-k01"), doi_url("qa-k02"), doi_url("qa-k03"))}],
                    routes=[("qa-k01", [R429]), ("qa-k02", [DOWN]), ("qa-k03", [DOWN])])
        self.check_network_message(res["runs"][0])

    def test_all_unreachable_keeps_network_message(self):
        res = drive([{"argv": academic(doi_url("qa-k01"), doi_url("qa-k02"))}],
                    default=DOWN)
        self.check_network_message(res["runs"][0])


# --------------------------------------------------------------------------- B1: host forms

def docs_rows(args, urls):
    argv = ["--no-net", "--mode", "official-docs", "--format", "json"] + list(args)
    for u in urls:
        argv += ["-u", u]
    rc, out, err = run_cli(argv)
    return rc, (rows_of(out) if rc == 0 else None), err


def by_url(rows):
    return {r["url"]: (r["score"], r["tier"], sorted(r["flags"])) for r in rows}


class B1HostFormsTest(unittest.TestCase):
    PG = ["https://www.postgresql.org/docs/15/sql.html", "https://www.postgresql.org/docs/16/sql.html"]
    NX = ["https://nextjs.org/docs/pages/routing", "https://nextjs.org/docs/app/routing"]
    EX = ["https://exampledocs.dev/guide/start", "https://docs.exampledocs.dev/x"]

    def same_as_bare(self, flag, bare, forms, urls):
        rc, ref, err = docs_rows([flag, bare], urls)
        self.assertEqual(rc, 0, err)
        for form in forms:
            with self.subTest(form=form):
                rc, got, err = docs_rows([flag, form], urls)
                self.assertEqual(rc, 0, err)
                self.assertEqual(by_url(got), by_url(ref))

    def test_doc_version_host_forms(self):
        self.same_as_bare("--doc-version", "postgresql.org=16",
                          ["www.postgresql.org=16", "https://www.postgresql.org/=16",
                           "https://postgresql.org=16", "postgresql.org/=16"], self.PG)

    def test_doc_version_bare_reference_flags_only_other_version(self):
        rc, rows, err = docs_rows(["--doc-version", "www.postgresql.org=16"], self.PG)
        self.assertEqual(rc, 0, err)
        flags = {r["url"]: r["flags"] for r in rows}
        self.assertIn("stale-version", flags[self.PG[0]])
        self.assertNotIn("stale-version", flags[self.PG[1]])

    def test_doc_variant_host_forms(self):
        self.same_as_bare("--doc-variant", "nextjs.org=app",
                          ["www.nextjs.org=app", "https://nextjs.org/=app",
                           "https://www.nextjs.org=app"], self.NX)

    def test_official_domain_host_forms(self):
        self.same_as_bare("--official-domain", "exampledocs.dev",
                          ["https://exampledocs.dev/", "www.exampledocs.dev",
                           "exampledocs.dev/", "http://www.exampledocs.dev"], self.EX)

    def test_official_domain_scheme_form_claims_host(self):
        rc, rows, err = docs_rows(["--official-domain", "https://exampledocs.dev/"], self.EX[:1])
        self.assertEqual(rc, 0, err)
        self.assertIn("official-claimed", rows[0]["flags"])

    def test_malformed_specs_still_fail(self):
        for args, needle in ((["--doc-version", "=16"], "--doc-version"),
                             (["--doc-version", "postgresql.org"], "--doc-version"),
                             (["--doc-version", "postgresql.org="], "--doc-version"),
                             (["--doc-variant", "nextjs.org="], "--doc-variant"),
                             (["--doc-variant", "=app"], "--doc-variant"),
                             (["--official-domain", " "], "--official-domain")):
            with self.subTest(args=args):
                rc, _, err = docs_rows(args, ["https://www.postgresql.org/docs/16/sql.html"])
                self.assertEqual(rc, 2, err)
                self.assertIn(needle, err)


# --------------------------------------------------------------------------- B2: DOI tokens

class B2DoiTokenTest(unittest.TestCase):
    def doi(self, url):
        return identifiers.extract_ids(url).get("doi")

    def test_springer_pdf(self):
        self.assertEqual(self.doi("https://link.springer.com/content/pdf/10.1007/s11263-015-0816-y.pdf"),
                         "10.1007/s11263-015-0816-y")

    def test_trailing_path_tokens(self):
        for tok in ("full", "abstract", "pdf", "epdf", "html", "fulltext", "fulltext.html"):
            with self.subTest(tok=tok):
                self.assertEqual(self.doi("https://pubs.example.org/doi/10.1000/abc123/" + tok),
                                 "10.1000/abc123")

    def test_trailing_extensions(self):
        for ext in (".pdf", ".html", ".full", ".full.pdf"):
            with self.subTest(ext=ext):
                self.assertEqual(self.doi("https://pubs.example.org/content/10.1000/abc123" + ext),
                                 "10.1000/abc123")

    def test_frontiers_full_and_doi_org_share_paper_key(self):
        a = "https://www.frontiersin.org/articles/10.3389/fpsyg.2020.01234/full"
        b = "https://doi.org/10.3389/fpsyg.2020.01234"
        self.assertEqual(self.doi(a), "10.3389/fpsyg.2020.01234")
        self.assertEqual(identifiers.paper_key(a), identifiers.paper_key(b))
        self.assertIsNotNone(identifiers.paper_key(a))

    def test_frontiers_copies_merge_in_output(self):
        rc, out, err = run_cli(["--no-net", "--format", "json",
                                "-u", "https://www.frontiersin.org/articles/10.3389/fpsyg.2020.01234/full",
                                "-u", "https://doi.org/10.3389/fpsyg.2020.01234"])
        self.assertEqual(rc, 0, err)
        rows = rows_of(out)
        self.assertEqual(len(rows), 1, [r["url"] for r in rows])
        self.assertEqual(rows[0].get("merged"), 1)

    def test_inner_dots_unchanged(self):
        for url in ("https://doi.org/10.1000/xyz.2020.123",
                    "https://pubs.example.org/doi/10.1000/xyz.2020.123"):
            with self.subTest(url=url):
                self.assertEqual(self.doi(url), "10.1000/xyz.2020.123")
        self.assertEqual(identifiers.paper_key("https://doi.org/10.1000/xyz.2020.123"),
                         "doi:10.1000/xyz.2020.123")

    def test_inner_dots_kept_when_token_dropped(self):
        self.assertEqual(self.doi("https://pubs.example.org/doi/10.1000/xyz.2020.123/full"),
                         "10.1000/xyz.2020.123")
        self.assertEqual(self.doi("https://pubs.example.org/doi/10.1000/xyz.2020.123.pdf"),
                         "10.1000/xyz.2020.123")


# --------------------------------------------------------------------------- B3: cache hits

class B3CacheCountsTest(unittest.TestCase):
    def test_twenty_cached_and_one_failed_live_lookup_is_not_exit4(self):
        urls = [doi_url("qa-k%02d" % i) for i in range(1, 21)]
        with tempfile.TemporaryDirectory() as cache:
            first = drive([{"argv": academic(*urls)}], default=OK, cache_dir=cache)
            self.assertEqual(first["runs"][0]["rc"], 0, first["runs"][0]["stderr"])
            # Second process, same cache: every live request now fails.
            second = drive([{"argv": academic(*(urls + [doi_url("qa-new")]))}], default=DOWN,
                           cache_dir=cache)
        run = second["runs"][0]
        self.assertEqual(run["rc"], 0, run["stderr"])
        self.assertRegex(run["stderr"], r"\b1 of 21 external lookups")
        self.assertEqual(len(rows_of(run["stdout"])), 21)


# --------------------------------------------------------------------------- B4: bad JSON input

class B4BadJsonTest(unittest.TestCase):
    BAD = '[{"url": "https://example.com/a"},'

    def test_in_file_bad_json_exit2(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n  " + self.BAD + "\n")
            rc, out, err = run_cli(["--no-net", "--in", path])
        self.assertEqual(rc, 2, err)
        self.assertRegex(err, r"srcscore: [^\n]*bad\.json: not valid JSON: \S")

    def test_stdin_bad_object_exit2(self):
        rc, out, err = run_cli(["--no-net"], stdin=' {"results": [ "https://example.com/a" ')
        self.assertEqual(rc, 2, err)
        self.assertRegex(err, r"srcscore: [^\n]+: not valid JSON: \S")

    def test_markdown_link_lines_are_line_input(self):
        rc, out, err = run_cli(["--no-net", "--format", "urls"],
                               stdin="[Python](https://en.wikipedia.org/wiki/Python_(programming_language))\n"
                                     "[Rust](https://www.rust-lang.org/)\n")
        self.assertEqual(rc, 0, err)
        self.assertIn("https://www.rust-lang.org/", out)

    def test_plain_lines_unaffected(self):
        rc, out, err = run_cli(["--no-net", "--format", "json"],
                               stdin="https://example.com/a\nhttps://example.com/b | B\n")
        self.assertEqual(rc, 0, err)
        self.assertEqual(sorted(r["url"] for r in rows_of(out)),
                         ["https://example.com/a", "https://example.com/b"])

    def test_valid_json_still_parsed(self):
        rc, out, err = run_cli(["--no-net", "--format", "json"],
                               stdin='  [{"url": "https://example.com/a", "title": "A"}]')
        self.assertEqual(rc, 0, err)
        self.assertEqual([r["url"] for r in rows_of(out)], ["https://example.com/a"])


# --------------------------------------------------------------------------- B5: version prefix

class B5VersionPrefixTest(unittest.TestCase):
    def stale(self, pin, url):
        rc, rows, err = docs_rows(["--doc-version", pin], [url])
        self.assertEqual(rc, 0, err)
        return "stale-version" in rows[0]["flags"]

    def test_major_pin_accepts_minor_pages(self):
        for pin, url in (("elastic.co=8", "https://www.elastic.co/guide/8.11/index.html"),
                         ("nextjs.org=14", "https://nextjs.org/docs/14.2/app"),
                         ("python.org=3.12", "https://www.python.org/doc/3.12.1/x.html")):
            with self.subTest(pin=pin, url=url):
                self.assertFalse(self.stale(pin, url))

    def test_exact_version_still_accepted(self):
        self.assertFalse(self.stale("python.org=3.12", "https://www.python.org/doc/3.12/x.html"))

    def test_other_versions_still_rejected(self):
        for pin, url in (("python.org=3.12", "https://www.python.org/doc/3.11/x.html"),
                         ("python.org=3.12", "https://www.python.org/doc/3.120/x.html"),
                         ("elastic.co=8", "https://www.elastic.co/guide/7.17/index.html"),
                         ("elastic.co=8", "https://www.elastic.co/guide/80.1/index.html"),
                         ("nextjs.org=14", "https://nextjs.org/docs/15/app")):
            with self.subTest(pin=pin, url=url):
                self.assertTrue(self.stale(pin, url))


# --------------------------------------------------------------------------- B6 / B7: dates

def fixed_clock(now):
    class _Fixed(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return now.replace(tzinfo=None)
    return mock.patch.object(util, "datetime", _Fixed)


class B6TodaySomewhereTest(unittest.TestCase):
    def test_tomorrow_utc_that_is_today_in_utc14_has_age_0(self):
        with fixed_clock(datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)):
            self.assertEqual(util.date_age_years("2026-12-03"), 0)

    def test_date_ahead_of_utc14_today_rejected(self):
        # 05:00 UTC is 19:00 in UTC+14: 2026-12-03 is not yet today anywhere.
        with fixed_clock(datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc)):
            self.assertIsNone(util.date_age_years("2026-12-03"))

    def test_two_days_ahead_rejected(self):
        with fixed_clock(datetime(2026, 12, 2, 23, 59, tzinfo=timezone.utc)):
            self.assertIsNone(util.date_age_years("2026-12-04"))

    def test_today_utc_is_known_and_tiny(self):
        with fixed_clock(datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)):
            age = util.date_age_years("2026-12-02")
        self.assertIsNotNone(age)
        self.assertLess(age, 1.0 / 365.25)

    def test_real_clock_utc14_today_is_not_future(self):
        now = datetime.now(timezone.utc)
        d14 = (now + timedelta(hours=14)).date()
        age = util.date_age_years(d14.isoformat())
        self.assertIsNotNone(age)
        if d14 > now.date():
            self.assertEqual(age, 0)

    def test_real_clock_far_future_rejected(self):
        today = datetime.now(timezone.utc).date()
        for days in (2, 3, 40):
            with self.subTest(days=days):
                self.assertIsNone(util.date_age_years((today + timedelta(days=days)).isoformat()))

    def test_future_timestamp_still_rejected(self):
        ts = (datetime.now(timezone.utc) + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(util.date_age_years(ts))


class B7PartialDatesTest(unittest.TestCase):
    def expected(self, y, m=1):
        return (datetime.now(timezone.utc) - datetime(y, m, 1, tzinfo=timezone.utc)).total_seconds() / YEAR_S

    def test_year_only(self):
        age = util.date_age_years("2024")
        self.assertIsNotNone(age)
        self.assertAlmostEqual(age, self.expected(2024), delta=0.01)

    def test_year_month(self):
        age = util.date_age_years("2024-06")
        self.assertIsNotNone(age)
        self.assertAlmostEqual(age, self.expected(2024, 6), delta=0.01)

    def test_cli_input_date_year_month_is_used(self):
        stdin = json.dumps([{"url": "https://example.com/news/a", "title": "A", "date": "2024-06"},
                            {"url": "https://example.com/news/b", "title": "B", "date": "2023"}])
        rc, out, err = run_cli(["--no-net", "--mode", "news", "--format", "json"], stdin=stdin)
        self.assertEqual(rc, 0, err)
        rows = {r["url"]: r for r in rows_of(out)}
        for url, exp in (("https://example.com/news/a", self.expected(2024, 6)),
                         ("https://example.com/news/b", self.expected(2023))):
            with self.subTest(url=url):
                self.assertNotIn("date-unknown", rows[url]["flags"])
                self.assertAlmostEqual(rows[url]["meta"]["age_years"], exp, delta=0.01)


# --------------------------------------------------------------------------- B8: one age

def last_month_arxiv_id():
    now = datetime.now(timezone.utc)
    y, m = (now.year, now.month - 1) if now.month > 1 else (now.year - 1, 12)
    return "%02d%02d.01234" % (y % 100, m), datetime(y, m, 1, tzinfo=timezone.utc)


class B8AgeTest(unittest.TestCase):
    def arxiv_row(self):
        aid, start = last_month_arxiv_id()
        s2 = {"paperId": "p1", "title": "New paper", "citationCount": 0, "year": None,
              "publicationDate": None, "venue": None}
        res = drive([{"argv": academic("https://arxiv.org/abs/" + aid)}],
                    routes=[("api.semanticscholar.org", [{"json": s2}])], default={"code": 404})
        run = res["runs"][0]
        self.assertEqual(run["rc"], 0, run["stderr"])
        expected = (datetime.now(timezone.utc) - start).total_seconds() / YEAR_S
        return rows_of(run["stdout"])[0], expected

    def test_new_arxiv_paper_without_api_date_not_uncited(self):
        row, _ = self.arxiv_row()
        self.assertNotIn("uncited", row["flags"])
        self.assertNotIn("low-cite", row["flags"])

    def test_new_arxiv_paper_age_from_id(self):
        row, expected = self.arxiv_row()
        self.assertNotIn("date-unknown", row["flags"])
        self.assertAlmostEqual(row["meta"]["age_years"], expected, delta=0.02)

    def doi_row(self, rec):
        res = drive([{"argv": academic(doi_url("qa-age"))}],
                    routes=[("api.openalex.org", [{"json": rec}])])
        run = res["runs"][0]
        self.assertEqual(run["rc"], 0, run["stderr"])
        return rows_of(run["stdout"])[0]

    def test_unknown_age_skips_age_gated_rules(self):
        row = self.doi_row(oa_record(cites=0, year=None, date=None))
        self.assertIn("date-unknown", row["flags"])
        for flag in ("uncited", "low-cite", "unvetted"):
            self.assertNotIn(flag, row["flags"])

    def test_known_old_uncited_paper_still_flagged(self):
        row = self.doi_row(oa_record(cites=0, year=2015, date=None))
        self.assertIn("uncited", row["flags"])
        self.assertNotIn("date-unknown", row["flags"])


# --------------------------------------------------------------------------- B9: github hosts

class B9GithubHostsTest(unittest.TestCase):
    REPO = {"stargazers_count": 1234, "forks_count": 10, "archived": False,
            "pushed_at": "2026-01-01T00:00:00Z"}

    def repo_calls(self, urls):
        argv = ["--mode", "non-academic", "--format", "json", "--workers", "1"]
        for u in urls:
            argv += ["-u", u]
        res = drive([{"argv": argv}], routes=[("api.github.com/repos/", [{"json": self.REPO}])],
                    default={"json": {}})
        self.assertNotEqual(res["runs"][0]["rc"], "exception")
        return [c for c in res["calls"] if "api.github.com/repos" in c]

    def test_non_repo_github_pages_trigger_no_repo_lookup(self):
        urls = ["https://docs.github.com/en/actions/using-workflows",
                "https://gist.github.com/someuser/0123456789abcdef",
                "https://github.com/marketplace/actions-checkout",
                "https://github.com/settings/tokens",
                "https://github.com/apps/dependabot",
                "https://github.com/enterprise/startups"]
        for u in urls:
            with self.subTest(url=u):
                self.assertEqual(self.repo_calls([u]), [])

    def test_repo_pages_still_looked_up(self):
        for u, want in (("https://github.com/psf/requests", "/repos/psf/requests"),
                        ("https://www.github.com/pallets/flask", "/repos/pallets/flask")):
            with self.subTest(url=u):
                calls = self.repo_calls([u])
                self.assertEqual(len(calls), 1, calls)
                self.assertIn(want, calls[0])


# --------------------------------------------------------------------------- B10: parentheses

class B10ParenTest(unittest.TestCase):
    def urls(self, text):
        rc, out, err = run_cli(["--no-net", "--format", "json"], stdin=text)
        self.assertEqual(rc, 0, err)
        return [r["url"] for r in rows_of(out)]

    def test_balanced_paren_kept(self):
        u = "https://en.wikipedia.org/wiki/Python_(programming_language)"
        self.assertEqual(self.urls(u + "\n"), [u])

    def test_balanced_paren_kept_with_title(self):
        u = "https://en.wikipedia.org/wiki/Python_(programming_language)"
        self.assertEqual(self.urls(u + " | Python\n"), [u])

    def test_unbalanced_paren_stripped(self):
        self.assertEqual(self.urls("see (https://example.com/page)\n"), ["https://example.com/page"])

    def test_markdown_link_paren_stripped(self):
        self.assertEqual(self.urls("- [Page](https://example.com/page)\n"),
                         ["https://example.com/page"])

    def test_extra_paren_after_balanced_one_stripped(self):
        u = "https://en.wikipedia.org/wiki/Python_(programming_language)"
        self.assertEqual(self.urls("(" + u + ")\n"), [u])


# --------------------------------------------------------------------------- B11: fresh counters

class B11FreshCountersTest(unittest.TestCase):
    def test_failures_do_not_leak_into_offline_rerun(self):
        res = drive([{"argv": academic(doi_url("qa-k01"), doi_url("qa-k02"))},
                     {"argv": academic(doi_url("qa-k01"), extra=["--no-net"])}],
                    default=DOWN)
        first, second = res["runs"]
        self.assertEqual(first["rc"], 4, first["stderr"])
        self.assertEqual(second["rc"], 0, second["stderr"])
        self.assertNotIn("could not be reached", second["stderr"])
        self.assertNotIn("failed lookups", second["stderr"])

    def test_lookup_total_starts_at_zero(self):
        ok = [doi_url("qa-k%02d" % i) for i in range(1, 6)]
        res = drive([{"argv": academic(*ok)},
                     {"argv": academic(doi_url("qa-bad"))}],
                    routes=[("qa-bad", [DOWN])], default=OK)
        first, second = res["runs"]
        self.assertEqual(first["rc"], 0, first["stderr"])
        self.assertEqual(second["rc"], 4, second["stderr"])
        self.assertRegex(second["stderr"], r"\b1 of 1 external lookups")
        self.assertRegex(second["stderr"], r"api\.openalex\.org unreachable x1\b")

    def test_failure_breakdown_starts_empty(self):
        res = drive([{"argv": academic(doi_url("qa-k01"))},
                     {"argv": academic(doi_url("qa-k02"), doi_url("qa-k03"), doi_url("qa-k04"))}],
                    routes=[("qa-k01", [{"code": 403}]), ("qa-k02", [DOWN])], default=OK)
        second = res["runs"][1]
        self.assertRegex(second["stderr"], r"\b1 of 3 external lookups")
        self.assertNotIn("http-403", second["stderr"])


if __name__ == "__main__":
    unittest.main()
