"""Phenom career sites (careers.bcg.com, ...): the search page embeds its results as JSON (phApp.ddo
"eagerLoadRefineSearch"), and each job page embeds "jobDetail" with the full description, so plain HTTP works
and no Firecrawl credit is spent. Searches by keyword, 10 results a page.

config: {ats: phenom, base: "https://careers.bcg.com/global/en", keywords: [software engineer, ...]}
"""
from __future__ import annotations

import json
from datetime import datetime

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap, skip_intern

DEFAULT_KEYWORDS = ["software engineer", "machine learning", "AI engineer", "data scientist", "forward deployed",
                    "AI scientist", "data engineer", "new grad", "associate"]


def _embedded(html: str, key: str) -> dict:
    i = html.find(f'"{key}":')
    if i < 0:
        return {}
    try:
        return json.JSONDecoder().raw_decode(html[i + len(key) + 3:])[0]
    except ValueError:
        return {}


def fetch(company: dict, ctx) -> list:
    base = company["base"].rstrip("/")
    found = {}
    for kw in company.get("keywords", DEFAULT_KEYWORDS):
        for start in range(0, int(company.get("max_per_keyword", 50)), 10):
            res = _embedded(get_text(f"{base}/search-results", params={"keywords": kw, "from": start, "s": 1}),
                            "eagerLoadRefineSearch")
            rows = (res.get("data") or {}).get("jobs") or []
            for j in rows:
                found.setdefault(j["jobId"], j)
            if len(rows) < 10 or start + 10 >= int(res.get("totalHits") or 0):
                break
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(found)

    picked = []
    for j in found.values():
        if "intern" in (j.get("type") or "").lower() and skip_intern(ctx, j.get("title", "")):
            continue
        locs = j.get("multi_location") or [j.get("location") or ""]
        verdict = ctx.screen(j.get("title", ""), locs)
        if verdict:
            picked.append((verdict, j, locs))

    def describe(item):
        verdict, j, locs = item
        key = f"phenom:{base}:{j['jobId']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            job = (_embedded(get_text(f"{base}/job/{j['jobId']}"), "jobDetail").get("data") or {}).get("job") or {}
            rec = {"d": html_to_text(job.get("description") or "") or j.get("descriptionTeaser") or ""}
            ctx.cache.put(key, **rec)
        return verdict, j, locs, rec["d"]

    jobs = []
    for verdict, j, locs, desc in pmap(describe, picked[: ctx.detail_budget], workers=4):
        posted = None
        try:
            posted = datetime.fromisoformat(j["postedDate"].replace("+0000", "+00:00")).timestamp()
        except (KeyError, ValueError):
            pass
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="phenom", company=company["name"], title=j["title"].strip(), url=f"{base}/job/{j['jobId']}",
            native_id=str(j["jobId"]), locations=locs, description=desc, posted_at=posted,
        ))
    return jobs
