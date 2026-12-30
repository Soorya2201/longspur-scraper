"""BambooHR career pages (<id>.bamboohr.com/careers)."""
from __future__ import annotations

from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def _loc(l, ats=None):
    if not any((l or {}).values()) and ats:      # some boards fill only atsLocation
        l = {"city": ats.get("city"), "state": ats.get("state") or ats.get("province"), "addressCountry": ats.get("country")}
    l = l or {}
    return ", ".join(x for x in [l.get("city"), l.get("state"), l.get("addressCountry")] if x)


def fetch(company: dict, ctx) -> list:
    sub = company["id"]
    rows = get_json(f"https://{sub}.bamboohr.com/careers/list").get("result", [])
    seen = {r["id"]: ctx.screen(r.get("jobOpeningName", ""),
                                [_loc(r.get("location"), r.get("atsLocation")) or ("Remote" if r.get("isRemote") else "")]) for r in rows}
    cands = [r for r in rows if seen[r["id"]]]            # "market" = elsewhere in the US: the 💵 / 🗽 pool

    def detail(r):
        key = f"bamboohr:{sub}:{r['id']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            jo = get_json(f"https://{sub}.bamboohr.com/careers/{r['id']}/detail").get("result", {}).get("jobOpening", {})
            rec = {"d": html_to_text(jo.get("description", ""))}
            ctx.cache.put(key, **rec)
        return r, rec

    jobs = []
    for r, rec in pmap(detail, cands[: ctx.detail_budget], workers=4):
        (jobs if seen[r["id"]] == "keep" else ctx.market).append(Job(
            source="bamboohr", company=company["name"], title=r["jobOpeningName"].strip(),
            url=f"https://{sub}.bamboohr.com/careers/{r['id']}", native_id=str(r["id"]),
            locations=[_loc(r.get("location"), r.get("atsLocation")) or ("Remote" if r.get("isRemote") else "")], description=rec["d"]))
    return jobs
