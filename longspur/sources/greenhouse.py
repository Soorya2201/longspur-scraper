from __future__ import annotations

from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text


def _ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fetch(company: dict, ctx) -> list:
    board = company["id"]
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs", params={"content": "true"})
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(data.get("jobs", []))
    jobs = []
    for j in data.get("jobs", []):
        locs = [(j.get("location") or {}).get("name", "")]
        locs += [o.get("location") or o.get("name") or "" for o in j.get("offices", [])]
        locs = [l for l in locs if l]
        verdict = ctx.screen(j.get("title", ""), locs)
        if not verdict:
            continue
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="greenhouse", company=company["name"], title=j["title"].strip(), url=j.get("absolute_url", ""),
            native_id=str(j["id"]), locations=locs, description=html_to_text(j.get("content", "")),
            posted_at=_ts(j.get("first_published")) or _ts(j.get("updated_at")),
        ))
    return jobs
