"""Apple Jobs. Search and detail pages ship their data as React Router hydration JSON.

config: {ats: apple, locations: [santa-clara-valley-cupertino-SCV, culver-city-CUL]}
  location slugs come from the jobs.apple.com search URL after picking a location filter.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap

HYD = re.compile(r'__staticRouterHydrationData = JSON\.parse\((".*?")\);', re.S)


log = logging.getLogger(__name__)


def _hydration(url):
    m = HYD.search(get_text(url, headers={"Accept": "text/html"}))
    return json.loads(json.loads(m.group(1)))["loaderData"] if m else {}


def fetch(company: dict, ctx) -> list:
    results, seen = [], set()
    for slug in company.get("locations", ["santa-clara-valley-cupertino-SCV"]):
        def page(n):
            return _hydration(f"https://jobs.apple.com/en-us/search?location={slug}&sort=newest&page={n}").get("search", {})

        first = page(1)
        last = min(int(company.get("max_pages", 30)), -(-int(first.get("totalRecords") or 0) // 20))
        pages = [first] + pmap(page, range(2, last + 1), workers=4)
        for s in pages:
            for r in s.get("searchResults") or []:
                if r["positionId"] not in seen:
                    seen.add(r["positionId"])
                    r["_us"] = slug.endswith("-USA")
                    results.append(r)

    def names(r):
        # Apple's US search names bare cities ("Orlando", "Boulder"); say they're in the US so the 💵 FAANG+
        # rule can keep roles outside CA / TX (an unknown bare city used to fail the US check and be dropped).
        out = [l.get("name", "") for l in r.get("locations", [])]
        return [f"{n}, United States" if r.get("_us") and n and "," not in n else n for n in out]

    candidates = [r for r in results if ctx.prefilter(r.get("postingTitle", ""), names(r), company["name"])]

    def detail(r):
        key = f"apple:{r['positionId']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            url = f"https://jobs.apple.com/en-us/details/{r['positionId']}/{r['transformedPostingTitle']}"
            jd = _hydration(url).get("jobDetails", {}).get("jobsData", {}) or {}
            parts = [jd.get("jobSummary"), jd.get("description"), "Minimum Qualifications", jd.get("minimumQualifications"),
                     "Preferred Qualifications", jd.get("preferredQualifications")]
            rec = {"d": "\n".join(html_to_text(p) for p in parts if p), "url": url}
            ctx.cache.put(key, **rec)
        return r, rec

    # The detail budget limits page fetches, not roles: a role whose details are cached costs no request, so
    # only uncached ones count. (Truncating the whole list to the budget silently dropped Apple's 500+th role.)
    def cached(r):
        rec = ctx.cache.get(f"apple:{r['positionId']}")
        return bool(rec and "d" in rec)
    budget = int(company.get("detail_budget", ctx.detail_budget))
    fresh = [r for r in candidates if not cached(r)]
    todo = [r for r in candidates if cached(r)] + fresh[:budget]
    if len(fresh) > budget:
        log.info("Apple: %d roles wait for the next scan's detail budget", len(fresh) - budget)
    jobs = []
    for r, rec in pmap(detail, todo, workers=4):
        posted = None
        if r.get("postDateInGMT"):
            try:
                posted = datetime.fromisoformat(r["postDateInGMT"][:19]).timestamp()
            except ValueError:
                pass
        jobs.append(Job(
            source="apple", company=company["name"], title=r["postingTitle"].strip(), url=rec["url"],
            native_id=str(r["positionId"]), locations=names(r),
            description=rec["d"], posted_at=posted,
        ))
    return jobs
