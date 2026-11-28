"""a16z speedrun talent network (speedrun-talent-network.com/jobs): job board across the a16z portfolio
plus the wider market, with lots of AI new-grad roles. Cloudflare-protected, so it goes through Firecrawl
(needs FIRECRAWL_API_KEY) and refreshes every `every_hours`.

Each search page lists cards as  "Title / Company · Location · Full Time / $comp  Apply →(url)", which is
enough for the title + location filters. Descriptions are scraped for survivors (cached, budgeted).

config: {ats: speedrun, queries: ["new grad", ...], every_hours: 6, detail_budget: 25}
"""
from __future__ import annotations

import re
import time
from urllib.parse import quote_plus

from .. import locations as loc
from ..models import Job
from .firecrawl import CreditBudget, _scrape, configure, due

BASE = "https://speedrun-talent-network.com/jobs"
CARD = re.compile(r"\[!\[[^\]]*\]\([^)]*\)(?P<body>[^\]]*?)\]\((?P<url>https://speedrun-talent-network\.com/jobs/[a-z0-9-]+)\)")


def parse_cards(md: str) -> dict:
    """{url: {title, company, location, salary}}; card lines are separated by markdown '\\' line breaks."""
    cards = {}
    for m in CARD.finditer(md):
        lines = [ln.strip() for ln in re.split(r"(?:\\|\n)+", m.group("body")) if ln.strip()]
        if len(lines) < 2:
            continue
        parts = [p.strip() for p in lines[1].split("·")]
        rest = " ".join(lines[2:])
        cards[m.group("url")] = {
            "title": lines[0], "company": parts[0], "location": parts[1] if len(parts) > 1 else "",
            "salary": (re.search(r"\$[\dkK.]+(?:\s*-\s*\$[\dkK.]+)?", rest) or [""])[0],
        }
    return cards
DEFAULT_QUERIES = ["new grad", "new graduate", "entry level", "early career", "university graduate",
                   "machine learning new grad", "software engineer new grad", "member of technical staff new grad"]


def fetch(company: dict, ctx) -> list:
    import os
    if not os.environ.get("FIRECRAWL_API_KEY"):
        raise RuntimeError("FIRECRAWL_API_KEY not set (needed for speedrun-talent-network.com)")
    state_key = "speedrun-state"
    state = ctx.cache.get(state_key) or {}
    configure(ctx)
    queries = company.get("queries", DEFAULT_QUERIES)
    if not due(state, company, len(queries) + int(company.get("detail_budget", 25)) / 2):
        return [Job(**j) for j in state["jobs"]]

    cards = {}
    try:
        for q in queries:
            md = _scrape(f"{BASE}?q={quote_plus(q)}&scope=everywhere", ["markdown"]).get("markdown", "")
            for url, c in parse_cards(md).items():
                cards.setdefault(url, c)
    except CreditBudget:                       # today's credits are spent: keep the last result, retry later
        return [Job(**j) for j in state.get("jobs", [])]

    budget = int(company.get("detail_budget", 25))
    jobs = []
    for url, c in cards.items():
        if not ctx.prefilter(c["title"], [c["location"]]):
            continue
        key = f"speedrun:{url}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            if budget <= 0:
                continue
            budget -= 1
            try:
                rec = {"d": _scrape(url, ["markdown"]).get("markdown", "")[:30000]}
            except CreditBudget:
                budget = 0
                continue
            ctx.cache.put(key, **rec)
        jobs.append(Job(source="speedrun", company=c["company"], title=c["title"], url=url, native_id=url,
                        locations=[c["location"]], description=rec["d"], salary=c["salary"],
                        grad_hint=bool(re.search(r"new grad|graduate|early career|entry", c["title"], re.I))))
    ctx.cache.put(state_key, at=time.time(), jobs=[j.to_dict() for j in jobs])
    return jobs
