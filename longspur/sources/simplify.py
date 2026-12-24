"""SimplifyJobs/New-Grad-Positions feed: the listings.json their bot commits about every 30 minutes.

Simplify listings carry no description, so for California matches we resolve the apply URL to its
ATS (Greenhouse / Lever / Ashby / Workday API, else the page's JSON-LD) and pull the posting text,
a budgeted number per run and cached forever after.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from .. import locations as loc
from ..http import get_json, get_text
from ..models import Job, ats_identity
from ..text import html_to_text, readable_description
from . import pmap
from .jsonld import parse_jobposting

FEED = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
_ashby_boards: dict = {}
MIN_DESC = 300          # shorter than this is a title or a JS shell, not a job description: retried later
MAX_TRIES = 4
# Bump when resolve_description learns a new site: cached text that isn't a readable description is then
# fetched again (with fresh tries) instead of staying a page title forever.
RESOLVER_VERSION = 2


def _workable(u) -> str:
    """apply.workable.com/<account>/j/<shortcode>: the page is rendered by JavaScript (its HTML holds only the
    title), so read the public v2 job API instead."""
    m = re.match(r"/([^/]+)/j/([A-Za-z0-9]+)", u.path)
    if not m:
        return ""
    j = get_json(f"https://apply.workable.com/api/v2/accounts/{m.group(1)}/jobs/{m.group(2)}")
    return "\n".join(html_to_text(j.get(k) or "") for k in ("description", "requirements", "benefits"))


def _smartrecruiters(u, ident) -> str:
    m = re.match(r"/([^/]+)/", u.path)
    if not m:
        return ""
    j = get_json(f"https://api.smartrecruiters.com/v1/companies/{m.group(1)}/postings/{ident}")
    secs = ((j.get("jobAd") or {}).get("sections") or {})
    return "\n".join(html_to_text((secs.get(k) or {}).get("text") or "")
                     for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))


def _oracle_hcm(u) -> str:
    """Oracle Recruiting Cloud (…oraclecloud.com/hcmUI/CandidateExperience/<lang>/sites/<site>/job/<id>, and
    careers.oracle.com/…/job/<id>). The page is a JavaScript app whose HTML holds only the company name ("Oracle",
    "Dell", "Cummins Talent Acquisition"): read the same requisition-details API the oracle source uses."""
    m = re.search(r"/sites/([^/]+)/(?:[^/]+/)*job/(\d+)", u.path)
    if not m:
        return ""
    host, site = u.netloc, m.group(1)
    if host.endswith("careers.oracle.com"):
        host, site = "eeho.fa.us2.oraclecloud.com", "CX_45001"
    d = (get_json(f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitionDetails", params={
        "expand": "all", "onlyData": "true", "finder": f'ById;Id="{m.group(2)}",siteNumber={site}'}).get("items") or [{}])[0]
    return "\n".join(html_to_text(d.get(k) or "") for k in
                     ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr"))


def _bamboohr(u) -> str:
    m = re.match(r"/careers/(\d+)", u.path)
    if not m:
        return ""
    jo = (get_json(f"https://{u.netloc}/careers/{m.group(1)}/detail").get("result") or {}).get("jobOpening") or {}
    return html_to_text(jo.get("description") or "")


def _ultipro(url) -> str:
    """UKG Pro (recruiting*.ultipro.com …/OpportunityDetail?opportunityId=…): the posting is a JSON object passed
    to CandidateOpportunityDetail(...) in the page script; the visible HTML is an "unsupported browser" shell."""
    html = get_text(url, headers={"Accept": "text/html"})
    m = re.search(r"CandidateOpportunityDetail\((\{.*?\})\);", html, re.S)
    if not m:
        return ""
    import json
    j = json.loads(m.group(1))
    return html_to_text(j.get("Description") or "")


def _dayforce(url) -> str:
    html = get_text(url, headers={"Accept": "text/html"})
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return ""
    import json
    stack, best = [json.loads(m.group(1))], {}
    while stack:   # find the jobPostingContent object wherever the page nests it
        node = stack.pop()
        if isinstance(node, dict):
            if isinstance(node.get("jobPostingContent"), dict):
                best = node["jobPostingContent"]
                break
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return "\n".join(html_to_text(best.get(k) or "") for k in
                     ("jobDescriptionHeader", "jobDescription", "jobDescriptionFooter"))


def _rippling(u) -> str:
    m = re.match(r"/([^/]+)/jobs/([0-9a-f-]{36})", u.path)
    if not m:
        return ""
    d = get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{m.group(1)}/jobs/{m.group(2)}").get("description")
    if isinstance(d, dict):
        return "\n".join(html_to_text(v) for v in d.values() if isinstance(v, str))
    return html_to_text(d or "")


def _adp(u) -> str:
    from urllib.parse import parse_qs
    q = parse_qs(u.query)
    cid, jid = (q.get("cid") or [""])[0], (q.get("jobId") or [""])[0]
    if not (cid and jid):
        return ""
    j = get_json(f"https://workforcenow.adp.com/mascsr/default/careercenter/public/events/staffing/v1/job-requisitions/{jid}",
                 params={"cid": cid, "lang": "en_US"})
    return html_to_text(j.get("requisitionDescription") or "")


def _ukg_ready(u) -> str:
    """UKG Ready (secureN.saashr.com/ta/<company>.careers?ShowJob=<id>): a JavaScript page titled "Career Search"."""
    from urllib.parse import parse_qs
    m = re.match(r"/ta/(\d+)\.careers", u.path)
    jid = (parse_qs(u.query).get("ShowJob") or [""])[0]
    if not (m and jid):
        return ""
    j = get_json(f"https://{u.netloc}/ta/rest/ui/recruitment/companies/%7C{m.group(1)}/job-requisitions/{jid}",
                 params={"lang": "en-US"})
    return "\n".join(html_to_text(j.get(k) or "") for k in ("job_description", "job_requirement"))


def _taleo(url) -> str:
    from .taleo import description
    return description(get_text(url, headers={"Accept": "text/html"}))


def _icims(u) -> str:
    from .icims import parse_job
    m = re.match(r"/jobs/(\d+)", u.path)
    if not m:
        return ""
    return (parse_job(get_text(f"https://{u.netloc}/jobs/{m.group(1)}/job", params={"in_iframe": 1})) or {}).get("d", "")


def resolve_description(url: str) -> str:
    ident = ats_identity(url)
    u = urlparse(url)
    if ident and ident[0] == "greenhouse":
        m = re.search(r"greenhouse\.io/(?:embed/job_app\?for=)?([^/?]+)", url)
        board = m.group(1) if m and "greenhouse.io" in u.netloc else None
        if board:
            j = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{ident[1]}")
            return html_to_text(j.get("content", ""))
    if ident and ident[0] == "lever":
        site = u.path.strip("/").split("/")[0]
        p = get_json(f"https://api.lever.co/v0/postings/{site}/{ident[1]}")
        parts = [p.get("descriptionPlain", "")]
        for b in p.get("lists", []):
            parts += [b.get("text", ""), html_to_text(b.get("content", ""))]
        return "\n".join(parts + [p.get("additionalPlain", "")])
    if ident and ident[0] == "ashby":
        org = u.path.strip("/").split("/")[0]
        if org not in _ashby_boards:
            _ashby_boards[org] = {j["id"]: j for j in get_json(f"https://api.ashbyhq.com/posting-api/job-board/{org}").get("jobs", [])}
        j = _ashby_boards[org].get(ident[1])
        return (j or {}).get("descriptionPlain", "")
    if u.netloc == "apply.workable.com":
        return _workable(u)
    host = u.netloc.lower()
    if ("oraclecloud.com" in host or host.endswith("careers.oracle.com")) and "/job/" in u.path:
        return _oracle_hcm(u)
    if host.endswith(".bamboohr.com"):
        return _bamboohr(u)
    if host.endswith("ultipro.com") and "OpportunityDetail" in u.path:
        return _ultipro(url)
    if host.endswith("dayforcehcm.com"):
        return _dayforce(url)
    if host == "ats.rippling.com":
        return _rippling(u)
    if host == "workforcenow.adp.com":
        return _adp(u)
    if host.endswith(".saashr.com"):
        return _ukg_ready(u)
    if host.endswith(".taleo.net") and "jobdetail" in u.path:
        return _taleo(url)
    if host.endswith(".icims.com"):
        return _icims(u)
    if host.endswith(".breezy.hr") and u.path.endswith("/apply"):   # the apply form has no posting text
        url = url.split("?")[0][: -len("/apply")]
    if ident and ident[0] == "smartrecruiters" and u.netloc.endswith("smartrecruiters.com"):
        return _smartrecruiters(u, ident[1])
    if "myworkdayjobs.com" in u.netloc:
        tenant = u.netloc.split(".")[0]
        path = re.sub(r"^/(?:[a-z]{2}-[A-Z]{2}/)?", "/", u.path)
        site, _, rest = path.strip("/").partition("/")
        info = get_json(f"https://{u.netloc}/wday/cxs/{tenant}/{site}/{rest}", headers={"Accept": "application/json"})
        return html_to_text((info.get("jobPostingInfo") or {}).get("jobDescription", ""))
    html = get_text(url, headers={"Accept": "text/html"})
    jp = parse_jobposting(html)
    if jp:
        return html_to_text(jp.get("description", ""))
    return html_to_text(html)[:20000] if len(html) < 2_000_000 else ""


def fetch(company: dict, ctx) -> list:
    listings = get_json(company.get("feed", FEED), timeout=60)
    max_age = int(ctx.profile.get("limits", {}).get("max_age_days", 120)) * 86400
    now = time.time()
    picked = []
    for l in listings:
        if not (l.get("active") and l.get("is_visible", True)):
            continue
        if now - (l.get("date_posted") or 0) > max_age:
            continue
        # "market": a US role outside CA / TX / remote. Its description is fetched too, so main.py's 💵 rule
        # can keep it when the posted pay reaches $100k (without it those were dropped before pay was read).
        seen = ctx.screen(l.get("title", ""), l.get("locations") or [])
        if not seen or (seen == "market" and not loc.us_pool_on(ctx.profile)):
            continue
        l["_wanted"] = seen == "keep"
        picked.append(l)

    budget = int(ctx.profile.get("limits", {}).get("simplify_description_budget", 150))
    def needs(l):   # never fetched, or fetched but not a readable description (retried up to MAX_TRIES runs;
        # a newer resolver gets fresh tries, since it may now read a site that only gave a page title before)
        rec = ctx.cache.get(f"simplify:{l['id']}") or {}
        if readable_description(rec.get("d") or ""):
            return False
        tries = rec.get("tries", 0) if rec.get("v", 1) >= RESOLVER_VERSION else 0
        return tries < MAX_TRIES

    todo = sorted((l for l in picked if needs(l)),
                  key=lambda l: (not l["_wanted"], -(l.get("date_posted") or 0)))[:budget]   # CA/TX/remote, then newest

    def describe(l):
        try:
            text = resolve_description(l["url"])
        except Exception:
            text = ""
        old = ctx.cache.get(f"simplify:{l['id']}") or {}
        tries = old.get("tries", 0) if old.get("v", 1) >= RESOLVER_VERSION else 0
        if not readable_description(text) and readable_description(old.get("d") or ""):
            text = old["d"]     # never replace a good description with a worse one
        ctx.cache.put(f"simplify:{l['id']}", d=text or " ", tries=tries + 1, v=RESOLVER_VERSION)
        return True

    pmap(describe, todo, workers=8)

    jobs = []
    for l in picked:
        rec = ctx.cache.get(f"simplify:{l['id']}") or {}
        jobs.append(Job(
            source="simplify", company=l.get("company_name", "").strip(), title=l.get("title", "").strip(),
            url=l.get("url", ""), native_id=l["id"], locations=l.get("locations") or [],
            description=(rec.get("d") or "").strip(), posted_at=l.get("date_posted"), via_simplify=True,
            sponsorship=l.get("sponsorship", ""),
        ))
    ctx.stats.setdefault(company["name"], {})["descriptions_pending"] = sum(
        1 for l in picked if needs(l))
    return jobs
