"""TikTok careers API (lifeattiktok.com). Descriptions and requirements come inline.

config: {ats: tiktok, location_codes: [CT_1103355, CT_75, CT_94]}   # San Jose, San Francisco, Los Angeles
"""
from __future__ import annotations

import time

from ..http import post_json
from . import skip_intern
from ..models import Job

API = "https://api.lifeattiktok.com/api/v1/public/supplier/search/job/posts"


def fetch(company: dict, ctx) -> list:
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "website-path": company.get("website_path", "tiktok")}
    jobs, offset = [], 0
    while offset < 10000:
        data = post_json(API, {"keyword": "", "limit": 100, "offset": offset,
                               "location_code_list": company.get("location_codes", ["CT_1103355", "CT_75", "CT_94"])},
                         headers=headers)["data"]
        rows = data.get("job_post_list") or []
        for p in rows:
            if (p.get("recruit_type") or {}).get("en_name", "").lower().startswith("intern") \
                    and skip_intern(ctx, p.get("title", "")):
                continue
            ci = p.get("city_info") or {}
            state = ((ci.get("parent") or {}).get("en_name")) or ""
            locs = [", ".join(x for x in [ci.get("en_name"), state] if x)]
            if not ctx.prefilter(p.get("title", ""), locs):
                continue
            jobs.append(Job(
                source="tiktok", company=company["name"], title=p["title"].strip(),
                url=f"https://lifeattiktok.com/search/{p['id']}", native_id=str(p["id"]), locations=locs,
                description=f"{p.get('description', '')}\n\nQualifications\n{p.get('requirement', '')}",
            ))
        offset += 100
        if not rows or offset >= data.get("count", 0):
            break
        time.sleep(0.2)
    return jobs
