"""Small stateless helpers shared across srcscore_core modules."""

from __future__ import annotations

import functools
import re
import urllib.parse
from datetime import date, datetime, timedelta, timezone

__all__ = ["now_year_frac", "age_years", "date_age_years", "date_last_day", "norm_host", "host_path", "host_matches", "wildcard_regex", "human"]


def now_year_frac() -> float:
    n = datetime.now(timezone.utc)
    return n.year + (n.timetuple().tm_yday / 365.25)


def age_years(date_str, year) -> float:
    """Prefer a full publication_date; fall back to the year; else assume 3y."""
    if date_str:
        try:
            d = datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
            return max(0.0, now_year_frac() - (d.year + d.timetuple().tm_yday / 365.25))
        except ValueError:
            pass
    if year:
        try:
            return max(0.0, now_year_frac() - float(year))
        except (TypeError, ValueError):
            pass
    return 3.0


_DATE_ONLY_RE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?$")
_YEAR_SECONDS = 365.25 * 86400


def date_age_years(date_str):
    """Known ISO date age in UTC; invalid and future dates are not evidence.

    `YYYY` and `YYYY-MM` read as the first day of the period. A date with no time part
    is today somewhere on Earth until it is past today in UTC+14, so up to then it is
    age 0, not future."""
    if not isinstance(date_str, str) or not date_str.strip():
        return None
    now = datetime.now(timezone.utc)
    try:
        m = _DATE_ONLY_RE.match(date_str.strip())
        if m:
            d = datetime(int(m.group(1)), int(m.group(2) or 1), int(m.group(3) or 1), tzinfo=timezone.utc)
            if d.date() > (now + timedelta(hours=14)).date():
                return None
            return max(0.0, (now - d).total_seconds()) / _YEAR_SECONDS
        d = datetime.fromisoformat(date_str.strip().replace("Z", "+00:00"))
        d = d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)
        seconds = (now - d).total_seconds()
        return seconds / _YEAR_SECONDS if seconds >= 0 else None
    except (ValueError, OverflowError):
        return None


def date_last_day(date_str, age):
    """Latest UTC day a source dated `date_str` can have come out on: `YYYY` and `YYYY-MM`
    stand for their whole period, so a time cut drops them only once all of it is past.
    With no readable date, `age` (years) counts back from now; None when neither is known."""
    if isinstance(date_str, str) and date_str.strip():
        m = _DATE_ONLY_RE.match(date_str.strip())
        try:
            if m:
                y, mo = int(m.group(1)), int(m.group(2) or 12)
                day = date(y, mo, int(m.group(3) or 1))
                if m.group(3):
                    return day
                return date(y + mo // 12, mo % 12 + 1, 1) - timedelta(days=1)
            d = datetime.fromisoformat(date_str.strip().replace("Z", "+00:00"))
            return (d if d.tzinfo is None else d.astimezone(timezone.utc)).date()
        except (ValueError, OverflowError):
            pass
    if age is None:
        return None
    return (datetime.now(timezone.utc) - timedelta(days=age * 365.25)).date()


def norm_host(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url if "//" in url else "https://" + url)
    except ValueError:
        return ""
    h = (p.netloc or "").lower()
    if "@" in h:
        h = h.split("@", 1)[1]
    h = h.split(":", 1)[0]
    return h[4:] if h.startswith("www.") else h


def host_path(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(url if "//" in url else "https://" + url)
    except ValueError:
        return ""
    return norm_host(url) + (p.path or "")


def host_matches(host: str, pattern: str) -> bool:
    """A pattern matches a host itself or any of its subdomains."""
    return host == pattern or host.endswith("." + pattern)


@functools.lru_cache(maxsize=None)
def wildcard_regex(pattern: str):
    """Compile a tier pattern holding `*`, where each `*` stands for one or more
    whole host labels or path segments. Anchoring mirrors the literal rules in
    match_tier, so a pattern without `*` would match exactly the same URLs."""
    host, sep, path = pattern.partition("/")
    host_rx = r"\.".join(r"[^./]+(?:\.[^./]+)*" if lb == "*" else re.escape(lb)
                         for lb in host.split("."))
    if not sep:
        return re.compile(r"(?:.+\.)?" + host_rx + r"\Z")
    path_rx = "/".join(r"[^/]+(?:/[^/]+)*" if seg == "*" else re.escape(seg)
                       for seg in path.split("/"))
    return re.compile(r"(?:^|/)" + host_rx + "/" + path_rx)


def human(n) -> str:
    n = int(n or 0)
    if n >= 1000000:
        return "%.1fM" % (n / 1e6)
    if n >= 1000:
        return "%.1fk" % (n / 1000)
    return str(n)
