"""Firecrawl-backed crawler for sites that block plain HTTP clients (Tesla, Meta, Uber...).

Needs a FIRECRAWL_API_KEY secret. Each run costs Firecrawl credits, so a source only re-scrapes its
listing pages every `every_hours`; in between it re-serves the last result from the cache.

Credit pacing (every Firecrawl call, speedrun included, goes through _scrape): the plan's credits are spent
evenly over its billing period, all of them, and never early.
  - proxy "basic" only: the default "auto" retries blocked pages through the stealth proxy at 5 credits a page
  - ceiling: each day may spend the balance left divided by the days left until the period ends (read once per
    scan from the free credit-usage endpoint: remainingCredits, billingPeriodEnd), minus what today has already
    spent (kept per day in the cache). No reserve: the last day spends what's left. Past the ceiling _scrape
    raises CreditBudget and the source re-serves its last result.
  - floor: each scan gets an even slice of what today may still spend (scans run about every 3 hours). When a
    source's scheduled refresh (every_hours) isn't due, it refreshes early anyway once min_hours have passed if
    this scan's slice still has room, so credits a quiet day leaves become fresher listings, not leftovers.

config:
  - name: Tesla
    ats: firecrawl
    list_urls: ["https://www.tesla.com/careers/search/?site=US"]
    link_pattern: '/careers/search/job/[a-z0-9-]+-\\d+$'
    every_hours: 6
    detail_budget: 15        # new job pages scraped per run
    keep_query: true         # optional: job links identify the posting by query string (?jobID=...)
"""
from __future__ import annotations

import os
import re
import threading
import time

import requests

from .. import locations as loc
from ..models import Job

API = "https://api.firecrawl.dev/v2/scrape"
USAGE = "https://api.firecrawl.dev/v2/team/credit-usage"
RESERVE = 0              # spend every credit: the last day of the period gets whatever is left
SCAN_EVERY_HOURS = 3     # scan.yml's gate lets a scan through about every 3 hours


class CreditBudget(RuntimeError):
    """Today's share of the Firecrawl credits is spent: the source keeps its last result until tomorrow."""


_BUDGET_LOCK = threading.Lock()
_BUDGET: dict = {}       # per scan, set by configure(); what a day spent is kept in the cache


def _days_left(today, reset_day: int) -> int:
    """Whole days to the next renewal on day `reset_day` of the month (when the API gives no period end)."""
    import datetime as dt
    y, m = (today.year, today.month) if today.day < reset_day else \
        ((today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1))
    return max(1, (dt.date(y, m, min(reset_day, 28)) - today).days)


def daily_allowance(remaining: float, days_left: float, spent_today: float) -> float:
    """What today may still spend: an even share of the balance left until renewal (the last day: all of it)."""
    if days_left <= 1:
        return max(0.0, remaining - RESERVE)
    return max(0.0, (max(0.0, remaining - RESERVE) + spent_today) / days_left - spent_today)


def scan_share(allowed_today: float, hour: int) -> float:
    """This scan's slice of what today may still spend, so early refreshes spread over the day."""
    scans_left = max(1, -(-(24 - hour) // SCAN_EVERY_HOURS))
    return allowed_today / scans_left


def configure(ctx) -> None:
    """Read the balance once per scan and set today's ceiling and this scan's slice (free API call)."""
    import datetime as dt
    with _BUDGET_LOCK:
        if _BUDGET.get("cache") is not ctx.cache:
            _configure(ctx, dt)


def _configure(ctx, dt) -> None:
    now = dt.datetime.now(dt.timezone.utc)
    day_key = f"firecrawl-spent:{now.date().isoformat()}"
    spent = float((ctx.cache.get(day_key) or {}).get("n", 0))
    remaining = period_end = None
    try:
        r = requests.get(USAGE, headers={"Authorization": f"Bearer {os.environ.get('FIRECRAWL_API_KEY')}"}, timeout=20)
        if r.ok:
            d = r.json().get("data") or {}
            remaining = d.get("remainingCredits")
            if d.get("billingPeriodEnd"):
                period_end = dt.datetime.fromisoformat(d["billingPeriodEnd"].replace("Z", "+00:00"))
    except (requests.RequestException, ValueError):
        pass
    limits = ctx.profile.get("limits", {})
    days = (period_end - now).total_seconds() / 86400 if period_end else \
        _days_left(now.date(), int(limits.get("firecrawl_reset_day", 3)))
    allowed = daily_allowance(float(remaining), days, spent) if remaining is not None else \
        max(0.0, float(limits.get("firecrawl_daily_fallback", 25)) - spent)
    _BUDGET.update(cache=ctx.cache, day_key=day_key, allowed=allowed, remaining=remaining, days=round(days, 1),
                   share=scan_share(allowed, now.hour), promised=0.0)
    ctx.stats.setdefault("Firecrawl budget", {}).update(
        remaining=remaining, days_to_renewal=round(days, 1), allowed_today=round(allowed, 1),
        this_scan_share=round(_BUDGET["share"], 1))
    import logging
    logging.getLogger("longspur").info(
        "Firecrawl budget: %s credits left, %.1f days to renewal, today may spend %.1f (spent %.0f), this scan %.1f",
        remaining, days, allowed, spent, _BUDGET["share"])


def due(state: dict, company: dict, est_cost: float) -> bool:
    """Should this source re-scrape now? Scheduled refreshes always (the ceiling still applies inside _scrape);
    early ones only after min_hours and only from room left in this scan's slice."""
    age = time.time() - state.get("at", 0)
    if "jobs" not in state or age >= float(company.get("every_hours", 6)) * 3600:
        return True
    if age < float(company.get("min_hours", company.get("every_hours", 6))) * 3600:
        return False
    with _BUDGET_LOCK:
        room = _BUDGET.get("share", 0) - _BUDGET.get("promised", 0)
        if _BUDGET.get("cache") is None or room < est_cost or _BUDGET.get("allowed", 0) < est_cost:
            return False
        _BUDGET["promised"] = _BUDGET.get("promised", 0) + est_cost     # so two sources can't claim the same room
        return True


def _charge(credits: float) -> None:
    cache = _BUDGET.get("cache")
    if cache is None:
        return
    _BUDGET["allowed"] = _BUDGET.get("allowed", 0) - credits
    n = float((cache.get(_BUDGET["day_key"]) or {}).get("n", 0)) + credits
    cache.put(_BUDGET["day_key"], n=n)


# Firecrawl's plan limits concurrent requests, so every Firecrawl-backed source shares one lane.
_LANE = threading.Lock()


def _scrape(url: str, formats):
    key = os.environ.get("FIRECRAWL_API_KEY")
    with _LANE:
        if _BUDGET.get("cache") is not None and _BUDGET.get("allowed", 0) < 1:
            raise CreditBudget(f"today's Firecrawl share is spent ({_BUDGET.get('remaining')} left, "
                               f"{_BUDGET.get('days')} days to renewal)")
        for attempt in range(6):
            r = requests.post(API, json={"url": url, "formats": formats, "waitFor": 3000, "onlyMainContent": True,
                                         "proxy": "basic"},
                              headers={"Authorization": f"Bearer {key}"}, timeout=120)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After") or 5 * (attempt + 1)))
                continue
            r.raise_for_status()
            data = r.json().get("data", {})
            _charge(float((data.get("metadata") or {}).get("creditsUsed") or 1))
            return data
    r.raise_for_status()
    return {}


def _slug_title(url: str) -> str:
    last = url.rstrip("/").split("/")[-1]
    return re.sub(r"-?\d+$", "", last).replace("-", " ").strip()


SITE_BANNER = re.compile(r"\b(careers?|jobs|join us|build your career|work with us|open positions|job search)\b", re.I)


def _title(md: str, slug_title: str) -> str:
    """The job's title: the page heading that best matches the URL slug, never the site banner.
    Tesla's pages open with "# Build your Career at Tesla" above the real "# Software Engineer, ...",
    so taking the first heading titled every Tesla job "Build your Career at Tesla" (and dropped them all)."""
    heads = [h.strip() for h in re.findall(r"^#{1,2}\s+(.+)$", md[:5000], re.M)]
    words = set(slug_title.lower().split())
    def fit(h):
        return (len(words & set(re.sub(r"[^a-z0-9 ]", " ", h.lower()).split())), not SITE_BANNER.search(h))
    best = max(heads, key=fit, default="")
    if best and (fit(best)[0] or not SITE_BANNER.search(best)):
        return best
    return slug_title.title()


def fetch(company: dict, ctx) -> list:
    state_key = f"firecrawl-state:{company['name']}"
    state = ctx.cache.get(state_key) or {}
    if not os.environ.get("FIRECRAWL_API_KEY"):
        raise RuntimeError("FIRECRAWL_API_KEY not set (needed for this site)")
    configure(ctx)
    if not due(state, company, len(company["list_urls"]) + int(company.get("detail_budget", 15)) / 2):
        return [Job(**j) for j in state["jobs"]]

    pattern = re.compile(company["link_pattern"])
    links = []
    try:
        for u in company["list_urls"]:
            for l in _scrape(u, ["links"]).get("links", []):
                l = l.split("#")[0] if company.get("keep_query") else l.split("#")[0].split("?")[0]
                if pattern.search(l) and l not in links:
                    links.append(l)
    except CreditBudget:                       # today's credits are spent: keep the last result, retry later
        return [Job(**j) for j in state.get("jobs", [])]

    budget = int(company.get("detail_budget", 15))
    jobs = []
    for link in links:
        slug_title = _slug_title(link)
        if not company.get("keep_query") and re.search(r"[a-z]", slug_title) and not ctx.gate.check(slug_title)[0]:
            continue  # slug already tells us it's off-target (tesla-style URLs)
        key = f"firecrawl:{link}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            if budget <= 0:
                continue
            budget -= 1
            try:
                md = _scrape(link, ["markdown"]).get("markdown", "")
            except CreditBudget:
                budget = 0
                continue
            rec = {"d": md[:30000]}
            ctx.cache.put(key, **rec)
        title = _title(rec["d"], slug_title)       # re-read from the cached page: old entries kept the banner
        head = rec["d"][:1500]
        tier = loc.classify([ln for ln in head.splitlines() if ln.strip()][:25])
        if not ctx.prefilter(title, None) or not loc.wanted(tier, ctx.profile):
            continue
        jobs.append(Job(source="firecrawl", company=company["name"], title=title, url=link, native_id=link,
                        locations=[{"bay": "Bay Area, CA", "ca": "California", "tx": "Texas"}.get(tier, "")],
                        description=rec["d"]))
    ctx.cache.put(state_key, at=time.time(), jobs=[j.to_dict() for j in jobs])
    return jobs
