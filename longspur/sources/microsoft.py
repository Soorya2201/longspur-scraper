"""Eightfold PCSX career sites (Microsoft's apply.careers.microsoft.com, and others on the same platform).

config: {ats: microsoft, host: apply.careers.microsoft.com, domain: microsoft.com, location: California}
"""
from __future__ import annotations

import time

from .. import locations as loc
from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def fetch(company: dict, ctx) -> list:
    host = company.get("host", "apply.careers.microsoft.com")
    domain = company.get("domain", "microsoft.com")
    jobs_raw, start = [], 0
    wide = loc.us_wide(company["name"], ctx.profile)        # 💵 FAANG+: every US location
    searches = [(w, "") for w in (["United States"] if wide else company.get("locations", ["California"]))]
    if not wide and loc.new_grad_cfg(ctx.profile):
        # 🗽 new-grad roles in every other US state too (the prefilter keeps only new-grad titles there)
        searches += [("United States", q) for q in loc.NEW_GRAD_QUERIES]
    for where, query in searches:
        start = 0
        while True:
            try:
                data = get_json(f"https://{host}/api/pcsx/search",
                                params={"domain": domain, "query": query, "location": where, "start": start,
                                        "sort_by": "timestamp"})["data"]
            except Exception:
                if not query:
                    raise
                break                     # a failed extra 🗽 search must not lose the CA / TX roles
            positions = data.get("positions", [])
            jobs_raw.extend(positions)
            start += len(positions)
            if not positions or start >= data.get("count", 0) or start >= (300 if query else 5000):
                break
            time.sleep(0.4)  # this host rate-limits bursts hard

    seen, candidates = set(), []
    for p in jobs_raw:
        if p["id"] in seen:
            continue
        seen.add(p["id"])
        locs = p.get("standardizedLocations") or p.get("locations") or []
        if ctx.prefilter(p.get("name", ""), locs, company["name"]):
            candidates.append(p)

    def detail(p):
        key = f"eightfold:{domain}:{p['id']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            d = get_json(f"https://{host}/api/pcsx/position_details",
                         params={"position_id": p["id"], "domain": domain, "hl": "en"})["data"]
            rec = {"d": html_to_text(d.get("jobDescription", "")),
                   "url": d.get("publicUrl") or f"https://{host}/careers/job/{p['id']}"}
            ctx.cache.put(key, **rec)
            time.sleep(0.3)
        return p, rec

    jobs = []
    for p, rec in pmap(detail, candidates[: ctx.detail_budget], workers=2):
        jobs.append(Job(
            source="eightfold", company=company["name"], title=p["name"].strip(), url=rec["url"],
            native_id=str(p.get("displayJobId") or p["id"]),
            locations=p.get("standardizedLocations") or p.get("locations") or [],
            description=rec["d"], posted_at=p.get("postedTs") or p.get("creationTs"),
            remote=(p.get("workLocationOption") == "remote"),
        ))
    return jobs
