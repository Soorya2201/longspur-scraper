from __future__ import annotations

from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def fetch(company: dict, ctx) -> list:
    cid = company["id"]
    base = f"https://api.smartrecruiters.com/v1/companies/{cid}/postings"
    postings, offset = [], 0
    while True:
        page = get_json(base, params={"limit": 100, "offset": offset, "country": "us"})
        content = page.get("content", [])
        postings.extend(content)
        offset += 100
        if not content or offset >= page.get("totalFound", 0):
            break

    def locstr(p):
        l = p.get("location") or {}
        return ", ".join(x for x in [l.get("city"), l.get("region"), l.get("country", "").upper()] if x)

    # the API already returns US postings only: CA/TX/remote -> jobs, the rest of the US -> the 💵 pool
    verdicts = {p["id"]: ctx.screen(p.get("name", ""), [locstr(p)]) for p in postings}
    candidates = [p for p in postings if verdicts[p["id"]]]

    def detail(p):
        key = f"smartrecruiters:{p['id']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            d = get_json(f"{base}/{p['id']}")
            secs = (d.get("jobAd") or {}).get("sections") or {}
            text = "\n".join(html_to_text((secs.get(k) or {}).get("text", ""))
                             for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))
            rec = {"d": text, "url": d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{cid}/{p['id']}"}
            ctx.cache.put(key, **rec)
        return p, rec

    jobs = []
    for p, rec in pmap(detail, candidates[: ctx.detail_budget * 3]):
        posted = None
        if p.get("releasedDate"):
            try:
                posted = datetime.fromisoformat(p["releasedDate"].replace("Z", "+00:00")).timestamp()
            except ValueError:
                pass
        (jobs if verdicts[p["id"]] == "keep" else ctx.market).append(Job(
            source="smartrecruiters", company=company["name"], title=p["name"].strip(), url=rec["url"],
            native_id=str(p["id"]), locations=[locstr(p)], description=rec["d"], posted_at=posted,
            remote=bool((p.get("location") or {}).get("remote")),
        ))
    return jobs
