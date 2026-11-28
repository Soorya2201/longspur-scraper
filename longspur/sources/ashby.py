from __future__ import annotations

from datetime import datetime

from ..http import get_json
from . import skip_intern
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    org = company["id"]
    data = get_json(f"https://api.ashbyhq.com/posting-api/job-board/{org}", params={"includeCompensation": "true"})
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(data.get("jobs", []))
    jobs = []
    for j in data.get("jobs", []):
        if j.get("isListed") is False or ((j.get("employmentType") or "").lower() == "intern"
                                          and skip_intern(ctx, j.get("title", ""))):
            continue
        locs = [j.get("location", "")] + [s.get("location", "") for s in j.get("secondaryLocations", [])]
        addr = ((j.get("address") or {}).get("postalAddress") or {})
        if addr.get("addressLocality"):
            locs.append(", ".join(x for x in [addr.get("addressLocality"), addr.get("addressRegion")] if x))
        locs = [l for l in locs if l]
        verdict = ctx.screen(j.get("title", ""), locs)
        if not verdict:
            continue
        posted = None
        if j.get("publishedAt"):
            try:
                posted = datetime.fromisoformat(j["publishedAt"].replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        comp = (j.get("compensation") or {}).get("compensationTierSummary") or ""
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="ashby", company=company["name"], title=j["title"].strip(), url=j.get("jobUrl", ""),
            native_id=j["id"], locations=locs,
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml", "")),
            posted_at=posted, remote=bool(j.get("isRemote")), salary=comp,
        ))
    return jobs
