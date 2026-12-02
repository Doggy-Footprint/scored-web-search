"""argparse wiring + main() for the srcscore CLI."""

from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from datetime import date, datetime, timezone

from .fetchers import CACHE_DIR, FAILURES, LOOKUP_HOSTS, STATS, Cache
from .io_format import parse_input, render_compact, render_md, render_table
from .policy import PolicyError, apply_mode, load_policy, validate_policy
from .scoring import merge_same_paper, score_many
from .util import norm_host

__all__ = ["main"]

VERSION = "2.0.0"

MODES = ("academic", "non-academic", "community-opinion", "news", "official-docs")


def _domain_map(specs, flag, value):
    """{host: value} from `DOMAIN=VALUE` arguments, or None after reporting a malformed one.
    The host is normalised the way scored URLs are, so `www.` or a scheme still matches."""
    out = {}
    for spec in specs:
        dom, sep, val = spec.partition("=")
        host = norm_host(dom.strip())
        if not sep or not host or not val.strip():
            print("srcscore: %s expects DOMAIN=%s, got %r" % (flag, value, spec), file=sys.stderr)
            return None
        out[host] = val.strip()
    return out


_RELATIVE_RE = re.compile(r"^([1-9]\d*)([ym])$")
_ABSOLUTE_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")


def _since_date(spec: str, today: date):
    """First day a --since cut keeps, or None for a spec that is malformed or in the future.
    `3y` / `18m` count calendar years or months back from `today`, clamped to the month's end."""
    spec = spec.strip().lower()
    m = _RELATIVE_RE.match(spec)
    if m:
        months = today.year * 12 + today.month - 1 - int(m.group(1)) * (12 if m.group(2) == "y" else 1)
        y, mo = divmod(months, 12)
        if y < 1:
            return None
        return date(y, mo + 1, min(today.day, calendar.monthrange(y, mo + 1)[1]))
    m = _ABSOLUTE_RE.match(spec)
    if not m:
        return None
    try:
        d = date(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1))
    except ValueError:
        return None
    return d if d <= today else None


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Deterministic source credibility scorer (zero LLM tokens).")
    ap.add_argument("--in", dest="infiles", action="append", default=[],
                    help="input file (repeatable, records are concatenated; default: stdin)")
    ap.add_argument("-u", "--url", action="append", default=[],
                    help="score this URL (repeatable)")
    ap.add_argument("--format", choices=["table", "compact", "json", "md", "urls"], default="table",
                    help="compact: PRIMARY/SUPPORT rows and a count per verdict")
    ap.add_argument("--full-out", default=None, metavar="PATH",
                    help="also write the full table to PATH (for --format compact)")
    ap.add_argument("--min", type=float, default=None, help="drop anything below this score")
    ap.add_argument("--top", type=int, default=None, help="keep only the top N")
    ap.add_argument("--field", default=None,
                    help="research field, sets the citation half-life (see policy.json)")
    ap.add_argument("--no-net", action="store_true",
                    help="offline testing only: no citation, star or HN lookups, so the scores "
                         "are not what a research run should act on")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--policy", default=None, help="path to policy.json")
    ap.add_argument("--mode", choices=MODES, default="academic",
                    help="scoring profile, loaded from scripts/modes/<mode>.json "
                         "and merged onto --policy (default: academic)")
    ap.add_argument("--doc-version", action="append", default=[], metavar="DOMAIN=VERSION",
                    help="the documentation version you are on, e.g. nextjs.org=14 "
                         "(repeatable). Any other version of that domain's docs is "
                         "penalised as the wrong manual, except a release under the pinned "
                         "one (=14 accepts /14.2/); pages with no version in the "
                         "path are left alone. Without this, only a bare major-version "
                         "path (/docs/13/) is read as superseded.")
    ap.add_argument("--doc-variant", action="append", default=[], metavar="DOMAIN=VARIANT",
                    help="the docs variant the question is about, e.g. nextjs.org=app "
                         "(repeatable; variants are listed in policy.json doc_variants). "
                         "Pages under another variant of that domain are penalised.")
    ap.add_argument("--official-domain", action="append", default=[], metavar="DOMAIN",
                    help="official-docs only: the product's own docs host, e.g. biomejs.dev "
                         "(repeatable). An unregistered host (and its subdomains) is scored "
                         "at the mode's official_domain tier and flagged; registered hosts "
                         "keep their tier.")
    ap.add_argument("--since", default=None, metavar="DATE|Ny|Nm",
                    help="academic only: score sources dated before this as CUT, e.g. 2020, "
                         "2020-06, 2020-06-15, 3y, 18m (calendar years or months back from today, "
                         "UTC). A date known only to the year or month is cut once all of it is "
                         "past; a source with no known date is kept.")
    ap.add_argument("--modes-dir", default=None, help="override scripts/modes/ location")
    ap.add_argument("--version", action="version", version=VERSION)
    a = ap.parse_args(argv)

    try:
        policy = load_policy(a.policy)
        policy = apply_mode(policy, a.mode, a.modes_dir)
        validate_policy(policy, "merged policy (%s + --mode %s)" % (a.policy or "policy.json",
                                                                      a.mode))
    except PolicyError as e:
        print("srcscore: %s" % e, file=sys.stderr)
        return 3

    doc_versions = _domain_map(a.doc_version, "--doc-version", "VERSION")
    doc_variant = _domain_map(a.doc_variant, "--doc-variant", "VARIANT")
    if doc_versions is None or doc_variant is None:
        return 2
    official = [norm_host(d.strip()) for d in a.official_domain]
    if official:
        if not all(official):
            print("srcscore: --official-domain expects a domain", file=sys.stderr)
            return 2
        if not policy.get("official_domain"):
            print("srcscore: --official-domain is not available in --mode %s" % a.mode,
                  file=sys.stderr)
            return 2
    since = None
    if a.since is not None:
        if a.mode != "academic":
            print("srcscore: --since is not available in --mode %s" % a.mode, file=sys.stderr)
            return 2
        since = _since_date(a.since, datetime.now(timezone.utc).date())
        if since is None:
            print("srcscore: --since expects a past YYYY, YYYY-MM, YYYY-MM-DD or a count of "
                  "years or months such as 3y or 18m, got %r" % a.since, file=sys.stderr)
            return 2
    overrides = {k: v for k, v in (
        ("doc_versions", doc_versions),
        ("doc_variant", {d: v.lower() for d, v in doc_variant.items()}),
        ("official_domains", official),
        ("since", since and since.isoformat())) if v}
    if overrides:
        policy = dict(policy, **overrides)
        try:
            validate_policy(policy, "merged policy + %s" % ", ".join(sorted(overrides)))
        except PolicyError as e:
            print("srcscore: %s" % e, file=sys.stderr)
            return 3

    field = a.field or policy["defaults"]["field"]
    if field not in policy["field_halflife_years"]:
        print("srcscore: unknown --field %r (known: %s)"
              % (field, ", ".join(sorted(policy["field_halflife_years"]))), file=sys.stderr)
        return 2

    items = [{"url": u, "title": ""} for u in a.url]
    if not items:
        for infile in a.infiles or ["-"]:
            try:
                raw = sys.stdin.read() if infile == "-" else open(infile, encoding="utf-8").read()
            except OSError as e:
                print("srcscore: cannot read input: %s" % e, file=sys.stderr)
                return 2
            try:
                items += parse_input(raw)
            except ValueError as e:
                print("srcscore: %s: not valid JSON: %s" % ("stdin" if infile == "-" else infile, e),
                      file=sys.stderr)
                return 2
    if not items:
        print("srcscore: no URLs in input", file=sys.stderr)
        return 2

    cache = Cache(CACHE_DIR, float(policy["defaults"].get("cache_ttl_days", 14)))
    workers = a.workers or int(policy["defaults"].get("workers", 8))
    FAILURES.clear()
    STATS.update(lookups=0, failed=0)
    rows = merge_same_paper(score_many(items, policy, cache, field, not a.no_net, workers))
    cache.flush()

    # A blocked or offline API would otherwise degrade every academic source to
    # its bare domain tier without saying so. Fail loudly instead.
    if STATS["failed"]:
        msg = ("srcscore: %d of %d external lookups could not be reached"
               % (STATS["failed"], STATS["lookups"]))
        by = "srcscore: failed lookups: " + ", ".join(
            "%s %s x%d" % (host, reason, n) for (host, reason), n in
            sorted(FAILURES.items(), key=lambda kv: (-kv[1], kv[0])))
        if STATS["failed"] * 2 >= STATS["lookups"]:
            throttled = {host: n for (host, reason), n in FAILURES.items() if reason == "http-429"}
            if sum(throttled.values()) * 2 >= STATS["failed"]:
                advice = ("The lookup APIs rate-limited the scorer (%s). Wait about a minute, then run the "
                          "same command again; lookups that succeeded are cached. Only if it keeps failing, "
                          "allow network access to %s, then run again." % (", ".join("%s x%d" % kv for kv in sorted(
                              throttled.items(), key=lambda kv: (-kv[1], kv[0]))), ", ".join(LOOKUP_HOSTS)))
            else:
                advice = ("Scores would rest on the domain tier alone and mislead. Allow network access "
                          "to %s, then run again." % ", ".join(LOOKUP_HOSTS))
            print("%s.\n%s\n%s" % (msg, advice, by), file=sys.stderr)
            return 4
        print("%s; rows scored without their signals are flagged `lookup-failed`, and a doi.org "
              "link that could not be resolved keeps its doi.org address.\n%s" % (msg, by), file=sys.stderr)

    rows.sort(key=lambda r: -r["score"])
    if a.min is not None:
        rows = [r for r in rows if r["score"] >= a.min]
    if a.top:
        rows = rows[: a.top]

    if a.full_out:
        try:
            with open(a.full_out, "w", encoding="utf-8") as f:
                f.write(render_table(rows) + "\n")
        except OSError as e:
            print("srcscore: cannot write --full-out: %s" % e, file=sys.stderr)
            return 2

    if a.format == "json":
        print(json.dumps(rows, ensure_ascii=False, indent=1))
    elif a.format == "md":
        print(render_md(rows))
    elif a.format == "compact":
        print(render_compact(rows))
    elif a.format == "urls":
        for r in rows:
            print(r["fetch_url"])
    else:
        print(render_table(rows))
    return 0
