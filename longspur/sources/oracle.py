"""Oracle Recruiting Cloud (HCM) career sites: JPMorgan Chase, Oracle, Nokia, Vertiv, Digital Realty, ...

config: {ats: oracle, host: jpmc.fa.oraclecloud.com, site: CX_1001, keywords: [software, machine learning, data]}
  host/site come from the careers URL .../hcmUI/CandidateExperience/en/sites/<site>/...
  scope: us -> keyword searches across the whole site instead of the California facet; CA/TX/remote roles are
  returned and other US roles go to ctx.market, where main.py keeps the ones that post $100k+.
"""
from __future__ import annotations

import re
from datetime import datetime

from ..http import get_json
from ..models import Job
from ..text import html_to_text
from . import pmap

DEFAULT_KEYWORDS = ["software engineer", "machine learning", "data scientist", "data engineer", "AI engineer",
                    "developer", "new grad", "graduate", "associate"]


def fetch(company: dict, ctx) -> list:
    host, site = company["host"], company["site"]
    base = f"https://{host}/hcmRestApi/resources/latest"
    def search(extra: str, cap: int):
        found, offset = {}, 0
        while offset < cap:
            data = get_json(f"{base}/recruitingCEJobRequisitions", params={
                "onlyData": "true", "expand": "requisitionList.secondaryLocations",
                "finder": f"findReqs;siteNumber={site},limit=25,offset={offset},sortBy=POSTING_DATES_DESC{extra}",
            })
            items = (data.get("items") or [{}])[0]
            rows = items.get("requisitionList") or []
            for r in rows:
                found.setdefault(r["Id"], r)
            offset += 25
            if len(rows) < 25 or offset >= (items.get("TotalJobsCount") or 0):
                break
        return found

    # Prefer the site's own location facet: "CA, United States" (state level) gives every California job
    # ("TX, United States" too when Texas is enabled).
    facets = (get_json(f"{base}/recruitingCEJobRequisitions", params={
        "onlyData": "true", "finder": f"findReqs;siteNumber={site},facetsList=LOCATIONS,limit=1"}).get("items") or [{}])[0]
    states = "CA|California" + ("|TX|Texas" if ctx.profile.get("locations", {}).get("include_texas") else "")
    ca_ids = [f["Id"] for f in facets.get("locationsFacet") or []
              if re.match(rf"^({states}),", f.get("Name", ""))]
    reqs = {}
    scope_us = company.get("scope") == "us"
    for fid in ca_ids:   # every California (/ Texas) role, as before
        reqs.update(search(f",selectedLocationsFacet={fid}", int(company.get("max_jobs", 5000))))
    if scope_us or not ca_ids:  # whole-US keyword searches (scope: us), or no state facet exposed
        for kw in company.get("keywords", DEFAULT_KEYWORDS):
            reqs.update(search(f',keyword="{kw}"', int(company.get("max_per_keyword", 200))))

    def locs(r):
        out = [r.get("PrimaryLocation") or ""] + [s.get("Name", "") for s in r.get("secondaryLocations") or []]
        return [l for l in out if l]

    verdicts = {r["Id"]: (ctx.screen(r.get("Title", ""), locs(r)) if scope_us else
                          ("keep" if ctx.prefilter(r.get("Title", ""), locs(r)) else None)) for r in reqs.values()}
    candidates = [r for r in reqs.values() if verdicts[r["Id"]]]

    def detail(r):
        key = f"oracle:{host}:{r['Id']}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            d = (get_json(f"{base}/recruitingCEJobRequisitionDetails", params={
                "expand": "all", "onlyData": "true", "finder": f'ById;Id="{r["Id"]}",siteNumber={site}'}).get("items") or [{}])[0]
            text = "\n".join(html_to_text(d.get(k) or "") for k in
                             ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))
            rec = {"d": text}
            ctx.cache.put(key, **rec)
        return r, rec

    jobs = []
    for r, rec in pmap(detail, candidates[: ctx.detail_budget], workers=4):
        posted = None
        try:
            posted = datetime.fromisoformat(r["PostedDate"]).timestamp() if r.get("PostedDate") else None
        except ValueError:
            pass
        (jobs if verdicts[r["Id"]] == "keep" else ctx.market).append(Job(
            source="oracle", company=company["name"], title=r["Title"].strip(),
            url=company.get("job_url", f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{{id}}").format(id=r["Id"]),
            native_id=str(r["Id"]), locations=locs(r), description=rec["d"], posted_at=posted,
        ))
    return jobs
