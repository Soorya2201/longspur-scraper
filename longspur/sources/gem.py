"""Gem job boards (jobs.gem.com/<slug>): public API in Greenhouse's job-board format.

config: {ats: gem, id: groq}
"""
from __future__ import annotations

from ..http import get_json
from . import skip_intern
from ..models import Job
from ..text import html_to_text
from .greenhouse import _ts


def fetch(company: dict, ctx) -> list:
    rows = get_json(f"https://api.gem.com/job_board/v0/{company['id']}/job_posts/")
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)
    jobs = []
    for j in rows:
        if (j.get("employment_type") or "").lower() in ("intern", "internship") and skip_intern(ctx, j.get("title", "")):
            continue
        locs = [(j.get("location") or {}).get("name", "")]
        locs += [o.get("name") or "" for o in j.get("offices", [])]
        locs = [l for l in locs if l]
        if j.get("location_type") == "remote":
            locs.append("Remote")
        verdict = ctx.screen(j.get("title", ""), locs)
        if not verdict:
            continue
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="gem", company=company["name"], title=j["title"].strip(), url=j.get("absolute_url", ""),
            native_id=str(j["id"]), locations=locs,
            description=j.get("content_plain") or html_to_text(j.get("content", "")),
            posted_at=_ts(j.get("first_published_at")) or _ts(j.get("created_at")),
            remote=j.get("location_type") == "remote",
        ))
    return jobs
