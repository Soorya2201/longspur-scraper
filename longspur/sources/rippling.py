"""Rippling ATS boards (ats.rippling.com/<slug>). Descriptions come from each job page's JSON-LD."""
from __future__ import annotations

from ..http import get_json, get_text
from ..models import Job
from ..text import html_to_text
from . import pmap
from .jsonld import parse_jobposting


def fetch(company: dict, ctx) -> list:
    slug = company["id"]
    rows = get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
    cands = [r for r in rows if ctx.prefilter(r.get("name", ""), [(r.get("workLocation") or {}).get("label", "")])]

    def detail(r):
        key = f"rippling:{r['uuid']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            html = get_text(r["url"], headers={"Accept": "text/html"})
            jp = parse_jobposting(html)
            rec = {"d": html_to_text(jp.get("description", "")) if jp else html_to_text(html)[:15000]}
            ctx.cache.put(key, **rec)
        return r, rec

    return [Job(source="rippling", company=company["name"], title=r["name"].strip(), url=r["url"], native_id=r["uuid"],
                locations=[(r.get("workLocation") or {}).get("label", "")], description=rec["d"])
            for r, rec in pmap(detail, cands[: ctx.detail_budget], workers=4)]
