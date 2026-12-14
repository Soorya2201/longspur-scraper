"""Jibe (iCIMS) career sites with a public /api/jobs endpoint: AMD, Keysight, ...

config: {ats: jibe, host: careers.amd.com, locations: [California, Texas], job_url: "https://careers.amd.com/careers-home/jobs/{slug}"}
optional keywords: "epsilon" narrows a shared multi-brand site to one brand.
"""
from __future__ import annotations

import time
from datetime import datetime

from .. import locations as loc
from ..http import get_json
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    jobs, seen = [], set()
    searches = [(where, None) for where in company.get("locations") or [company.get("location", "California")]]
    if loc.new_grad_cfg(ctx.profile) and not company.get("keywords"):
        # 🗽 new-grad roles in every other US state too (the prefilter keeps only new-grad titles there)
        searches += [("United States", q) for q in loc.NEW_GRAD_QUERIES]
    for where, query in searches:
        try:
            got = _fetch_location(company, ctx, where, query)
        except Exception:
            if query is None:
                raise
            continue                      # a failed extra 🗽 search must not lose the CA / TX roles
        for j in got:
            if j.native_id not in seen:
                seen.add(j.native_id)
                jobs.append(j)
    return jobs


def _fetch_location(company: dict, ctx, where: str, query=None) -> list:
    host = company["host"]
    jobs, page = [], 1
    while page <= (3 if query else int(company.get("max_pages", 40))):
        params = {"page": page, "limit": 100, "location": where, "stretch": "0",
                  "sortBy": "posted_date", "descending": "true"}
        if company.get("keywords"):  # shared multi-brand sites (Publicis -> Epsilon)
            params["keywords"] = company["keywords"]
        if query:
            params["keywords"] = query
        data = get_json(f"https://{host}/api/jobs", params=params)
        rows = data.get("jobs") or []
        for row in rows:
            j = row.get("data", {})
            locs = [j.get("full_location") or ", ".join(x for x in [j.get("city"), j.get("state"), j.get("country")] if x)]
            locs += [l.get("full_location", "") if isinstance(l, dict) else str(l) for l in j.get("additional_locations") or []]
            locs = [l for l in locs if l]
            if not ctx.prefilter(j.get("title", ""), locs):
                continue
            posted = None
            try:
                posted = datetime.fromisoformat((j.get("posted_date") or "")[:19]).timestamp()
            except ValueError:
                pass
            desc = "\n".join(html_to_text(j.get(k) or "") for k in ("description", "qualifications", "responsibilities"))
            slug = j.get("slug") or j.get("req_id")
            jobs.append(Job(
                source="jibe", company=company["name"], title=j["title"].strip(),
                url=company.get("job_url", f"https://{host}/jobs/{{slug}}").format(slug=slug),
                native_id=str(j.get("req_id") or slug), locations=locs, description=desc, posted_at=posted,
            ))
        if len(rows) < 100 or page * 100 >= data.get("totalCount", 0):
            break
        page += 1
        time.sleep(0.2)
    return jobs
