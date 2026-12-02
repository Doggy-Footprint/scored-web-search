"""Independent tests for `srcscore.py --since SPEC`, the academic-only time cut.

Written from the change specification, not from the implementation. Everything is driven through
`srcscore_core.cli.main(argv)` and read back from its exit code, stdout and stderr:

1. `--since` only in `--mode academic` (the default); any other mode exits 2 with a stderr message.
2. SPEC is `YYYY`, `YYYY-MM`, `YYYY-MM-DD` (first day kept: Jan 1, the 1st, that day) or `<N>y` / `<N>m`
   (N > 0, any case; today in UTC minus N calendar years or months, day clamped to the month's end).
   Malformed specs, `0y`/`0m`, invalid dates and absolute dates after today exit 2. Today is accepted.
3. A source's date is the one recency uses: scholar date, scholar year, the arXiv id's YYMM (only when a
   scholar record exists without date or year), a GitHub repo root's `pushed_at`, an HN item's
   `created_at`, the input `date`. Invalid or future dates fall through.
4. Kept when the latest day the source can have been published is on or after the cutoff
   (`YYYY` -> Dec 31, `YYYY-MM` -> month end, datetime -> its UTC date).
5. No known date: never cut, keeps `date-unknown`.
6. BLOCKED (blocklist, retracted) wins over CUT.
7. A cut row: verdict `CUT`, score 0.0, flags exactly `["before-cutoff"]`.
8. compact never lists CUT rows; footer gains ` | CUT k` after BLOCKED and before ` | merged m`, only when k > 0.
9. table lists CUT rows; its `dropped` count covers DROP, BLOCKED and CUT.
10. Copies of one paper share one date, are cut together and fold into one row.
11. Without `--since`, scores and verdicts are unchanged.
12. SKILL.md documents the flag (Step 2), asking about a cut for "recent"/"latest" requests, the CUT verdict
    row, and stating the period under the report title (Step 6).

Readings where the spec is open:
- A source that is kept is otherwise untouched: its row equals the row of the same run without `--since`.
- The compact footer's `N sources` counts every row, CUT rows included, as it already counts BLOCKED rows.
- "After today" for an absolute SPEC is judged against today's UTC date, as the relative form is.

Nothing touches the network: `urllib.request.urlopen` is replaced by a fake that answers the lookups a test
names and returns 404 for the rest. Clamping cases freeze the clock in a subprocess by swapping the `datetime`
and `time` module clocks before `srcscore_core` is imported, so no private name is patched.
"""

import calendar
import collections
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import _pathsetup  # noqa: F401
from srcscore_core import cli

ROOT = _pathsetup.ROOT
SCRIPTS = _pathsetup.SCRIPTS
SKILL_MD = os.path.join(ROOT, "skills", "scored-web-search", "SKILL.md")

VERDICTS = ("PRIMARY", "SUPPORT", "SKIM", "WEAK", "DROP", "BLOCKED")
CUT_FLAGS = ["before-cutoff"]
OTHER_MODES = ("non-academic", "community-opinion", "news", "official-docs")

Run = collections.namedtuple("Run", "code out err calls")


# --------------------------------------------------------------------------- fake network

class _Resp:
    status = 200

    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self, *a, **kw):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeNet:
    """Stands in for urllib.request.urlopen. The first route whose key is a substring of the
    requested URL answers with its payload; every other URL is a 404 (an answered lookup with
    nothing in it, so no run ever reports unreachable lookups)."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.calls = []

    def __call__(self, req, timeout=None, *a, **kw):
        url = req.full_url if hasattr(req, "full_url") else str(req)
        self.calls.append(url)
        for key, payload in self.routes.items():
            if key in url:
                return _Resp(payload)
        raise urllib.error.HTTPError(url, 404, "not found", {}, None)


def openalex_record(pub_date=None, year=None, citations=10, retracted=False):
    return {"id": "https://openalex.org/W1", "display_name": "A paper", "cited_by_count": citations,
            "publication_year": year, "publication_date": pub_date, "is_retracted": retracted,
            "primary_location": {"source": {"display_name": "J", "type": "journal"}},
            "locations": [{"source": {"display_name": "J", "type": "journal"}}]}


def arxiv_route(arxiv_id, **fields):
    """OpenAlex answers the arXiv DOI (10.48550/arXiv.<id>) the scorer looks an arXiv URL up by."""
    return {"api.openalex.org/works/https://doi.org/10.48550/arXiv.%s" % arxiv_id: openalex_record(**fields)}


def doi_route(doi, **fields):
    return {"api.openalex.org/works/https://doi.org/%s" % doi: openalex_record(**fields)}


def github_route(owner_repo, pushed_at, stars=100):
    return {"api.github.com/repos/%s" % owner_repo: {
        "full_name": owner_repo, "stargazers_count": stars, "forks_count": 1, "archived": False,
        "pushed_at": pushed_at}}


def hn_route(item_id, created_at, points=50):
    return {"hn.algolia.com/api/v1/items/%s" % item_id: {
        "id": int(item_id), "points": points, "children": [], "created_at": created_at}}


# --------------------------------------------------------------------------- running the CLI

def run_cli(args, records=None, routes=None):
    """cli.main in-process, offline, with an empty cache. `records` go in as a JSON --in file."""
    fake = FakeNet(routes)
    out, err = io.StringIO(), io.StringIO()
    with tempfile.TemporaryDirectory() as tmp:
        argv = list(args)
        if records is not None:
            path = os.path.join(tmp, "in.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(records, f)
            argv += ["--in", path]
        with mock.patch("urllib.request.urlopen", fake), \
                mock.patch.object(cli, "CACHE_DIR", os.path.join(tmp, "cache")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(argv + ["--workers", "1"])
            except SystemExit as e:  # argparse rejects a bad value by exiting
                code = 0 if e.code is None else e.code
    return Run(code, out.getvalue(), err.getvalue(), fake.calls)


def rows_by_url(run):
    return {r["url"]: r for r in json.loads(run.out)}


def rec(url, d=None, title="t"):
    r = {"url": url, "title": title}
    if d is not None:
        r["date"] = d
    return r


def utc_today():
    return datetime.now(timezone.utc).date()


def months_back(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 - n, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def years_back(d, n):
    y = d.year - n
    return date(y, d.month, min(d.day, calendar.monthrange(y, d.month)[1]))


def prev_month(d):
    return months_back(d.replace(day=1), 1)


def label(row):
    cut = row["verdict"] == "CUT"
    flagged = "before-cutoff" in row["flags"]
    if cut != flagged:
        return "inconsistent(%s,%s)" % (row["verdict"], row["flags"])
    return "CUT" if cut else "kept"


class CliCase(unittest.TestCase):
    maxDiff = None

    def run_ok(self, args, records=None, routes=None):
        run = run_cli(args, records, routes)
        self.assertEqual(run.code, 0, "exit %s, stderr: %s" % (run.code, run.err))
        return run

    def json_rows(self, args, records=None, routes=None):
        return rows_by_url(self.run_ok(list(args) + ["--format", "json"], records, routes))

    def cut_map(self, since, dates):
        """{input date: "CUT" | "kept"} for offline records that carry only that date."""
        records = [rec("https://example.org/p/%d" % i, d) for i, d in enumerate(dates)]
        rows = self.json_rows(["--no-net", "--since", since], records)
        return {d: label(rows[r["url"]]) for d, r in zip(dates, records)}

    def assertCutRow(self, row):
        self.assertEqual((row["verdict"], row["score"], row["flags"]), ("CUT", 0.0, CUT_FLAGS), row["url"])

    def assertKept(self, row):
        self.assertNotEqual(row["verdict"], "CUT", row["url"])
        self.assertNotIn("before-cutoff", row["flags"], row["url"])

    def assertRejected(self, args, records=None):
        run = run_cli(args, records if records is not None else [rec("https://example.org/a", "2020-01-01")])
        self.assertEqual(run.code, 2, "args %r: exit %s, stdout %r" % (args, run.code, run.out))
        self.assertTrue(run.err.strip(), "args %r: exit 2 without a stderr message" % (args,))
        self.assertEqual(run.out, "", "args %r printed results on a rejected run" % (args,))
        return run


# --------------------------------------------------------------------------- 1. academic only

class AcademicOnlyTests(CliCase):
    def test_other_modes_exit_2_with_a_message(self):
        for mode in OTHER_MODES:
            for spec in ("2020", "1y"):
                with self.subTest(mode=mode, spec=spec):
                    self.assertRejected(["--no-net", "--mode", mode, "--since", spec])

    def test_other_modes_still_run_without_since(self):
        for mode in OTHER_MODES:
            with self.subTest(mode=mode):
                self.run_ok(["--no-net", "--mode", mode], [rec("https://example.org/a", "2020-01-01")])

    def test_academic_default_and_explicit(self):
        records = [rec("https://example.org/p2019", "2019-01-01"), rec("https://example.org/p2024", "2024-01-01")]
        for extra in ([], ["--mode", "academic"]):
            with self.subTest(extra=extra):
                rows = self.json_rows(["--no-net", "--since", "2020"] + extra, records)
                self.assertCutRow(rows["https://example.org/p2019"])
                self.assertKept(rows["https://example.org/p2024"])

    def test_help_lists_the_flag(self):
        run = run_cli(["--help"])
        self.assertEqual(run.code, 0)
        self.assertIn("--since", run.out)


# --------------------------------------------------------------------------- 2. SPEC forms

class AbsoluteSpecTests(CliCase):
    def test_year_keeps_from_jan_1(self):
        self.assertEqual(self.cut_map("2021", ["2020-12-31", "2021-01-01", "2020", "2021", "2020-12", "2021-01"]),
                         {"2020-12-31": "CUT", "2021-01-01": "kept", "2020": "CUT", "2021": "kept",
                          "2020-12": "CUT", "2021-01": "kept"})

    def test_month_keeps_from_the_1st(self):
        self.assertEqual(self.cut_map("2021-06", ["2021-05-31", "2021-06-01", "2021-05", "2021-06", "2021", "2020"]),
                         {"2021-05-31": "CUT", "2021-06-01": "kept", "2021-05": "CUT", "2021-06": "kept",
                          "2021": "kept", "2020": "CUT"})

    def test_day_keeps_from_that_day(self):
        self.assertEqual(self.cut_map("2021-06-15", ["2021-06-14", "2021-06-15", "2021-06-16"]),
                         {"2021-06-14": "CUT", "2021-06-15": "kept", "2021-06-16": "kept"})

    def test_today_is_accepted(self):
        today = utc_today()
        for spec in (today.isoformat(), today.strftime("%Y-%m"), str(today.year)):
            with self.subTest(spec=spec):
                rows = self.json_rows(["--no-net", "--since", spec], [rec("https://example.org/t", today.isoformat())])
                self.assertKept(rows["https://example.org/t"])

    def test_after_today_exits_2(self):
        today = utc_today()
        first_next_month = months_back(today.replace(day=1), -1)
        for spec in ((today + timedelta(days=1)).isoformat(), first_next_month.strftime("%Y-%m"),
                     str(today.year + 1), "2999-01-01"):
            with self.subTest(spec=spec):
                self.assertRejected(["--no-net", "--since", spec])


class RelativeSpecTests(CliCase):
    """Expectations come from the real UTC date, computed again after the run to catch midnight."""

    CASES = (("1y", years_back, 1), ("2Y", years_back, 2), ("1m", months_back, 1), ("6M", months_back, 6),
             ("12m", months_back, 12), ("18m", months_back, 18))

    def check(self, spec, back, n):
        for _ in range(2):
            today = utc_today()
            c = back(today, n)
            dates = {c.isoformat(): "kept", (c - timedelta(days=1)).isoformat(): "CUT",
                     c.strftime("%Y-%m"): "kept", prev_month(c).strftime("%Y-%m"): "CUT",
                     str(c.year): "kept", str(c.year - 1): "CUT",
                     c.isoformat() + "T00:00:00Z": "kept",
                     (c - timedelta(days=1)).isoformat() + "T23:59:59Z": "CUT"}
            got = self.cut_map(spec, list(dates))
            if utc_today() == today:
                self.assertEqual(got, dates, "spec %s, today %s, cutoff %s" % (spec, today, c))
                return
        self.fail("UTC date kept changing during the run")

    def test_relative_specs(self):
        for spec, back, n in self.CASES:
            with self.subTest(spec=spec):
                self.check(spec, back, n)

    def test_case_insensitive(self):
        records = [rec("https://example.org/%d" % i, d) for i, d in
                   enumerate(("2001-01-01", utc_today().isoformat()))]
        for lo, hi in (("1y", "1Y"), ("3m", "3M")):
            with self.subTest(spec=hi):
                a = self.json_rows(["--no-net", "--since", lo], records)
                b = self.json_rows(["--no-net", "--since", hi], records)
                self.assertEqual({u: r["verdict"] for u, r in a.items()}, {u: r["verdict"] for u, r in b.items()})
                self.assertEqual(b["https://example.org/0"]["verdict"], "CUT")


class BadSpecTests(CliCase):
    def test_malformed_zero_and_invalid_exit_2(self):
        for spec in ("abc", "3d", "1.5y", "0y", "0m", "0Y", "y", "m", "--since=", "-1y", "1y2m",
                     "2021-13", "2021-02-30", "2021-00", "2023-02-29", "2021-04-31", "2021-06-00"):
            with self.subTest(spec=spec):
                args = ["--no-net", spec] if spec.startswith("--since=") else ["--no-net", "--since=" + spec]
                self.assertRejected(args)


# --------------------------------------------------------------------------- 2. clamping under a frozen clock

RUNNER = r'''
import json, sys
cfg = json.load(open(sys.argv[1], encoding="utf-8"))
if cfg.get("freeze"):
    import datetime as _dt, time as _time
    _Y, _M, _D = map(int, cfg["freeze"].split("-"))
    _RealDT, _RealDate = _dt.datetime, _dt.date
    _FROZEN = _RealDT(_Y, _M, _D, 12, 0, 0, tzinfo=_dt.timezone.utc)

    class FrozenDateTime(_RealDT):
        @classmethod
        def now(cls, tz=None):
            t = _FROZEN.replace(tzinfo=None) if tz is None else _FROZEN.astimezone(tz)
            return cls(t.year, t.month, t.day, t.hour, t.minute, t.second, t.microsecond, t.tzinfo)

        @classmethod
        def utcnow(cls):
            return cls.now(None)

        @classmethod
        def today(cls):
            return cls.now(None)

    class FrozenDate(_RealDate):
        @classmethod
        def today(cls):
            return cls(_Y, _M, _D)

    _dt.datetime, _dt.date = FrozenDateTime, FrozenDate
    _EPOCH = _FROZEN.timestamp()
    _gm, _lt = _time.gmtime, _time.localtime
    _time.time = lambda: _EPOCH
    _time.gmtime = lambda s=None: _gm(_EPOCH if s is None else s)
    _time.localtime = lambda s=None: _lt(_EPOCH if s is None else s)

import urllib.error, urllib.request
ROUTES = cfg.get("routes") or {}

class _Resp:
    status = 200
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")
    def read(self, *a, **k):
        return self._body
    def __enter__(self):
        return self
    def __exit__(self, *e):
        return False

def _urlopen(req, timeout=None, *a, **k):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    for key, payload in ROUTES.items():
        if key in url:
            return _Resp(payload)
    raise urllib.error.HTTPError(url, 404, "not found", {}, None)

urllib.request.urlopen = _urlopen
sys.path.insert(0, cfg["scripts"])
from srcscore_core import cli
try:
    code = cli.main(cfg["argv"])
except SystemExit as e:
    code = 0 if e.code is None else e.code
sys.stdout.flush()
sys.exit(code if isinstance(code, int) else 1)
'''


def run_subprocess(args, records=None, routes=None, freeze=None, scripts=SCRIPTS):
    """cli.main in a fresh interpreter, optionally with every clock frozen at noon UTC of `freeze`."""
    with tempfile.TemporaryDirectory() as tmp:
        argv = list(args) + ["--workers", "1"]
        if records is not None:
            path = os.path.join(tmp, "in.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(records, f)
            argv += ["--in", path]
        runner = os.path.join(tmp, "runner.py")
        with open(runner, "w", encoding="utf-8") as f:
            f.write(RUNNER)
        cfg = os.path.join(tmp, "cfg.json")
        with open(cfg, "w", encoding="utf-8") as f:
            json.dump({"argv": argv, "routes": routes or {}, "freeze": freeze, "scripts": scripts}, f)
        env = dict(os.environ, TZ="UTC", PYTHONDONTWRITEBYTECODE="1", SRCSCORE_CACHE=os.path.join(tmp, "cache"))
        p = subprocess.run([sys.executable, runner, cfg], capture_output=True, text=True, env=env,
                           cwd=tmp, timeout=120)
    return Run(p.returncode, p.stdout, p.stderr, [])


class FrozenClockTests(CliCase):
    def frozen_cut_map(self, today, since, dates):
        records = [rec("https://example.org/p/%d" % i, d) for i, d in enumerate(dates)]
        # The freeze reaches the scorer's clock: a day after the frozen today is a future date to recency.
        probe = rec("https://example.org/probe", (date.fromisoformat(today) + timedelta(days=30)).isoformat())
        run = run_subprocess(["--no-net", "--format", "json", "--since", since], records + [probe], freeze=today)
        self.assertEqual(run.code, 0, "frozen %s --since %s: exit %s, stderr: %s" % (today, since, run.code, run.err))
        rows = rows_by_url(run)
        self.assertIn("date-unknown", rows[probe["url"]]["flags"], "the frozen clock did not reach the scorer")
        return {d: label(rows[r["url"]]) for d, r in zip(dates, records)}

    def test_leap_day_minus_one_year_clamps_to_feb_28(self):
        for spec in ("1y", "12m"):
            with self.subTest(spec=spec):
                self.assertEqual(
                    self.frozen_cut_map("2024-02-29", spec, ["2023-02-27", "2023-02-28", "2023-03-01", "2023-02", "2023-01"]),
                    {"2023-02-27": "CUT", "2023-02-28": "kept", "2023-03-01": "kept", "2023-02": "kept", "2023-01": "CUT"})

    def test_month_end_minus_one_month_clamps(self):
        cases = (("2026-03-31", "1m", "2026-02-28"), ("2024-03-31", "1m", "2024-02-29"),
                 ("2026-03-31", "13m", "2025-02-28"), ("2026-05-31", "3M", "2026-02-28"),
                 ("2026-07-31", "1m", "2026-06-30"))
        for today, spec, cutoff in cases:
            c = date.fromisoformat(cutoff)
            dates = {cutoff: "kept", (c - timedelta(days=1)).isoformat(): "CUT", (c + timedelta(days=1)).isoformat(): "kept"}
            with self.subTest(today=today, spec=spec):
                self.assertEqual(self.frozen_cut_map(today, spec, list(dates)), dates)

    def test_today_and_future_under_frozen_clock(self):
        ok = run_subprocess(["--no-net", "--since", "2024-02-29"], [rec("https://example.org/a", "2024-02-29")],
                            freeze="2024-02-29")
        self.assertEqual(ok.code, 0, ok.err)
        for spec in ("2024-03-01", "2024-03", "2025"):
            with self.subTest(spec=spec):
                run = run_subprocess(["--no-net", "--since", spec], [rec("https://example.org/a", "2024-02-29")],
                                     freeze="2024-02-29")
                self.assertEqual(run.code, 2, run.out)
                self.assertTrue(run.err.strip())


# --------------------------------------------------------------------------- 3. which date

class DateSourceTests(CliCase):
    A_OLD = "https://arxiv.org/abs/1905.00001"
    A_NEW = "https://arxiv.org/abs/2401.00002"

    def test_scholar_date_beats_input_date(self):
        routes = {**arxiv_route("1905.00001", pub_date="2019-05-10", year=2019),
                  **arxiv_route("2401.00002", pub_date="2024-01-10", year=2024)}
        rows = self.json_rows(["--since", "2020"],
                              [rec(self.A_OLD, "2025-01-01"), rec(self.A_NEW, "2015-01-01")], routes)
        self.assertCutRow(rows[self.A_OLD])
        self.assertKept(rows[self.A_NEW])

    def test_scholar_year_when_no_usable_date(self):
        for pub_date in (None, "not-a-date", "2019-02-30", "2099-01-01"):
            with self.subTest(pub_date=pub_date):
                routes = arxiv_route("1905.00001", pub_date=pub_date, year=2019)
                rows = self.json_rows(["--since", "2020"], [rec(self.A_OLD, "2025-01-01")], routes)
                self.assertCutRow(rows[self.A_OLD])

    def test_scholar_year_reads_as_dec_31(self):
        routes = arxiv_route("1905.00001", year=2019)
        for since, want in (("2019-12-31", "kept"), ("2020-01-01", "CUT")):
            with self.subTest(since=since):
                rows = self.json_rows(["--since", since], [rec(self.A_OLD, "2025-01-01")], routes)
                self.assertEqual(label(rows[self.A_OLD]), want)

    def test_arxiv_id_month_when_scholar_has_no_date_or_year(self):
        url = "https://arxiv.org/abs/2105.01234"
        routes = arxiv_route("2105.01234", citations=10)
        for since, want in (("2021-05-31", "kept"), ("2021-05", "kept"), ("2021-06-01", "CUT"), ("2021-06", "CUT")):
            with self.subTest(since=since):
                rows = self.json_rows(["--since", since], [rec(url, "2025-01-01")], routes)
                self.assertEqual(label(rows[url]), want)

    def test_arxiv_old_scheme_id_month(self):
        url = "https://arxiv.org/abs/hep-th/9901001"
        routes = arxiv_route("hep-th/9901001", citations=10)
        for since, want in (("1999-01-31", "kept"), ("1999-02-01", "CUT")):
            with self.subTest(since=since):
                rows = self.json_rows(["--since", since], [rec(url, "2025-01-01")], routes)
                self.assertEqual(label(rows[url]), want)

    def test_future_scholar_year_falls_through_to_arxiv_month(self):
        rows = self.json_rows(["--since", "2020"], [rec(self.A_OLD, "2025-01-01")],
                              arxiv_route("1905.00001", year=2099))
        self.assertCutRow(rows[self.A_OLD])

    def test_arxiv_id_month_unused_without_a_scholar_record(self):
        # Every lookup 404s: no scholar record, so the input date decides, and without one nothing does.
        dated, undated = "https://arxiv.org/abs/1801.00001", "https://arxiv.org/abs/1801.00002"
        rows = self.json_rows(["--since", "2020"], [rec(dated, "2025-01-01"), rec(undated)])
        self.assertKept(rows[dated])
        self.assertKept(rows[undated])
        self.assertIn("date-unknown", rows[undated]["flags"])

    def test_arxiv_offline_uses_the_input_date_only(self):
        dated, undated = "https://arxiv.org/abs/1801.00001", "https://arxiv.org/abs/1801.00002"
        rows = self.json_rows(["--no-net", "--since", "2020"], [rec(dated, "2019-06-01"), rec(undated)])
        self.assertCutRow(rows[dated])
        self.assertKept(rows[undated])

    def test_github_repo_root_pushed_at_beats_input_date(self):
        old, new = "https://github.com/acme/oldrepo", "https://github.com/acme/newrepo"
        routes = {**github_route("acme/oldrepo", "2019-05-01T00:00:00Z"),
                  **github_route("acme/newrepo", "2025-05-01T00:00:00Z")}
        rows = self.json_rows(["--since", "2020"], [rec(old, "2025-01-01"), rec(new, "2015-01-01")], routes)
        self.assertCutRow(rows[old])
        self.assertKept(rows[new])

    def test_github_below_repo_root_uses_the_input_date(self):
        old = "https://github.com/acme/oldrepo/blob/main/x.py"
        new = "https://github.com/acme/newrepo/blob/main/x.py"
        routes = {**github_route("acme/oldrepo", "2019-05-01T00:00:00Z"),
                  **github_route("acme/newrepo", "2025-05-01T00:00:00Z")}
        rows = self.json_rows(["--since", "2020"], [rec(old, "2025-01-01"), rec(new, "2015-01-01")], routes)
        self.assertKept(rows[old])
        self.assertCutRow(rows[new])

    def test_future_pushed_at_falls_through_to_input_date(self):
        url = "https://github.com/acme/futurerepo"
        rows = self.json_rows(["--since", "2020"], [rec(url, "2015-01-01")],
                              github_route("acme/futurerepo", "2099-01-01T00:00:00Z"))
        self.assertCutRow(rows[url])

    def test_hn_item_created_at_beats_input_date(self):
        old, new = "https://news.ycombinator.com/item?id=4242", "https://news.ycombinator.com/item?id=5353"
        routes = {**hn_route("4242", "2019-05-01T10:00:00.000Z"), **hn_route("5353", "2025-05-01T10:00:00.000Z")}
        rows = self.json_rows(["--since", "2020"], [rec(old, "2025-01-01"), rec(new, "2015-01-01")], routes)
        self.assertCutRow(rows[old])
        self.assertKept(rows[new])

    def test_input_date_offline(self):
        self.assertEqual(self.cut_map("2020", ["2019-06-01", "2020-06-01"]), {"2019-06-01": "CUT", "2020-06-01": "kept"})


# --------------------------------------------------------------------------- 4. cut boundary

class BoundaryTests(CliCase):
    def test_spec_example(self):
        self.assertEqual(self.cut_map("2021-06-15", ["2021", "2021-06", "2021-05", "2021-06-14", "2021-06-15"]),
                         {"2021": "kept", "2021-06": "kept", "2021-05": "CUT", "2021-06-14": "CUT", "2021-06-15": "kept"})

    def test_month_end_and_leap_february(self):
        self.assertEqual(self.cut_map("2024-02-29", ["2024-02", "2024-01", "2024-02-28"]),
                         {"2024-02": "kept", "2024-01": "CUT", "2024-02-28": "CUT"})
        self.assertEqual(self.cut_map("2021-12-31", ["2021", "2021-12", "2021-11", "2020"]),
                         {"2021": "kept", "2021-12": "kept", "2021-11": "CUT", "2020": "CUT"})

    def test_datetime_reads_as_its_utc_date(self):
        self.assertEqual(
            self.cut_map("2021-06-15", ["2021-06-14T23:30:00-02:00", "2021-06-15T01:00:00+05:00",
                                        "2021-06-15T00:00:00Z", "2021-06-14T23:59:59Z", "2021-06-15T00:00:00+00:00"]),
            {"2021-06-14T23:30:00-02:00": "kept", "2021-06-15T01:00:00+05:00": "CUT",
             "2021-06-15T00:00:00Z": "kept", "2021-06-14T23:59:59Z": "CUT", "2021-06-15T00:00:00+00:00": "kept"})

    def test_api_datetimes_read_as_their_utc_date(self):
        gh_cut, gh_kept = "https://github.com/acme/edge1", "https://github.com/acme/edge2"
        hn_cut, hn_kept = "https://news.ycombinator.com/item?id=7001", "https://news.ycombinator.com/item?id=7002"
        routes = {**github_route("acme/edge1", "2021-06-14T23:59:59Z"),
                  **github_route("acme/edge2", "2021-06-15T00:00:00Z"),
                  **hn_route("7001", "2021-06-14T23:59:59.000Z"), **hn_route("7002", "2021-06-15T00:00:01.000Z")}
        rows = self.json_rows(["--since", "2021-06-15"], [rec(u) for u in (gh_cut, gh_kept, hn_cut, hn_kept)], routes)
        self.assertEqual({u: label(rows[u]) for u in (gh_cut, gh_kept, hn_cut, hn_kept)},
                         {gh_cut: "CUT", gh_kept: "kept", hn_cut: "CUT", hn_kept: "kept"})

    def test_kept_rows_are_untouched(self):
        records = [rec("https://www.nature.com/articles/s41586-025-0002-2", "2025-06-01"), rec("https://example.org/p2024", "2024-01-01"),
                   rec("https://example.org/none"), rec("https://example.org/p2019", "2019-01-01")]
        plain = self.json_rows(["--no-net"], records)
        since = self.json_rows(["--no-net", "--since", "2020"], records)
        for url in ("https://www.nature.com/articles/s41586-025-0002-2", "https://example.org/p2024", "https://example.org/none"):
            with self.subTest(url=url):
                pick = lambda r: (r["score"], r["verdict"], r["flags"], r["signals"])  # noqa: E731
                self.assertEqual(pick(since[url]), pick(plain[url]))


# --------------------------------------------------------------------------- 5. unknown dates

class UnknownDateTests(CliCase):
    def test_no_known_date_is_never_cut(self):
        records = [rec("https://example.org/none"), rec("https://example.org/bad", "garbage"),
                   rec("https://example.org/invalid", "2021-02-30"), rec("https://example.org/future", "2099-01-01"),
                   rec("https://example.org/empty", "")]
        for spec in ("1m", utc_today().isoformat()):
            with self.subTest(spec=spec):
                rows = self.json_rows(["--no-net", "--since", spec], records)
                for r in records:
                    self.assertKept(rows[r["url"]])
                    self.assertIn("date-unknown", rows[r["url"]]["flags"], r["url"])


# --------------------------------------------------------------------------- 6. BLOCKED wins

class BlockedWinsTests(CliCase):
    def test_blocklisted_old_source_stays_blocked(self):
        url = "https://sci-hub.se/10.1000/x2015"
        rows = self.json_rows(["--no-net", "--since", "2020"], [rec(url, "2015-01-01")])
        self.assertEqual((rows[url]["verdict"], rows[url]["score"]), ("BLOCKED", 0.0))
        self.assertNotIn("before-cutoff", rows[url]["flags"])

    def test_retracted_old_paper_stays_blocked(self):
        url = "https://doi.org/10.5555/retracted.2015"
        routes = doi_route("10.5555/retracted.2015", pub_date="2015-03-01", year=2015, retracted=True)
        rows = self.json_rows(["--since", "2020"], [rec(url, "2015-03-01")], routes)
        self.assertEqual((rows[url]["verdict"], rows[url]["score"]), ("BLOCKED", 0.0))
        self.assertNotIn("before-cutoff", rows[url]["flags"])

    def test_blocked_counted_as_blocked_in_compact(self):
        records = [rec("https://sci-hub.se/10.1000/x2015", "2015-01-01"), rec("https://example.org/p2019", "2015-01-01")]
        footer = self.run_ok(["--no-net", "--since", "2020", "--format", "compact"], records).out.splitlines()[-1]
        self.assertIn("| BLOCKED 1 | CUT 1", footer)


# --------------------------------------------------------------------------- 7. CUT row shape

class CutRowTests(CliCase):
    def test_offline_cut_row(self):
        # Offline rows otherwise carry net:off; a nature.com row would otherwise be PRIMARY.
        records = [rec("https://www.nature.com/articles/s41586-019-0001-1", "2019-06-01"), rec("https://example.org/p2019", "2019-06-01"),
                   rec("https://www.geeksforgeeks.org/g2019", "2019-06-01")]
        rows = self.json_rows(["--no-net", "--since", "2020"], records)
        for r in records:
            self.assertCutRow(rows[r["url"]])

    def test_online_cut_row_drops_preprint_flags(self):
        url = "https://arxiv.org/abs/1905.00001"
        routes = arxiv_route("1905.00001", pub_date="2019-05-10", year=2019, citations=0)
        plain = self.json_rows([], [rec(url)], routes)
        self.assertTrue(plain[url]["flags"], "precondition: the uncut row carries flags")
        rows = self.json_rows(["--since", "2020"], [rec(url)], routes)
        self.assertCutRow(rows[url])


# --------------------------------------------------------------------------- 8. compact

def compact_parts(out):
    lines = out.rstrip("\n").splitlines()
    return lines[0], lines[1:-1], lines[-1]


def expected_footer(rows):
    counts = collections.Counter(r["verdict"] for r in rows)
    s = "-- %d sources | %s" % (len(rows), " | ".join("%s %d" % (v, counts[v]) for v in VERDICTS))
    if counts["CUT"]:
        s += " | CUT %d" % counts["CUT"]
    merged = sum(r.get("merged", 0) for r in rows)
    return s + (" | merged %d" % merged if merged else "")


MIXED = [rec("https://www.nature.com/articles/s41586-019-0001-1", "2019-06-01", "Old Nature paper"),
         rec("https://www.nature.com/articles/s41586-025-0002-2", "2025-06-01", "New Nature paper"),
         rec("https://example.org/p2019", "2019-01-01"),
         rec("https://example.org/none"),
         rec("https://sci-hub.se/10.1000/x2015", "2015-01-01"),
         rec("https://www.geeksforgeeks.org/g2025", "2025-06-01")]
MIXED_CUT = ("https://www.nature.com/articles/s41586-019-0001-1", "https://example.org/p2019")


class CompactTests(CliCase):
    def test_cut_rows_are_never_listed(self):
        plain = self.run_ok(["--no-net", "--format", "compact"], MIXED).out
        self.assertIn(MIXED_CUT[0], plain, "precondition: the old Nature row is listed without --since")
        out = self.run_ok(["--no-net", "--since", "2020", "--format", "compact"], MIXED).out
        header, body, _ = compact_parts(out)
        self.assertEqual(header, compact_parts(plain)[0])
        for url in MIXED_CUT:
            self.assertNotIn(url, out)
        for line in body:
            self.assertNotRegex(line, r"^\s*[\d.]+ CUT\b")
        self.assertIn("https://www.nature.com/articles/s41586-025-0002-2", out)

    def test_footer_appends_cut_after_blocked(self):
        jrows = json.loads(self.run_ok(["--no-net", "--since", "2020", "--format", "json"], MIXED).out)
        self.assertEqual(sum(r["verdict"] == "CUT" for r in jrows), 2)
        footer = compact_parts(self.run_ok(["--no-net", "--since", "2020", "--format", "compact"], MIXED).out)[2]
        self.assertRegex(footer, r"\| BLOCKED 1 \| CUT 2$")
        self.assertEqual(footer, expected_footer(jrows))

    def test_footer_cut_before_merged(self):
        paper = ["https://arxiv.org/abs/1905.00001", "https://arxiv.org/pdf/1905.00001"]
        routes = {**arxiv_route("1905.00001", pub_date="2019-05-10", year=2019),
                  **arxiv_route("2401.00002", pub_date="2024-01-10", year=2024)}
        cases = (("merged rows cut", [rec(u) for u in paper] + [rec("https://example.org/p2024", "2024-01-01")]),
                 ("merged rows kept", [rec("https://arxiv.org/abs/2401.00002"), rec("https://arxiv.org/pdf/2401.00002"),
                                       rec("https://example.org/p2019", "2019-01-01")]))
        for name, records in cases:
            with self.subTest(name):
                jrows = json.loads(self.run_ok(["--since", "2020", "--format", "json"], records, routes).out)
                footer = compact_parts(self.run_ok(["--since", "2020", "--format", "compact"], records, routes).out)[2]
                self.assertRegex(footer, r"\| BLOCKED 0 \| CUT 1 \| merged 1$")
                self.assertEqual(footer, expected_footer(jrows))

    def test_no_cut_rows_footer_is_byte_identical(self):
        records = [r for r in MIXED if r["url"] not in MIXED_CUT]
        for args, recs, routes in ((["--no-net"], records, None),
                                   (["--no-net"], MIXED, None),
                                   ([], [rec("https://arxiv.org/abs/2401.00002"), rec("https://arxiv.org/pdf/2401.00002")],
                                    arxiv_route("2401.00002", pub_date="2024-01-10", year=2024))):
            for since in ("2000", "1900-01-01"):
                with self.subTest(n=len(recs), since=since):
                    plain = self.run_ok(args + ["--format", "compact"], recs, routes).out
                    cut = self.run_ok(args + ["--since", since, "--format", "compact"], recs, routes).out
                    self.assertNotIn("CUT", cut)
                    self.assertEqual(compact_parts(cut)[2], compact_parts(plain)[2])

    def test_no_cut_rows_whole_output_identical(self):
        plain = self.run_ok(["--no-net", "--format", "compact"], MIXED).out
        cut = self.run_ok(["--no-net", "--since", "2000", "--format", "compact"], MIXED).out
        self.assertEqual(cut, plain)


# --------------------------------------------------------------------------- 9. table

class TableTests(CliCase):
    def test_cut_rows_listed_and_counted_as_dropped(self):
        jrows = json.loads(self.run_ok(["--no-net", "--since", "2020", "--format", "json"], MIXED).out)
        out = self.run_ok(["--no-net", "--since", "2020", "--format", "table"], MIXED).out
        lines = out.rstrip("\n").splitlines()
        for url in MIXED_CUT:
            self.assertTrue(any(re.match(r"^\s*0\.0 CUT\s.*\s%s$" % re.escape(url), ln) for ln in lines),
                            "no CUT row for %s in:\n%s" % (url, out))
        self.assertEqual(len(lines) - 2, len(jrows), "every row is listed")
        counts = collections.Counter(r["verdict"] for r in jrows)
        citable = counts["PRIMARY"] + counts["SUPPORT"]
        dropped = counts["DROP"] + counts["BLOCKED"] + counts["CUT"]
        self.assertEqual(counts["CUT"], 2)
        self.assertEqual(lines[-1], "-- %d sources | %d citable | %d dropped" % (len(jrows), citable, dropped))


# --------------------------------------------------------------------------- 10. copies of one paper

class SamePaperTests(CliCase):
    COPIES = ["https://arxiv.org/abs/1905.00001", "https://arxiv.org/pdf/1905.00001",
              "https://arxiv.org/html/1905.00001", "https://arxiv.org/abs/1905.00001v2"]

    def rows(self, args, routes):
        return json.loads(self.run_ok(list(args) + ["--format", "json"], [rec(u) for u in self.COPIES], routes).out)

    def test_copies_cut_together_into_one_row(self):
        routes = arxiv_route("1905.00001", pub_date="2019-05-10", year=2019)
        plain = self.rows([], routes)
        self.assertEqual(len(plain), 1, "precondition: the copies fold into one row without --since")
        rows = self.rows(["--since", "2020"], routes)
        self.assertEqual(len(rows), 1, rows)
        row = rows[0]
        self.assertCutRow(row)
        self.assertEqual(row.get("merged"), len(self.COPIES) - 1)
        self.assertEqual(sorted([row["url"]] + row.get("aliases", [])), sorted(self.COPIES))

    def test_copies_kept_together(self):
        rows = self.rows(["--since", "2019-05-10"], arxiv_route("1905.00001", pub_date="2019-05-10", year=2019))
        self.assertEqual(len(rows), 1, rows)
        self.assertKept(rows[0])
        self.assertEqual(rows[0].get("merged"), len(self.COPIES) - 1)

    def test_copies_cut_together_on_the_arxiv_month(self):
        rows = self.rows(["--since", "2019-06"], arxiv_route("1905.00001", citations=10))
        self.assertEqual(len(rows), 1, rows)
        self.assertCutRow(rows[0])


# --------------------------------------------------------------------------- 11. no --since

NET_RECORDS = [rec("https://arxiv.org/abs/1905.00001"), rec("https://arxiv.org/pdf/1905.00001"),
               rec("https://arxiv.org/abs/2105.01234", "2025-01-01"), rec("https://arxiv.org/abs/1801.00001"),
               rec("https://github.com/acme/oldrepo", "2025-01-01"), rec("https://github.com/acme/oldrepo/blob/main/x.py"),
               rec("https://news.ycombinator.com/item?id=4242"), rec("https://doi.org/10.5555/retracted.2015"),
               rec("https://doi.org/10.5555/fine.2018"), rec("https://example.org/blog", "2023-03-01"),
               rec("https://example.org/fresh", "2026-03-01")]
NET_ROUTES = {**arxiv_route("1905.00001", pub_date="2019-05-10", year=2019, citations=300),
              **arxiv_route("2105.01234", citations=10),
              **github_route("acme/oldrepo", "2019-05-01T00:00:00Z"),
              **hn_route("4242", "2019-05-01T10:00:00.000Z"),
              **doi_route("10.5555/retracted.2015", pub_date="2015-03-01", year=2015, retracted=True),
              **doi_route("10.5555/fine.2018", pub_date="2018-03-01", year=2018, citations=40)}
OFFLINE_RECORDS = MIXED + [rec("https://arxiv.org/abs/1801.00001", "2018-01-15"),
                           rec("https://example.org/dt", "2021-06-14T23:30:00-02:00"),
                           rec("https://example.org/future", "2099-01-01"),
                           rec("https://example.org/fresh", "2026-03-01")]


class NoSinceUnchangedTests(CliCase):
    def test_old_sources_are_not_cut_without_since(self):
        for args, records, routes in ((["--no-net"], OFFLINE_RECORDS, None), ([], NET_RECORDS, NET_ROUTES)):
            with self.subTest(net=not args):
                rows = json.loads(self.run_ok(args + ["--format", "json"], records, routes).out)
                for r in rows:
                    self.assertNotEqual(r["verdict"], "CUT", r["url"])
                    self.assertNotIn("before-cutoff", r["flags"], r["url"])
                for fmt in ("compact", "table"):
                    self.assertNotRegex(self.run_ok(args + ["--format", fmt], records, routes).out, r"\bCUT\b")


# --------------------------------------------------------------------------- 12. SKILL.md

def section(md, prefix):
    lines = md.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith(prefix))
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    end = next((j for j in range(start + 1, len(lines)) if re.match(r"^#{1,%d} " % level, lines[j])), len(lines))
    return "\n".join(lines[start:end])


class SkillDocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SKILL_MD, encoding="utf-8") as f:
            cls.md = f.read()

    def test_step2_passes_since(self):
        self.assertIn("--since", section(self.md, "### Step 2 "))

    def test_recent_without_period_asks_first(self):
        paragraphs = re.split(r"\n\s*\n", self.md)
        hits = [p for p in paragraphs if re.search(r"\b(recent|latest)\b", p, re.I)
                and re.search(r"\bask", p, re.I) and re.search(r"--since|\bcut\b", p, re.I)]
        self.assertTrue(hits, "no paragraph says to ask about a cut when the user wants recent or latest work")

    def test_verdict_table_has_cut_row(self):
        self.assertRegex(self.md, r"(?m)^\|\s*`?CUT`?\s*\|")

    def test_step6_states_the_period_under_the_title(self):
        step6 = section(self.md, "### Step 6")
        self.assertIn("--since", step6)
        self.assertRegex(step6, r"(?i)title")
        self.assertTrue(any("--since" in p and re.search(r"(?i)title", p) for p in re.split(r"\n\s*\n", step6)),
                        "Step 6 has no paragraph tying --since to the report title")


if __name__ == "__main__":
    unittest.main()
