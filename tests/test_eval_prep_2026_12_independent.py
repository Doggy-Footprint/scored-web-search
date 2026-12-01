"""Independent tests for the 2026-12 eval prep changes in policy-eval/.

Written from the task specification, not from the implementation. Under test:

1. make_cases.py: the 33 cases are the 20 pilot questions (ordinals 1, 2, 3, 6 of each mode), then od9, then the
   out-of-sample E2 questions na4 na5 na7 na8 na9 na10 co4 co5 co7 co8 co9 co10. `--list` prints them in that
   order; the checked-in policy-eval/arms/<id>/case.yaml exist for exactly these ids and share one template.
2. arms.score_output: `lookups_failed_by` from srcscore's `srcscore: failed lookups: <host> <reason> x<n>, ...`
   stderr line (format of srcscore_core/cli.py); `lookups_failed` unchanged.
3. arms.keyword_rounds / closing_lines: the report's last `Keywords:` line (SKILL.md Step 6) as
   [{round, keywords}]; None without one.
4. arms.analyze_arm: `keyword_rounds`, `trace_rounds`, `lookups_failed_by` (summed over the arm's score runs).
5. arms.cmd_ingest: a URL the blind judge listed under `unreachable` is handled, like a `judged` one, and stays
   out of runs/<id>.union.todo.json.

No network, nothing written into the repo: make_cases.py runs from a temp mirror, arms.RUNS points at a temp dir,
arms.case_list and arms.score_all are stubbed for ingest.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import _pathsetup  # noqa: F401  (sys.path bootstrap for scripts/)

ROOT = _pathsetup.ROOT
POLICY_EVAL = os.path.join(ROOT, "policy-eval")
if POLICY_EVAL not in sys.path:
    sys.path.insert(0, POLICY_EVAL)

import arms  # noqa: E402

MAKE_CASES = os.path.join(POLICY_EVAL, "make_cases.py")
QUESTIONS = os.path.join(POLICY_EVAL, "questions.json")
MODES = ("academic", "non-academic", "community-opinion", "news", "official-docs")
EXTRA_IDS = ["od9", "na4", "na5", "na7", "na8", "na9", "na10", "co4", "co5", "co7", "co8", "co9", "co10"]


def load_questions():
    with open(QUESTIONS) as fh:
        return json.load(fh)


def pilot_ids(doc):
    return [b["questions"][n - 1]["id"] for b in doc["modes"].values() for n in (1, 2, 3, 6)]


def question_index(doc):
    return {q["id"]: (mode, q) for mode, b in doc["modes"].items() for q in b["questions"]}


# =========================================================================== 1. make_cases

class TestListFlag(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.doc = load_questions()
        proc = subprocess.run([sys.executable, MAKE_CASES, "--list"], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        cls.items = json.loads(proc.stdout)
        cls.ids = [it["id"] for it in cls.items]

    def test_exact_id_set(self):
        self.assertEqual(len(self.ids), 33)
        self.assertEqual(len(set(self.ids)), 33, "no duplicates")
        self.assertEqual(set(self.ids), set(pilot_ids(self.doc)) | set(EXTRA_IDS))

    def test_pilot_first(self):
        self.assertEqual(set(self.ids[:20]), set(pilot_ids(self.doc)))

    def test_pilot_order_follows_questions_json(self):
        self.assertEqual(self.ids[:20], pilot_ids(self.doc))

    def test_extras_in_questions_json_order(self):
        # Extras follow questions.json's mode order, like the pilot block; the run does not depend on it.
        self.assertEqual(self.ids[20:], EXTRA_IDS[1:] + EXTRA_IDS[:1])

    def test_item_fields_match_questions(self):
        idx = question_index(self.doc)
        for it in self.items:
            with self.subTest(id=it["id"]):
                self.assertEqual(sorted(it), ["expansion", "field", "id", "mode", "q"])
                mode, q = idx[it["id"]]
                self.assertEqual(it["mode"], mode)
                self.assertEqual(it["field"], q["field"])
                self.assertEqual(it["q"], q["q"])
                self.assertIs(it["expansion"], bool(q.get("expansion")))

    def test_extra_modes(self):
        modes = {it["id"]: it["mode"] for it in self.items}
        self.assertEqual(modes["od9"], "official-docs")
        for cid in EXTRA_IDS[1:7]:
            self.assertEqual(modes[cid], "non-academic", cid)
        for cid in EXTRA_IDS[7:]:
            self.assertEqual(modes[cid], "community-opinion", cid)

    def test_case_list_matches(self):
        self.assertEqual(set(arms.case_list()), set(pilot_ids(self.doc)) | set(EXTRA_IDS))


def case_yaml(cid, mode, field, q):
    """The one template every case shares (spec: model claude-sonnet-5-5, the same prompt pattern)."""
    return [
        'schema_version: "1.1"',
        "name: %s" % cid,
        "runs: 1",
        "model: claude-sonnet-5-5",
        "Research this question with scored web search, mode %s, field %s, and write a short sourced report: %s"
        % (mode, field, q),
    ]


class TestGeneratedAndCheckedInCases(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.doc = load_questions()
        cls.want = set(pilot_ids(cls.doc)) | set(EXTRA_IDS)
        cls.tmp = tempfile.mkdtemp(prefix="eval-prep-cases-")
        pe = os.path.join(cls.tmp, "policy-eval")
        os.makedirs(pe)
        shutil.copyfile(MAKE_CASES, os.path.join(pe, "make_cases.py"))
        shutil.copyfile(QUESTIONS, os.path.join(pe, "questions.json"))
        cls.proc = subprocess.run([sys.executable, "make_cases.py"], cwd=pe, capture_output=True, text=True)
        cls.gen = os.path.join(pe, "arms")
        cls.repo = os.path.join(POLICY_EVAL, "arms")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def read(self, base, cid):
        with open(os.path.join(base, cid, "case.yaml")) as fh:
            return fh.read()

    def test_generated_ids(self):
        self.assertEqual(self.proc.returncode, 0, self.proc.stderr)
        self.assertEqual(set(os.listdir(self.gen)), self.want)

    def test_checked_in_ids(self):
        have = {d for d in os.listdir(self.repo) if os.path.isfile(os.path.join(self.repo, d, "case.yaml"))}
        self.assertEqual(have, self.want)

    def test_one_template(self):
        idx = question_index(self.doc)
        for base in (self.gen, self.repo):
            for cid in sorted(self.want):
                mode, q = idx[cid]
                with self.subTest(where=base, case=cid):
                    y = self.read(base, cid)
                    lines = [l.strip() for l in y.splitlines()]
                    for want in case_yaml(cid, mode, q["field"], q["q"]):
                        self.assertIn(want, lines)
                    self.assertNotIn("claude-opus", y)

    def test_template_identical_modulo_question(self):
        """Blank out the per-case values: every case.yaml then reads the same."""
        idx = question_index(self.doc)
        shapes = set()
        for cid in sorted(self.want):
            mode, q = idx[cid]
            y = self.read(self.repo, cid)
            y = y.replace("name: %s\n" % cid, "name: ID\n")
            y = y.replace(q["q"], "QUESTION").replace("mode %s, " % mode, "mode MODE, ") \
                 .replace("field %s, " % q["field"], "field FIELD, ")
            shapes.add(y)
        self.assertEqual(len(shapes), 1, "case.yaml files differ beyond id/mode/field/question")


# =========================================================================== 2. score_output

def failed_lookups_line(failures):
    """srcscore_core/cli.py's stderr line, built the same way: sorted by count desc, then (host, reason)."""
    return "srcscore: failed lookups: " + ", ".join(
        "%s %s x%d" % (host, reason, n) for (host, reason), n in
        sorted(failures.items(), key=lambda kv: (-kv[1], kv[0])))


def soft_fail_output(failed, total, failures, table="-- 0 sources | PRIMARY 0"):
    """The soft-failure stderr shape (fewer than half the lookups failed), after the compact table."""
    msg = "srcscore: %d of %d external lookups could not be reached" % (failed, total)
    return ("%s\n%s; rows scored without their signals are flagged `lookup-failed`, and a doi.org link that could "
            "not be resolved keeps its doi.org address.\n%s" % (table, msg, failed_lookups_line(failures)))


def hard_fail_output(failed, total, failures):
    """The exit-4 shape (at least half the lookups failed) as a Bash error result."""
    msg = "srcscore: %d of %d external lookups could not be reached" % (failed, total)
    return ("Exit code 4\n%s.\nScores would rest on the domain tier alone and mislead. Allow network access to "
            "api.semanticscholar.org, api.crossref.org, then run again.\n%s" % (msg, failed_lookups_line(failures)))


class TestScoreOutputLookupsBy(unittest.TestCase):

    def test_absent_line_is_empty_list(self):
        out = arms.score_output("-- 0 sources | PRIMARY 0\n", False)
        self.assertEqual(out["lookups_failed_by"], [])
        self.assertIsNone(out["lookups_failed"])

    def test_parsed_in_line_order(self):
        failures = {("api.semanticscholar.org", "http-429"): 5, ("api.crossref.org", "timeout"): 1,
                    ("export.arxiv.org", "cut-off"): 2}
        out = arms.score_output(soft_fail_output(8, 20, failures), False)
        self.assertEqual(out["lookups_failed_by"], [
            {"host": "api.semanticscholar.org", "reason": "http-429", "n": 5},
            {"host": "export.arxiv.org", "reason": "cut-off", "n": 2},
            {"host": "api.crossref.org", "reason": "timeout", "n": 1},
        ])
        self.assertEqual(out["lookups_failed"], [8, 20])

    def test_n_is_int(self):
        out = arms.score_output(soft_fail_output(1, 9, {("api.crossref.org", "bad-json"): 1}), False)
        self.assertIsInstance(out["lookups_failed_by"][0]["n"], int)

    def test_single_item(self):
        out = arms.score_output(soft_fail_output(1, 9, {("api.crossref.org", "unreachable"): 1}), False)
        self.assertEqual(out["lookups_failed_by"], [{"host": "api.crossref.org", "reason": "unreachable", "n": 1}])

    def test_same_host_two_reasons(self):
        failures = {("api.semanticscholar.org", "http-429"): 3, ("api.semanticscholar.org", "timeout"): 3}
        out = arms.score_output(soft_fail_output(6, 20, failures), False)
        # equal counts fall back to (host, reason) order: http-429 before timeout
        self.assertEqual(out["lookups_failed_by"], [
            {"host": "api.semanticscholar.org", "reason": "http-429", "n": 3},
            {"host": "api.semanticscholar.org", "reason": "timeout", "n": 3},
        ])

    def test_hard_failure_exit_4(self):
        failures = {("api.semanticscholar.org", "unreachable"): 10, ("api.crossref.org", "unreachable"): 4}
        out = arms.score_output(hard_fail_output(14, 14, failures), True)
        self.assertEqual(out["exit"], 4)
        self.assertEqual(out["lookups_failed"], [14, 14])
        self.assertEqual(out["lookups_failed_by"], [
            {"host": "api.semanticscholar.org", "reason": "unreachable", "n": 10},
            {"host": "api.crossref.org", "reason": "unreachable", "n": 4},
        ])

    def test_other_keys_unchanged(self):
        out = arms.score_output(soft_fail_output(1, 9, {("api.crossref.org", "timeout"): 1}), False)
        for k in ("exit", "rows", "counts", "lookups_failed", "lookups_failed_by", "chars"):
            self.assertIn(k, out)


# =========================================================================== 3. keyword_rounds / closing_lines

class TestKeywordRounds(unittest.TestCase):

    def test_two_rounds(self):
        self.assertEqual(arms.keyword_rounds("1: q1, q2 / re-search: q3"),
                         [{"round": "1", "keywords": ["q1", "q2"]}, {"round": "re-search", "keywords": ["q3"]}])

    def test_label_kept_as_written(self):
        got = arms.keyword_rounds("Round 2 (Trace):  a b  ")
        self.assertEqual(got, [{"round": "Round 2 (Trace)", "keywords": ["a b"]}])

    def test_part_without_colon(self):
        self.assertEqual(arms.keyword_rounds("q1, q2"), [{"round": "", "keywords": ["q1", "q2"]}])
        self.assertEqual(arms.keyword_rounds("1: a / b, c"),
                         [{"round": "1", "keywords": ["a"]}, {"round": "", "keywords": ["b", "c"]}])

    def test_empty_keywords_dropped(self):
        self.assertEqual(arms.keyword_rounds("1: a, , b,  "), [{"round": "1", "keywords": ["a", "b"]}])

    def test_slash_inside_keyword(self):
        self.assertEqual(arms.keyword_rounds("1: CI/CD pipelines, a/b testing"),
                         [{"round": "1", "keywords": ["CI/CD pipelines", "a/b testing"]}])

    def test_colon_inside_keyword(self):
        self.assertEqual(arms.keyword_rounds("follow-up: site:example.com foo"),
                         [{"round": "follow-up", "keywords": ["site:example.com foo"]}])


SUMMARY = "5 sources collected → 3 passed → 1 judged-out → 2 read"


class TestClosingLinesKeywords(unittest.TestCase):

    def kr(self, report):
        return arms.closing_lines(report)["keyword_rounds"]

    def test_absent_is_none(self):
        self.assertIsNone(self.kr("Body.\n%s\nDegraded: none" % SUMMARY))

    def test_plain(self):
        r = "Body.\n%s\nDegraded: none\nKeywords: 1: q1, q2 / trace: q3" % SUMMARY
        self.assertEqual(self.kr(r), [{"round": "1", "keywords": ["q1", "q2"]},
                                      {"round": "trace", "keywords": ["q3"]}])

    def test_markdown_markers(self):
        want = [{"round": "1", "keywords": ["a", "b"]}, {"round": "re-search", "keywords": ["c"]}]
        for line in ("**Keywords:** 1: a, b / re-search: c",
                     "**Keywords: 1: a, b / re-search: c**",
                     "`Keywords: 1: a, b / re-search: c`",
                     "- Keywords: 1: a, b / re-search: c",
                     "> Keywords: 1: a, b / re-search: c",
                     "_Keywords:_ 1: a, b / re-search: c",
                     "  Keywords:   1: a, b / re-search: c  "):
            with self.subTest(line=line):
                self.assertEqual(self.kr("Body.\n%s\n%s" % (SUMMARY, line)), want)

    def test_last_line_wins(self):
        r = "Keywords: 1: early\nBody.\n%s\nKeywords: 1: late / trace: later" % SUMMARY
        self.assertEqual(self.kr(r), [{"round": "1", "keywords": ["late"]},
                                      {"round": "trace", "keywords": ["later"]}])

    def test_not_mid_line(self):
        self.assertIsNone(self.kr("We searched these Keywords: x, y in the body.\n%s" % SUMMARY))

    def test_other_closing_fields_untouched(self):
        out = arms.closing_lines("Body.\n%s\nDegraded: none\nKeywords: 1: a" % SUMMARY)
        self.assertEqual(out["summary"], {"collected": 5, "passed": 3, "judged_out": 1, "read": 2})
        self.assertIs(out["degraded"]["none"], True)


# =========================================================================== 4. analyze_arm

def a_msg(mid, parent, content):
    return {"type": "assistant", "parent_tool_use_id": parent,
            "message": {"id": mid, "model": "claude-sonnet-5-5", "content": content,
                        "usage": {"input_tokens": 1, "output_tokens": 1}}}


def tool_use(tid, name, inp):
    return {"type": "tool_use", "id": tid, "name": name, "input": inp}


def result_msg(parent, tid, content, is_error=False):
    return {"type": "user", "parent_tool_use_id": parent,
            "message": {"content": [{"type": "tool_result", "tool_use_id": tid, "content": content,
                                     "is_error": is_error}]}}


SCORE_CMD = "python3 skills/scored-web-search/scripts/srcscore.py --mode academic --field ai --in urls.json"


def write_trace(path, lines):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        for d in lines:
            fh.write(json.dumps(d) + "\n")
    return path


class TestAnalyzeArmNewFields(unittest.TestCase):
    """Synthetic traces through arms.extract, then analyze_arm."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eval-prep-analyze-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def analyze(self, lines, report):
        lines = [{"type": "system", "subtype": "init", "session_id": "s-none"}] + lines + [
            {"type": "result", "result": report, "total_cost_usd": 0.0, "modelUsage": {}}]
        ev = arms.extract(write_trace(os.path.join(self.tmp, "trace", "trace.jsonl"), lines))
        return ev, arms.analyze_arm(ev, {}, {}, {"id": "t1", "mode": "academic", "field": "ai"})

    def score_lines(self):
        """Three score runs: main soft failure, main exit 4, a subagent's soft failure."""
        return [
            a_msg("m1", None, [tool_use("b1", "Bash", {"command": SCORE_CMD})]),
            result_msg(None, "b1", soft_fail_output(4, 20, {("api.semanticscholar.org", "http-429"): 3,
                                                            ("api.crossref.org", "timeout"): 1})),
            a_msg("m2", None, [tool_use("b2", "Bash", {"command": SCORE_CMD})]),
            result_msg(None, "b2", hard_fail_output(10, 10, {("api.semanticscholar.org", "http-429"): 7,
                                                             ("export.arxiv.org", "unreachable"): 3}),
                       is_error=True),
            {"type": "system", "subtype": "task_started", "tool_use_id": "ag1", "subagent_type": "general-purpose",
             "description": "score"},
            a_msg("m3", None, [tool_use("ag1", "Agent", {"subagent_type": "general-purpose", "prompt": "score"})]),
            a_msg("s1", "ag1", [tool_use("b3", "Bash", {"command": SCORE_CMD})]),
            result_msg("ag1", "b3", soft_fail_output(2, 20, {("api.crossref.org", "timeout"): 2})),
            result_msg(None, "ag1", "done"),
        ]

    def test_lookups_failed_by_summed(self):
        ev, out = self.analyze(self.score_lines(), "Report.\n%s\nDegraded: none" % SUMMARY)
        self.assertEqual(len(ev["score_runs"]), 3, ev["score_runs"])
        self.assertEqual(sorted(r["role"] for r in ev["score_runs"]), ["general-purpose", "main", "main"])
        self.assertEqual(out["lookups_failed_by"], {"api.semanticscholar.org http-429": 10,
                                                    "api.crossref.org timeout": 3,
                                                    "export.arxiv.org unreachable": 3})

    def test_lookups_failed_by_empty(self):
        lines = [a_msg("m1", None, [tool_use("b1", "Bash", {"command": SCORE_CMD})]),
                 result_msg(None, "b1", "-- 0 sources | PRIMARY 0")]
        _, out = self.analyze(lines, "Report.")
        self.assertEqual(out["lookups_failed_by"], {})
        _, out = self.analyze([], "Report.")
        self.assertEqual(out["lookups_failed_by"], {})

    def test_keyword_and_trace_rounds(self):
        report = ("Report.\n%s\nDegraded: none\n**Keywords:** 1: a, b / re-search: c / Trace: d / "
                  "follow-up: e / trace 2: f" % SUMMARY)
        _, out = self.analyze([], report)
        self.assertEqual(out["keyword_rounds"], [
            {"round": "1", "keywords": ["a", "b"]}, {"round": "re-search", "keywords": ["c"]},
            {"round": "Trace", "keywords": ["d"]}, {"round": "follow-up", "keywords": ["e"]},
            {"round": "trace 2", "keywords": ["f"]}])
        self.assertEqual(out["trace_rounds"], 2)

    def test_no_trace_round(self):
        _, out = self.analyze([], "Report.\nKeywords: 1: a / re-search: b")
        self.assertEqual(out["trace_rounds"], 0)

    def test_no_keywords_line(self):
        _, out = self.analyze([], "Report.\n%s\nDegraded: none" % SUMMARY)
        self.assertIsNone(out["keyword_rounds"])
        self.assertEqual(out["trace_rounds"], 0)

    def test_ev_without_closing(self):
        """An events file without `closing` (older ingest) still analyses."""
        ev, _ = self.analyze([], "Report.")
        ev.pop("closing")
        out = arms.analyze_arm(ev, {}, {}, {"id": "t1", "mode": "academic", "field": "ai"})
        self.assertIsNone(out["keyword_rounds"])
        self.assertEqual(out["trace_rounds"], 0)


# =========================================================================== 5. cmd_ingest unreachable

U_JUDGED = "https://judged.example.org/page"
U_UNREACH = "https://unreachable.example.org/page"
U_UNREACH_SPELLING = "https://www.Unreachable.example.org/page/?utm_source=x"
U_ARXIV_ABS = "https://arxiv.org/abs/2401.01234"
U_ARXIV_PDF = "https://arxiv.org/pdf/2401.01234v2"
U_NEW = "https://new.example.org/page"
U_NEW2 = "https://other.example.org/listed"


class TestIngestUnreachable(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="eval-prep-ingest-")
        self._saved = (arms.RUNS, arms.case_list, arms.score_all)
        arms.RUNS = type(arms.RUNS)(os.path.join(self.tmp, "runs"))
        os.makedirs(str(arms.RUNS))
        arms.case_list = lambda: {"zz7": {"id": "zz7", "mode": "academic", "field": "ai"}}

        def no_scoring(*a, **k):
            raise AssertionError("no doi.org link was labelled, so nothing should be scored")
        arms.score_all = no_scoring
        links = [{"title": "T%d" % i, "url": u}
                 for i, u in enumerate((U_JUDGED, U_UNREACH_SPELLING, U_ARXIV_PDF, U_NEW, U_NEW2))]
        trace = write_trace(os.path.join(self.tmp, "sbx", "trace", "trace.jsonl"), [
            {"type": "system", "subtype": "init", "session_id": "s-none"},
            a_msg("m1", None, [tool_use("ws1", "WebSearch", {"query": "q"})]),
            result_msg(None, "ws1", "Links: " + json.dumps(links) + "\n\nsummary text"),
            {"type": "result", "result": "report", "total_cost_usd": 0.0, "modelUsage": {}},
        ])
        self.result_path = os.path.join(self.tmp, "result.json")
        with open(self.result_path, "w") as fh:
            json.dump({"cases": [{"name": "zz7", "arms": {"with": [{"tracePath": trace}]}}]}, fh)

    def tearDown(self):
        arms.RUNS, arms.case_list, arms.score_all = self._saved
        shutil.rmtree(self.tmp, ignore_errors=True)

    def judge(self, doc):
        with open(os.path.join(str(arms.RUNS), "zz7.judge.json"), "w") as fh:
            json.dump(doc, fh)

    def todo(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            arms.cmd_ingest(self.result_path)
        with open(os.path.join(str(arms.RUNS), "zz7.union.todo.json")) as fh:
            return {arms.norm(i["url"]) for i in json.load(fh)}

    def test_runs_dir_is_temp(self):
        self.assertTrue(str(arms.RUNS).startswith(self.tmp))

    def test_baseline_without_judge_file(self):
        self.assertEqual(self.todo(), {arms.norm(u) for u in (U_JUDGED, U_UNREACH_SPELLING, U_ARXIV_PDF,
                                                              U_NEW, U_NEW2)})

    def test_unreachable_left_out(self):
        self.judge({"id": "zz7", "judged": [{"url": U_JUDGED, "judgment": "useful"}],
                    "unreachable": [{"url": U_UNREACH, "reason": "http-403"}]})
        got = self.todo()
        self.assertNotIn(arms.norm(U_UNREACH), got)
        self.assertNotIn(arms.norm(U_JUDGED), got)
        self.assertEqual(got, {arms.norm(u) for u in (U_ARXIV_PDF, U_NEW, U_NEW2)})

    def test_unreachable_only_file(self):
        self.judge({"id": "zz7", "unreachable": [{"url": U_UNREACH, "reason": "timeout"},
                                                 {"url": U_NEW2, "reason": "http-404"}]})
        self.assertEqual(self.todo(), {arms.norm(u) for u in (U_JUDGED, U_ARXIV_PDF, U_NEW)})

    def test_unreachable_paper_copy_like_judged(self):
        """A judged arXiv abs page covers its pdf copy; an unreachable one must too ('exactly like judged')."""
        self.judge({"id": "zz7", "judged": [{"url": U_ARXIV_ABS, "judgment": "useful"}]})
        self.assertNotIn(arms.norm(U_ARXIV_PDF), self.todo())
        self.judge({"id": "zz7", "judged": [], "unreachable": [{"url": U_ARXIV_ABS, "reason": "timeout"}]})
        self.assertNotIn(arms.norm(U_ARXIV_PDF), self.todo())

    def test_empty_unreachable_changes_nothing(self):
        self.judge({"id": "zz7", "judged": [{"url": U_JUDGED, "judgment": "junk"}], "unreachable": []})
        self.assertEqual(self.todo(), {arms.norm(u) for u in (U_UNREACH_SPELLING, U_ARXIV_PDF, U_NEW, U_NEW2)})


if __name__ == "__main__":
    unittest.main()
