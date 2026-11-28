"""BambooHR career pages (<id>.bamboohr.com/careers)."""
from __future__ import annotations

from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def _loc(l):
    l = l or {}
    return ", ".join(x for x in [l.get("city"), l.get("state"), l.get("addressCountry")] if x)


def fetch(company: dict, ctx) -> list:
    sub = company["id"]
    rows = get_json(f"https://{sub}.bamboohr.com/careers/list").get("result", [])
    cands = [r for r in rows if ctx.prefilter(r.get("jobOpeningName", ""),
                                               [_loc(r.get("location")) or ("Remote" if r.get("isRemote") else "")])]

    def detail(r):
        key = f"bamboohr:{sub}:{r['id']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            jo = get_json(f"https://{sub}.bamboohr.com/careers/{r['id']}/detail").get("result", {}).get("jobOpening", {})
            rec = {"d": html_to_text(jo.get("description", ""))}
            ctx.cache.put(key, **rec)
        return r, rec

    return [Job(source="bamboohr", company=company["name"], title=r["jobOpeningName"].strip(),
                url=f"https://{sub}.bamboohr.com/careers/{r['id']}", native_id=str(r["id"]),
                locations=[_loc(r.get("location"))], description=rec["d"])
            for r, rec in pmap(detail, cands[: ctx.detail_budget], workers=4)]
