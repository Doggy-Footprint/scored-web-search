"""Scoring - every number below comes out of the merged policy dict."""

from __future__ import annotations

import math
import re
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .fetchers import FETCH_FAILED, arxiv_lookup, doi_target, github_repo, hn_item, hn_points, \
    openalex_by_doi, openalex_by_pmid
from .identifiers import arxiv_id_age_years, arxiv_id_month, extract_hn_item_id, extract_ids, fetch_url, \
    extract_person_handle, paper_key
from .io_format import CUT
from .policy import blocked_name, signal_enabled, tier_base, verdict_for
from .util import date_age_years, date_last_day, now_year_frac, host_matches, host_path, human, norm_host, \
    wildcard_regex

__all__ = [
    "match_tier", "citation_points", "recency_points", "engagement_points",
    "engagement_floor_points", "path_penalty", "regex_path_penalty", "version_penalty",
    "variant_penalty",
    "trusted_person_points", "official_claim", "score_one", "score_many", "merge_same_paper",
]


def match_tier(url: str, policy: dict):
    """Return (tier_name, matched_pattern). Longer patterns win, length
    counted without `*`, and a literal pattern wins a tie with a wildcard one;
    a `host/path` pattern always beats a host-only one. `*.x.com` therefore
    beats `x.com`, which is the only way it can take effect: every host it
    matches is a subdomain of x.com."""
    hp = host_path(url).lower()
    host = norm_host(url)
    best = None  # ((specificity, is_literal), tier_name, pattern)
    for tier_name, patterns in policy["domains"].items():
        for pat in patterns:
            p = str(pat).lower()
            if "*" in p:
                rx = wildcard_regex(p)
                hit = rx.search(hp) if "/" in p else rx.match(host)
            elif "/" in p:
                hit = hp.startswith(p) or ("/" + p) in ("/" + hp)
            else:
                hit = host_matches(host, p)
            if not hit:
                continue
            spec = len(p.replace("*", "")) + (100 if "/" in p else 0)
            cand = ((spec, "*" not in p), tier_name, pat)
            if best is None or cand[0] > best[0]:
                best = cand
    if best is None:
        return str(policy["defaults"]["unregistered_tier"]), None
    return best[1], best[2]


def official_claim(policy: dict, url: str, matched):
    """(tier, flag) when the caller named this unregistered host as the product's
    own docs with --official-domain; None otherwise. A registered host keeps the
    tier the policy gave it, so the claim can only fill a gap, never overrule."""
    cfg = policy.get("official_domain")
    claimed = policy.get("official_domains")
    if matched is not None or not cfg or not claimed:
        return None
    host = norm_host(url)
    if any(host_matches(host, d.lower()) for d in claimed):
        return str(cfg["tier"]), cfg["flag"]
    return None


# Velocity of a paper whose age is unknown is read at this age. Only velocity uses it;
# the age-gated flags (uncited, unvetted) do not fire on an unknown age.
UNKNOWN_AGE_YEARS = 3.0


def citation_points(policy: dict, citations: int, age):
    """(cumulative points, velocity points); `age` is None when unknown."""
    cfg = policy["citations"]
    c = max(0, int(citations or 0))
    cum = cfg["cumulative"]
    vel = cfg["velocity"]
    a = max(float(vel["min_age_years"]), UNKNOWN_AGE_YEARS if age is None else age)
    cum_pts = min(float(cum["cap"]), float(cum["coefficient"]) * math.log10(1 + c))
    vel_pts = min(float(vel["cap"]), float(vel["coefficient"]) * math.log10(1 + c / a))
    return cum_pts, vel_pts


def recency_points(policy: dict, age: float, field: str, citations: int) -> float:
    if not signal_enabled(policy, "recency_decay"):
        return 0.0
    cfg = policy["recency"]
    a = max(0.0, age)
    for step in cfg["fresh_bonuses"]:
        if a < float(step["max_age_years"]):
            return float(step["points"])
    hl = float(policy["field_halflife_years"].get(
        field, policy["field_halflife_years"][policy["defaults"]["field"]]))
    grace = float(cfg["decay"]["grace_years"])
    decay = float(cfg["decay"]["max_penalty"]) * (1 - 0.5 ** ((a - grace) / hl))
    c = int(citations or 0)
    if c >= int(cfg["classic_exemption_citations"]):
        return max(decay, 0.0)
    soft = cfg["classic_softening"]
    if c >= int(soft["citations"]):
        decay *= float(soft["factor"])
    return decay


def engagement_points(policy: dict, gh, hn):
    cfg = policy["engagement"]
    pts, notes = 0.0, []
    if gh:
        g = cfg["github"]
        s = gh.get("stars", 0)
        pts += min(float(g["cap"]), float(g["coefficient"]) * math.log10(1 + s))
        notes.append("★%s" % human(s))
        if gh.get("archived"):
            pts += float(g["archived_penalty"])
            notes.append("archived")
    if hn:
        h = cfg["hackernews"]
        p = hn.get("points", 0)
        pts += min(float(h["cap"]), float(h["coefficient"]) * math.log10(1 + p))
        notes.append("HN%d" % p)
    return pts, notes


def path_penalty(url: str, patterns, cfg):
    """One flat penalty if the URL *path* carries a marker listed in `patterns`.
    Shared by the SEO-slug and stale-version checks: the same deterministic read
    of the path, differing only in what it reads for.

    Only the path is read, never the query or fragment: `?next=/docs/13/x` is a
    redirect target, not a claim about the page being served, and redirect
    parameters are common on exactly the auth/docs URLs this fires on.
    Returns (points, flag) or (0.0, None)."""
    if not cfg:
        return 0.0, None
    low = _path_of(url)
    if not any(str(frag).lower() in low for frag in (patterns or [])):
        return 0.0, None
    return float(cfg["points"]), cfg.get("flag")


def regex_path_penalty(url: str, patterns, cfg, host_patterns=None):
    """`path_penalty` for markers a substring cannot express, such as "the first
    segment is /search". Each pattern is searched in the same normalised path;
    `host_patterns` ({domain: [regex]}) apply only on that domain.
    Returns (points, flag) or (0.0, None)."""
    if not cfg:
        return 0.0, None
    low = _path_of(url)
    host = norm_host(url)
    rxs = list(patterns or [])
    for dom, xs in (host_patterns or {}).items():
        if host_matches(host, str(dom).lower()):
            rxs += xs
    if not any(re.search(rx, low) for rx in rxs):
        return 0.0, None
    return float(cfg["points"]), cfg.get("flag")


def _path_of(url: str) -> str:
    """Lowercased path with a guaranteed leading and trailing slash, so that
    `/legacy/` style patterns match a trailing segment too."""
    try:
        path = urllib.parse.urlsplit(url if "//" in url else "https://" + url).path
    except ValueError:
        path = ""
    return ("/" + (path or "").strip("/") + "/").lower()


def version_penalty(policy: dict, url: str, doc_versions: dict = None):
    """Penalty for documentation that is not the version the reader is on.

    Two readings of the same captured version segment:

    * The reader pinned this domain with `--doc-version <domain>=<v>`: anything
      that is not that version, or a release under it, is the wrong manual,
      older or newer. That is the only reading that can be right in general --
      which release is current is a fact about the world on the day you ask,
      and the policy has no business asserting it.
    * Nothing pinned: fall back to the shape that reads as superseded on its own,
      a bare major line (`/docs/13/`, `/docs/v2/`) kept alongside a newer one. A
      precise release (`/doc/2.1/`, `/docs/1.7.0/`) is left alone, because that is
      how numpy and others publish the *current* release.

    A URL with no version segment at all (`/docs/`, `/doc/stable/`, `/latest/`)
    is the site's own pointer at what is current, and is never penalised.

    Package registries (`release_path_regex`, e.g. pypi.org/project/x/0.7.5/)
    use the same two readings, minus the precise-release exemption.
    Returns (points, flag) or (0.0, None).
    """
    if doc_versions is None:
        doc_versions = policy.get("doc_versions")
    cfg = policy["penalties"].get("version_path")
    rx = policy.get("version_path_regex")
    if not cfg or not rx:
        return 0.0, None
    host = norm_host(url)
    path = _path_of(url)
    m = re.search(rx, path)
    # A package-registry page pinned to one release is never the registry's
    # default page, so the precise-release exemption below does not apply.
    release = False
    if not m:
        for dom, rrx in (policy.get("release_path_regex") or {}).items():
            if host_matches(host, str(dom).lower()):
                m = re.search(rrx, path)
                release = m is not None
                break
    if not m:
        return 0.0, None
    found = m.group(1).lstrip("vV")
    pinned = None
    for dom, want in (doc_versions or {}).items():
        if host_matches(host, str(dom).lower()):
            pinned = str(want).lstrip("vV")
            break
    if pinned is not None:
        if found == pinned or found.startswith(pinned + "."):  # =8 pins the 8 line: /8.11/ is on it
            return 0.0, None
        return float(cfg["points"]), cfg.get("flag")
    if "." in found and not release:  # a precise release is usually the current one
        return 0.0, None
    return float(cfg["points"]), cfg.get("flag")


def variant_penalty(policy: dict, url: str, doc_variant: dict = None):
    """Penalty for docs written for a variant the reader is not on, such as the
    Next.js Pages Router when the question is about the App Router.

    Only fires when the reader named a variant for this domain with
    `--doc-variant`: which variant a question is about is a fact about the
    question, and the URL alone cannot tell. A page under neither variant's
    prefix is shared material and is left alone.
    Returns (points, flag) or (0.0, None)."""
    if doc_variant is None:
        doc_variant = policy.get("doc_variant")
    cfg = policy["penalties"].get("wrong_variant")
    if not cfg or not doc_variant:
        return 0.0, None
    host = norm_host(url)
    path = _path_of(url)
    for dom, want in doc_variant.items():
        if not host_matches(host, str(dom).lower()):
            continue
        prefixes = policy.get("doc_variants", {}).get(dom, {})
        for name, prefix in prefixes.items():
            if name != want and path.startswith(str(prefix).lower()):
                return float(cfg["points"]), cfg.get("flag")
    return 0.0, None


def engagement_floor_points(policy: dict, tier: str, gh, hn, measurable: bool = True):
    """Penalty for a source whose tier says "this venue is where the answer
    lives" while its engagement says nobody was there.

    community_opinion promotes discussion hosts to tier 1, which makes the tier
    a statement about the *venue* rather than about the thread. Without a floor
    a two-point thread would score identically to the one everybody read. This
    is the only downward engagement term in the policy, and it applies solely to
    the tiers the mode names -- see modes/community_opinion.json.

    `measurable` is False when no lookup happened or the lookup failed; the
    floor then does not fire at all.
    """
    cfg = policy.get("engagement_floor")
    if not cfg or str(tier) not in {str(t) for t in cfg["tiers"]}:
        return 0.0, None
    if not measurable:
        # "we could not ask" is not "nobody was there". The pilot ran with HN
        # returning 429 on most lookups, and scoring a rate limit as silence
        # would repeat, inside this term, the F1 mistake of applying the
        # absence of a judgment as if it were one.
        return 0.0, None
    measured = 0
    if hn:
        measured = max(measured, int(hn.get("points") or 0))
    if gh:
        measured = max(measured, int(gh.get("stars") or 0))
    if measured >= int(cfg["min_points"]):
        return 0.0, None
    return float(cfg["penalty"]), cfg.get("flag")


def trusted_person_points(policy: dict, url: str):
    """Bonus for a URL that is the profile/post of a known reliable person,
    per `policy["trusted_people"]` (community-opinion mode only - see
    modes/community_opinion.json). Handle matching is case-insensitive."""
    tp = policy.get("trusted_people")
    if not tp:
        return 0.0, []
    person = extract_person_handle(url)
    if not person:
        return 0.0, []
    host, handle = person
    handles = {h.lower() for h in tp.get("hosts", {}).get(host, [])}
    if handle not in handles:
        return 0.0, []
    return float(tp["bonus"]), ["trusted:%s" % handle]


def _result(item, score, verdict, tier, pat, flags, meta, notes=None):
    return {
        "url": item["url"],
        "fetch_url": fetch_url(meta.get("resolved_url") or item["url"]),
        "title": meta.get("title") or item.get("title") or "",
        "score": round(score, 1),
        "verdict": verdict,
        "tier": tier,
        "matched": pat,
        "signals": notes or [],
        "flags": flags,
        "meta": meta,
    }


def _recency_date(item, sch, gh, hn, repo_url, hn_url, arxiv_id=None):
    """(date, source, age in years) of the one date both recency and the citation rules use."""
    if sch:
        fixture = sch.get("age_years")
        if fixture is not None:
            try:
                age = float(fixture)
                if math.isfinite(age) and age >= 0:
                    return None, "scholar-age", age
            except (TypeError, ValueError):
                pass
        age = date_age_years(sch.get("date"))
        if age is not None:
            return sch["date"], "scholar", age
        try:
            year = int(sch.get("year"))
            age = now_year_frac() - year
            if year > 0 and age >= 0:
                return str(year), "scholar", age
        except (TypeError, ValueError, OverflowError):
            pass
        age = arxiv_id_age_years(arxiv_id)
        if age is not None:
            return arxiv_id_month(arxiv_id), "arxiv-id", age
    for date, source in (
            ((gh or {}).get("pushed_at") if repo_url else None, "github"),
            ((hn or {}).get("created_at") if hn_url else None, "hn"),
            (item.get("date"), "input")):
        age = date_age_years(date)
        if age is not None:
            return date, source, age
    return None, None, None


def score_one(item: dict, policy: dict, cache, field: str,
              use_net: bool, injected: dict = None) -> dict:
    """Score a single URL.

    `injected` lets a caller supply {"scholar": {...}, "github": {...},
    "hn": {...}} instead of hitting the network. Unit tests use it to test
    the citation math deterministically and offline.
    """
    url = item["url"]
    tier, pat = match_tier(url, policy)
    notes, flags, meta = [], [], {}
    adj = 0.0
    claimed = official_claim(policy, url, pat)
    if claimed:
        tier = claimed[0]
        flags.append(claimed[1])

    if tier == "block":
        return _result(item, 0.0, blocked_name(policy), tier, pat, ["blocklist"], meta)

    base = tier_base(policy, tier)
    host = norm_host(url)
    is_preprint_host = any(host_matches(host, p) for p in policy["preprint_hosts"])
    peer_review_on = signal_enabled(policy, "peer_review")
    engagement_on = signal_enabled(policy, "engagement")
    recency_on = signal_enabled(policy, "recency_decay")

    # URL-path signals: SEO slug, a path that is not a document at all, and
    # documentation that is not the current (or the requested) version or variant.
    for pts, flag in (
            path_penalty(url, policy["seo_path_patterns"],
                         policy["penalties"]["seo_path"]),
            path_penalty(url, policy.get("version_path_patterns"),
                         policy["penalties"].get("version_path")),
            regex_path_penalty(url, policy.get("non_content_path_regex"),
                               policy["penalties"].get("non_content_path"),
                               policy.get("non_content_host_path_regex")),
            version_penalty(policy, url),
            variant_penalty(policy, url)):
        if flag and flag not in flags:
            adj += pts
            flags.append(flag)

    ids = extract_ids(url)
    try:
        path = urllib.parse.urlsplit(url if "//" in url else "https://" + url).path
    except ValueError:
        path = ""
    repo_url = (host == "github.com" and "github" in ids
                and len(path.strip("/").split("/")) == 2)
    hn_id = extract_hn_item_id(url) if host == "news.ycombinator.com" and path == "/item" else None
    injected = injected or {}
    sch = injected.get("scholar")
    gh = injected.get("github")
    hn = injected.get("hn")
    timeout = float(policy["defaults"].get("http_timeout_seconds", 12))

    hn_looked_up = False
    if use_net:
        if sch is None:
            if "arxiv" in ids:
                sch = arxiv_lookup(ids["arxiv"], cache, timeout)
            elif "doi" in ids:
                sch = openalex_by_doi(ids["doi"], cache, timeout)
            elif "pmid" in ids:
                sch = openalex_by_pmid(ids["pmid"], cache, timeout)
        if (engagement_on or (recency_on and repo_url)) and gh is None and "github" in ids:
            gh = github_repo(ids["github"][0], ids["github"][1], cache, timeout)
        if recency_on and hn_id and hn is None:
            hn_looked_up = True
            hn = hn_item(hn_id, cache, timeout)
        min_tier = int(policy["engagement"]["hackernews"]["min_tier"])
        if (engagement_on and not hn_looked_up and hn is None and sch is None and gh is None
                and tier.isdigit() and int(tier) >= min_tier):
            item_id = extract_hn_item_id(url)
            hn = (hn_item(item_id, cache, timeout) if item_id
                  else hn_points(url, cache, timeout))
        if "doi" in ids and host_matches(host, "doi.org"):
            target = doi_target(ids["doi"], cache, timeout)
            if target and target is not FETCH_FAILED:
                meta["resolved_url"] = target
        if FETCH_FAILED in (sch, gh, hn):
            flags.append("lookup-failed")
        sch = None if sch is FETCH_FAILED else sch
        gh = None if gh is FETCH_FAILED else gh
        hn = None if hn is FETCH_FAILED else hn
    elif not injected:
        flags.append("net:off")

    date, date_source, age = _recency_date(item, sch, gh, hn, repo_url, hn_id, ids.get("arxiv"))
    if sch:
        meta["title"] = sch.get("title")
        if sch.get("is_retracted"):
            return _result(item, 0.0, blocked_name(policy), tier, pat, ["RETRACTED"], meta)
    last_day = date_last_day(date, age) if policy.get("since") else None
    if last_day is not None and last_day.isoformat() < policy["since"]:
        meta.update({"date": date, "date_source": date_source, "age_years": age})
        return _result(item, 0.0, CUT, tier, pat, ["before-cutoff"], meta)

    if sch:
        yr = sch.get("year")
        c = int(sch.get("citations") or 0)
        cum_pts, vel_pts = citation_points(policy, c, age)
        adj += cum_pts + vel_pts
        notes.append("cit=%s" % human(c))
        if yr:
            notes.append("y%s" % yr)
        meta.update({"citations": c, "year": yr, "venue": sch.get("venue")})

        # Peer review: only a lookup can tell whether a preprint was published.
        # The domain alone never can, which is the whole reason this step exists.
        if peer_review_on:
            pr = policy["peer_review"]
            if is_preprint_host and sch.get("peer_reviewed"):
                adj += float(pr["published_bonus"])
                notes.append("published@%s" % (sch.get("venue") or "venue")[:24])
            elif is_preprint_host:
                adj += float(pr["preprint_penalty"])
                flags.append("preprint")
                uv = pr["unvetted"]
                if age is not None and age < float(uv["max_age_years"]) and c < int(uv["max_citations"]):
                    adj += float(uv["penalty"])
                    flags.append("unvetted")

        for rule in policy["citation_gap"]:
            if age is not None and c <= int(rule["max_citations"]) and age > float(rule["min_age_years"]):
                adj += float(rule["penalty"])
                flags.append(rule["flag"])
                break

    elif (use_net and "lookup-failed" not in flags
          and (ids.get("arxiv") or ids.get("doi") or ids.get("pmid"))):
        ni = policy["penalties"]["no_index"]
        grace = ni.get("grace")
        arxiv_id = ids.get("arxiv")
        arxiv_age = None
        if arxiv_id:
            # override lets unit tests pin a deterministic age, same
            # convention as sch["age_years"] in _recency_date.
            arxiv_age = injected.get("arxiv_age_years")
            if arxiv_age is None:
                arxiv_age = arxiv_id_age_years(arxiv_id)
        if grace and arxiv_age is not None and arxiv_age < float(grace["max_age_years"]):
            adj += float(grace["points"])
            flags.append(grace["flag"])  # too new to be indexed anywhere yet
        else:
            adj += float(ni["points"])
            flags.append(ni["flag"])  # an academic ID in no academic database is suspicious

    if recency_on:
        if age is None:
            flags.append("date-unknown")
            meta.update({"date": None, "date_source": None,
                         "age_years": None, "recency_points": 0.0})
        else:
            rp = recency_points(policy, age, field,
                                int((sch or {}).get("citations") or 0))
            adj += rp
            meta.update({"date": date, "date_source": date_source,
                         "age_years": age, "recency_points": rp})

    if engagement_on:
        ep, enotes = engagement_points(policy, gh, hn)
        adj += ep
        notes.extend(enotes)
        # Measurable means we got an answer, not that the answer was large: a
        # successful lookup that finds no discussion is real silence, while an
        # unreachable or skipped lookup is no evidence either way.
        measurable = (gh is not None or hn is not None
                      or (use_net and "lookup-failed" not in flags))
        fp, fflag = engagement_floor_points(policy, tier, gh, hn, measurable)
        adj += fp
        if fflag:
            flags.append(fflag)

    tp_pts, tp_notes = trusted_person_points(policy, url)
    adj += tp_pts
    notes.extend(tp_notes)

    total = max(0.0, min(100.0, base + adj))
    return _result(item, total, verdict_for(policy, total), tier, pat, flags, meta, notes)


def score_many(items, policy, cache, field, use_net, workers=8):
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        rows = list(ex.map(
            lambda it: score_one(it, policy, cache, field, use_net), items))
    return rows


def _read_rank(row):
    """arXiv's HTML rendering is the full text; its abs page only the abstract; a PDF reads worst."""
    path = urllib.parse.urlsplit(row["fetch_url"]).path
    for i, part in enumerate(("/html/", "/abs/", "/pdf/")):
        if path.startswith(part):
            return i
    return 3


def merge_same_paper(rows):
    """One row per paper (`paper_key`) and per repeated URL, so copies of one paper do not take
    several table slots and judge calls. The best-scored copy stays, the most readable on a tie;
    it lists the others under `aliases` and how many rows it absorbed under `merged`."""
    groups = {}
    for i, r in enumerate(rows):
        groups.setdefault(paper_key(r["url"]) or ("url:" + r["url"]), []).append((i, r))
    out = []
    for members in groups.values():
        i, keep = min(members, key=lambda m: (-m[1]["score"], _read_rank(m[1]), m[0]))
        if len(members) > 1:
            aliases = []
            for _, r in members:
                if r["url"] != keep["url"] and r["url"] not in aliases:
                    aliases.append(r["url"])
            keep = dict(keep, aliases=aliases, merged=len(members) - 1)
        out.append((i, keep))
    return [r for _, r in sorted(out, key=lambda m: m[0])]
