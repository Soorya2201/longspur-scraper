"""Workable boards (apply.workable.com/<slug>): the public widget API lists every job with its description.

config: {ats: workable, id: huggingface}
"""
from __future__ import annotations

from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    data = get_json(f"https://apply.workable.com/api/v1/widget/accounts/{company['id']}", params={"details": "true"})
    rows = data.get("jobs", [])
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)
    jobs = []
    for j in rows:
        places = j.get("locations") or [{"city": j.get("city"), "region": j.get("state"), "country": j.get("country")}]
        locs = [", ".join(x for x in [p.get("city"), p.get("region"), p.get("country")] if x) for p in places]
        locs = [l for l in locs if l]
        if j.get("telecommuting"):
            locs.append(f"Remote - {j.get('country') or ''}".strip(" -"))
        verdict = ctx.screen(j.get("title", ""), locs)
        if not verdict:
            continue
        posted = None
        if j.get("published_on"):
            try:
                posted = datetime.fromisoformat(j["published_on"]).timestamp()
            except ValueError:
                pass
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="workable", company=company["name"], title=j["title"].strip(), url=j.get("url", ""),
            native_id=j["shortcode"], locations=locs, description=html_to_text(j.get("description", "")),
            posted_at=posted, remote=bool(j.get("telecommuting")),
        ))
    return jobs
