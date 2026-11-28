"""Eightfold 'apply/v2' career sites (Netflix explore.jobs.netflix.net and similar).

config: {ats: eightfold, host: explore.jobs.netflix.net, domain: netflix.com, location: California}
Sites on Eightfold's newer PCSX API (Microsoft, Qualcomm) use ats: microsoft with host/domain instead.
"""
from __future__ import annotations

import time

from .. import locations as loc
from ..http import get_json
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    host, domain = company["host"], company["domain"]
    jobs, start = [], 0
    while start < 2000:
        data = get_json(f"https://{host}/api/apply/v2/jobs", params={
            "domain": domain, "start": start, "num": 100,
            "location": "United States" if loc.us_wide(company["name"], ctx.profile) else company.get("location", "California"),
            "sort_by": "new"})
        rows = data.get("positions") or []
        for p in rows:
            locs = p.get("locations") or [p.get("location", "")]
            if not ctx.prefilter(p.get("name", ""), locs, company["name"]):
                continue
            jobs.append(Job(
                source="eightfold", company=company["name"], title=p["name"].strip(),
                url=p.get("canonicalPositionUrl") or f"https://{host}/careers/job/{p['id']}",
                native_id=str(p.get("display_job_id") or p["id"]), locations=locs,
                description=html_to_text(p.get("job_description", "")), posted_at=p.get("t_create"),
            ))
        start += len(rows)
        if not rows or start >= data.get("count", 0):
            break
        time.sleep(0.3)
    return jobs
