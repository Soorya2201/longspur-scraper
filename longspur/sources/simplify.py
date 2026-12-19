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
from ..text import html_to_text
from . import pmap
from .jsonld import parse_jobposting

FEED = "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json"
_ashby_boards: dict = {}
MIN_DESC = 300          # shorter than this is a title or a JS shell, not a job description: retried later
MAX_TRIES = 4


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
    def needs(l):   # never fetched, or fetched but too short to score on (retried up to MAX_TRIES runs)
        rec = ctx.cache.get(f"simplify:{l['id']}") or {}
        return len((rec.get("d") or "").strip()) < MIN_DESC and rec.get("tries", 0) < MAX_TRIES

    todo = sorted((l for l in picked if needs(l)),
                  key=lambda l: (not l["_wanted"], -(l.get("date_posted") or 0)))[:budget]   # CA/TX/remote, then newest

    def describe(l):
        try:
            text = resolve_description(l["url"])
        except Exception:
            text = ""
        ctx.cache.put(f"simplify:{l['id']}", d=text or " ", tries=(ctx.cache.get(f"simplify:{l['id']}") or {}).get("tries", 0) + 1)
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
