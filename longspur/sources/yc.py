"""Y Combinator startups that are hiring right now (ycombinator.com/companies/<slug>/jobs, public pages).

Which companies: the yc-oss mirror of YC's directory (refreshed daily) lists every company with "is hiring" on;
those in the US or remote are watched. Each company's jobs page carries its postings as JSON, with YC's own
"minimum experience" ("Any (new grads ok)", "3+ years") and visa fields.

Startups whose own Ashby / Greenhouse board is known are skipped here: the board sweep reads those every scan
(discover.from_yc adds them to its registry).

Pacing: ycombinator.com answers 429 after roughly 60 requests in a few minutes, whatever the speed (measured
2026-12-29), so a scan makes at most `requests_per_scan`, one at a time, `gap_seconds` apart, and a 429 ends them.
A company is re-read once its copy is `every_hours` old, stalest first; in between its last postings are re-served
from the cache.

config: {ats: yc, first: [some-yc-slug], every_hours: 44, requests_per_scan: 50, gap_seconds: 2.5}
"""
from __future__ import annotations

import html
import json
import logging
import re
import time

import requests

from .. import discover
from ..http import BROWSER_UA, get_json
from ..models import Job
from ..text import html_to_text

log = logging.getLogger("longspur")

HIRING = "https://yc-oss.github.io/api/companies/hiring.json"
BASE = "https://www.ycombinator.com"
STATE = "yc-state"
NEW_GRADS_OK = re.compile(r"new grads? ok", re.I)
FIELDS = ("id", "title", "url", "location", "type", "salaryRange", "minExperience", "visa")


class Paused(Exception):
    """YC said 429, or this scan's requests are used up: the rest waits for the next scan."""


class Pager:
    def __init__(self, budget: int, gap: float):
        self.left, self.gap, self.last = budget, gap, 0.0
        self.session = requests.Session()          # not http.session(): its 429 retries would keep hammering
        self.session.headers["User-Agent"] = BROWSER_UA

    def props(self, path: str) -> dict:
        if self.left <= 0:
            raise Paused("requests used up")
        self.left -= 1
        time.sleep(max(0.0, self.gap - (time.time() - self.last)))
        r = self.session.get(BASE + path, timeout=25)
        self.last = time.time()
        if r.status_code == 429:
            self.left = 0
            raise Paused("rate-limited")
        r.raise_for_status()
        return parse_props(r.text)


def parse_props(page: str) -> dict:
    """The page's data (Inertia's data-page attribute)."""
    m = re.search(r'data-page="([^"]+)"', page)
    if not m:
        raise ValueError("YC page has no data-page JSON (layout changed?)")
    return json.loads(html.unescape(m.group(1))).get("props") or {}


def parse_detail(props: dict) -> str:
    return html_to_text(re.sub(r"[*#]{2,}", "", (props.get("job") or {}).get("description") or ""))


def posted(text: str, now: float):
    """'11 days' / 'about 2 months' / 'about 12 hours' -> epoch seconds."""
    m = re.search(r"(\d+)\s*(minute|hour|day|month|year)", text or "")
    if not m:
        return None
    return now - int(m.group(1)) * {"minute": 60, "hour": 3600, "day": 86400, "month": 30 * 86400,
                                    "year": 365 * 86400}[m.group(2)]


def senior(row: dict) -> bool:
    m = re.match(r"(\d+)\+", row.get("minExperience") or "")
    return bool(m and int(m.group(1)) >= 2)


def eligible(c: dict) -> bool:
    regions = c.get("regions") or []
    return bool(c.get("isHiring") and c.get("status") in ("Active", "Public")
                and ("United States of America" in regions or "Remote" in regions))


def with_own_board() -> set:
    """Slugs of every board the scan already reads with postings on it (the sweep's registry)."""
    return {b["slug"].lower() for b in discover.load().get("boards", {}).values() if b.get("jobs")}


def wanted_rows(rec: dict, ctx):
    """(row, title, locations, verdict) for the postings of one company worth reading in full."""
    max_age = float(ctx.profile.get("limits", {}).get("max_age_days", 120)) * 86400
    for r in rec["rows"]:
        if senior(r) or r.get("type") == "Contract" or (r.get("posted") and time.time() - r["posted"] > max_age):
            continue
        title = (r.get("title") or "").strip()
        locs = [p.strip() for p in (r.get("location") or "").split(" / ") if p.strip()]
        verdict = ctx.screen(title, locs)
        if verdict:
            yield r, title, locs, verdict


def describe(r: dict, ctx, pager: Pager):
    """The posting's text, downloaded once; None when it has to wait for a later scan."""
    key = f"yc:{r['id']}"
    desc = (ctx.cache.get(key) or {}).get("d")
    if desc is None:
        try:
            desc = parse_detail(pager.props(r["url"]))
        except (Paused, requests.RequestException, ValueError):
            return None
        ctx.cache.put(key, d=desc)
    return desc


def _refresh(saved: dict, slug: str, name: str, pager: Pager) -> None:
    now = time.time()
    rows = pager.props(f"/companies/{slug}/jobs").get("jobPostings")
    if rows is None:
        raise ValueError("no jobPostings on the page")
    # the page only gives an age ("2 months"): keep the first date worked out, so it doesn't drift every day
    before = {r["id"]: r.get("posted") for r in (saved.get(slug) or {}).get("rows", [])}
    saved[slug] = {"at": now, "name": name, "rows": [
        {**{k: r.get(k) for k in FIELDS}, "posted": before.get(r["id"]) or posted(r.get("createdAt"), now)}
        for r in rows]}


def fetch(company: dict, ctx) -> list:
    state = ctx.cache.get(STATE) or {}
    saved = dict(state.get("companies") or {})
    try:
        boards = with_own_board()
        hiring = {c["slug"]: c for c in get_json(HIRING) if eligible(c) and c["slug"].lower() not in boards}
    except (requests.RequestException, ValueError) as exc:
        if not saved:
            raise
        log.warning("YC hiring list failed (%s); keeping the companies already known", exc)
        hiring = {}
    if hiring:
        saved = {s: v for s, v in saved.items() if s in hiring}      # stopped hiring: its roles close

    first = {s: i for i, s in enumerate(company.get("first") or [])}
    stale = time.time() - float(company.get("every_hours", 44)) * 3600
    # never read before anything stale; among new ones the companies you named, then the newest
    due = sorted((s for s in hiring if (saved.get(s) or {}).get("at", 0) < stale),
                 key=lambda s: ((saved.get(s) or {}).get("at", 0), first.get(s, len(first)),
                                -(hiring[s].get("launched_at") or 0)))
    budget = int(company.get("requests_per_scan", 50))
    pager = Pager(budget, float(company.get("gap_seconds", 2.5)))
    # Descriptions still missing from earlier scans go first, so a 429 among the company pages can't starve them.
    for rec in saved.values():
        for r, *_ in wanted_rows(rec, ctx):
            if pager.left > budget // 2:
                describe(r, ctx, pager)
    read = failed = 0
    for slug in due[:max(1, budget * 2 // 3)]:                       # what is left reads the new descriptions
        try:
            _refresh(saved, slug, hiring[slug]["name"], pager)
            read += 1
        except Paused as exc:
            log.info("YC: %s after %d companies; the rest next scan", exc, read)
            break
        except (requests.RequestException, ValueError) as exc:
            failed += 1
            log.debug("YC %s: %s", slug, exc)
            if saved.get(slug):                                      # keep its roles, retry after the others
                saved[slug]["at"] = stale
    ctx.cache.put(STATE, companies=saved)
    if failed > 5 and failed > read:
        raise RuntimeError(f"YC: {failed} of {failed + read} company pages unreadable (layout changed?)")

    jobs, waiting = [], 0
    for rec in saved.values():
        for r, title, locs, verdict in wanted_rows(rec, ctx):
            desc = describe(r, ctx, pager)
            if desc is None:
                waiting += 1                                         # shown once its description has been read
                continue
            (jobs if verdict == "keep" else ctx.market).append(Job(
                source="yc", company=rec["name"], title=title, url=BASE + r["url"], native_id=str(r["id"]),
                locations=locs, description=desc, posted_at=r.get("posted"), salary=r.get("salaryRange") or "",
                remote="remote" in (r.get("location") or "").lower(),
                grad_hint=bool(NEW_GRADS_OK.search(r.get("minExperience") or "")),
                auth_note="YC lists this role as: US citizen/visa only" if "only" in (r.get("visa") or "") else ""))
    ctx.stats.setdefault(company["name"], {}).update(
        hiring=len(hiring), known=len(saved), read=read, failed=failed, waiting_for_description=waiting)
    log.info("YC: %d companies hiring, %d read so far (%d this scan, %d failed), %d roles waiting for a description",
             len(hiring), len(saved), read, failed, waiting)
    return jobs
