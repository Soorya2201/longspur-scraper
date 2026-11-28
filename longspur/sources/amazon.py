"""amazon.jobs search API (covers Amazon, AWS, Lab126, Zoox-adjacent teams, ...).

config: {ats: amazon, categories: [software-development, machine-learning-science, ...]}
"""
from __future__ import annotations

import time
from datetime import datetime

from .. import locations as loc
from . import skip_intern
from ..http import get_json
from ..models import Job
from ..text import html_to_text

DEFAULT_CATEGORIES = ["software-development", "machine-learning-science", "data-science", "research-science",
                      "applied-science", "solutions-architect", "systems-quality-security-engineering"]


def fetch(company: dict, ctx) -> list:
    jobs, offset = [], 0
    cats = company.get("categories", DEFAULT_CATEGORIES)
    wide = loc.us_wide(company["name"], ctx.profile)        # 💵 FAANG+: every US location
    where = {"normalized_country_code[]": "USA"} if wide else {"normalized_state_name[]": ["California"] + (
        ["Texas"] if ctx.profile.get("locations", {}).get("include_texas") else [])}
    while offset < int(company.get("max_results", 3000 if wide else 1500)):
        data = get_json("https://www.amazon.jobs/en/search.json", params={
            **where, "result_limit": 100, "offset": offset, "sort": "recent", "category[]": cats,
        })
        rows = data.get("jobs", [])
        for j in rows:
            if j.get("is_manager") or (j.get("is_intern") and skip_intern(ctx, j.get("title", ""))):
                continue
            locs = [j.get("normalized_location") or j.get("location", "")]
            if not ctx.prefilter(j.get("title", ""), locs, company["name"]):
                continue
            desc = "\n".join([
                html_to_text(j.get("description", "")),
                "Basic Qualifications", html_to_text(j.get("basic_qualifications", "")),
                "Preferred Qualifications", html_to_text(j.get("preferred_qualifications", "")),
            ])
            posted = None
            try:
                posted = datetime.strptime(" ".join(j.get("posted_date", "").split()), "%B %d, %Y").timestamp()
            except ValueError:
                pass
            jobs.append(Job(
                source="amazon", company=company["name"],
                title=j["title"].strip(), url="https://www.amazon.jobs" + j.get("job_path", ""),
                native_id=str(j.get("id_icims") or j.get("id")), locations=locs, description=desc,
                posted_at=posted, grad_hint=bool(j.get("university_job")),
            ))
        offset += 100
        if not rows or offset >= data.get("hits", 0):
            break
        time.sleep(0.3)
    return jobs
