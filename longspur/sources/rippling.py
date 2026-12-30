"""Rippling ATS boards (ats.rippling.com/<slug>), list and descriptions from the public job-board API.

The job web pages answer 403 to crawlers (found 2026-12-30: every role whose description wasn't cached was lost
silently), so descriptions come from the same API as the list.
"""
from __future__ import annotations

from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def _posted(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def fetch(company: dict, ctx) -> list:
    base = f"https://api.rippling.com/platform/api/ats/v1/board/{company['id']}/jobs"
    rows = {}
    for r in get_json(base):                     # a role open in several places is listed once per place
        rows.setdefault(r["uuid"], {**r, "locs": []})["locs"].append((r.get("workLocation") or {}).get("label", ""))
    seen = {u: ctx.screen(r.get("name", ""), r["locs"]) for u, r in rows.items()}
    cands = [r for u, r in rows.items() if seen[u]]          # "market" = elsewhere in the US: the 💵 / 🗽 pool

    def detail(r):
        key = f"rippling:{r['uuid']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            d = get_json(f"{base}/{r['uuid']}")
            desc = d.get("description") or {}
            parts = [desc.get("role"), desc.get("company")] if isinstance(desc, dict) else [desc]
            rec = {"d": "\n".join(html_to_text(p) for p in parts if p), "posted": _posted(d.get("createdOn"))}
            ctx.cache.put(key, **rec)
        return r, rec

    jobs = []
    for r, rec in pmap(detail, cands[: ctx.detail_budget], workers=3):
        (jobs if seen[r["uuid"]] == "keep" else ctx.market).append(Job(
            source="rippling", company=company["name"], title=r["name"].strip(), url=r["url"], native_id=r["uuid"],
            locations=[l for l in r["locs"] if l], description=rec["d"], posted_at=rec.get("posted")))
    return jobs
