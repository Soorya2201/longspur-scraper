"""Atlassian careers: one JSON endpoint returns every listing (titles, locations, full descriptions).

config: {ats: atlassian}
"""
from __future__ import annotations

from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    rows = get_json("https://www.atlassian.com/endpoint/careers/listings")
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)
    jobs = []
    for j in rows:
        locs = [l.strip() for l in j.get("locations", []) if l and l.strip()]
        verdict = ctx.screen(j.get("title", ""), locs)
        if not verdict:
            continue
        post = j.get("portalJobPost") or {}
        posted = None
        try:
            posted = datetime.strptime(post.get("updatedDate", ""), "%Y-%m-%d %I:%M %p").timestamp()
        except ValueError:
            pass
        text = "\n".join(html_to_text(j.get(k) or "") for k in ("overview", "responsibilities", "qualifications"))
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="atlassian", company=company["name"], title=j["title"].strip(),
            url=f"https://www.atlassian.com/company/careers/details/{j['id']}", native_id=str(j["id"]),
            locations=locs, description=text, posted_at=posted,
            remote=any("remote" in l.lower() for l in locs),
        ))
    return jobs
