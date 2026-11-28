"""IBM careers: the site search API (www-api.ibm.com/search/api/v2) returns US postings with title,
location, level and a 256-character description snippet. The JobDetail pages block plain HTTP clients, so the
full posting of every role that passes the title / location screen is read once through Firecrawl (about 1 credit,
paced with the other Firecrawl sources) and cached; each job is then judged on its own text (sponsorship,
citizenship, YOE, skills). A role whose page isn't read yet (no key, today's credits spent) keeps the snippet and
is marked ❗ "sponsorship not verified yet" until a later scan reads it.

config: {ats: ibm, detail_budget: 80}     # new job pages read per scan
"""
from __future__ import annotations

import os
import re

from ..http import post_json
from ..models import Job

UNVERIFIED = "IBM's feed sends only a teaser and the full posting isn't read yet: sponsorship not verified"


def _detail(url: str, native_id: str, ctx, budget: list) -> str | None:
    """Full posting text (cached per job), or None when it can't be read this scan."""
    key = f"ibm:detail:{native_id}"
    rec = ctx.cache.get(key) if ctx.cache is not None else None
    if rec and rec.get("d"):
        return rec["d"]
    if budget[0] <= 0 or not os.environ.get("FIRECRAWL_API_KEY"):
        return None
    from .firecrawl import CreditBudget, _scrape
    budget[0] -= 1
    try:
        data = _scrape(url, ["markdown"])
    except CreditBudget:
        budget[0] = 0
        return None
    except Exception:
        return None
    md = data.get("markdown", "") or ""
    final = ((data.get("metadata") or {}).get("url") or "").lower()
    if "closedjob" in final or len(md) < 400:      # closed posting or an empty shell: try again next scan
        return None
    md = re.sub(r"\n{3,}", "\n\n", md)[:30000]
    ctx.cache.put(key, d=md)
    return md

API = "https://www-api.ibm.com/search/api/v2"


def fetch(company: dict, ctx) -> list:
    hits, start = [], 0
    while True:
        data = post_json(API, {
            "appId": "careers", "scopes": ["careers2"], "query": {"bool": {"must": []}},
            "post_filter": {"bool": {"must": [{"term": {"field_keyword_05": "United States"}}]}},
            "size": 100, "from": start, "lang": "zz", "localeSelector": {}, "p": 1, "sm": {"query": "", "lang": "zz"},
            "_source": ["_id", "title", "url", "description", "field_keyword_17", "field_keyword_18", "field_keyword_19"],
        })["hits"]
        page = data.get("hits", [])
        hits.extend(page)
        start += len(page)
        if not page or start >= data.get("total", {}).get("value", 0) or start >= 3000:
            break
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(hits)
    budget = [int(company.get("detail_budget", 80))]
    read = unread = 0
    jobs, picked = [], []
    for h in hits:
        s = h["_source"]
        # "San Jose, US" -> "San Jose, US, United States" so the location classifier sees the country.
        locs = [f"{s.get('field_keyword_19', '')}, United States".strip(", ")]
        verdict = ctx.screen(s.get("title", ""), locs)
        if verdict:
            picked.append((verdict, h, s, locs))
    # Full pages are read for every role that can reach the README: home-location roles, and entry-level roles
    # anywhere in the US (they show as 🗽). Entry level first, home locations first, while credits are short.
    picked.sort(key=lambda t: ((t[2].get("field_keyword_18") or "") != "Entry Level", t[0] != "keep"))
    for verdict, h, s, locs in picked:
        level = s.get("field_keyword_18") or ""
        native_id = s.get("url", "").rsplit("=", 1)[-1] or h["_id"]
        desc = f"{level}. {s.get('description', '')}"
        verified = True
        if verdict == "keep" or level == "Entry Level":
            full = _detail(s.get("url", ""), native_id, ctx, budget)
            if full:
                desc, read = f"{level}. {full}", read + 1
            else:
                verified, unread = False, unread + 1
        job = Job(
            source="ibm", company=company["name"], title=s["title"].strip(), url=s.get("url", ""),
            native_id=native_id, locations=locs, description=desc, remote=s.get("field_keyword_17") == "Remote",
            grad_hint=level in ("Entry Level", "Internship") and "intern" not in s["title"].lower(),
        )
        if not verified:
            job.auth_note = UNVERIFIED
        (jobs if verdict == "keep" else ctx.market).append(job)
    ctx.stats[company["name"]].update(detail_read=read, detail_unread=unread)
    return jobs
