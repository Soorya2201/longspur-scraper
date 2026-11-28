"""Application-form questions per job, so the resume builder can draft answers and cover letters.

Each job gets an `application` block:
  {
    "status": "ok" | "unavailable" | "error",
    "source": "greenhouse" | "lever" | "ashby" | ...,
    "apply_url": "...",
    "cover_letter": "required" | "optional" | "not_asked" | "unknown",
    "questions": [{"label", "required", "type", "options", "kind"}],   # kind: profile | custom | eeo
    "custom_question_count": N, "fetched_at": "...", "note": "..."
  }

Add a new ATS by writing fetch_<ats>(url, ident, company_cfg) and registering it in FETCHERS.
Results are cached (data/cache) and refreshed weekly; first-time fetches are budgeted per scan.
"""
from __future__ import annotations

import re
import threading
import time
from datetime import datetime, timezone
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from .http import get_json, get_text, post_json
from .models import ats_identity
from .sources import pmap

REFRESH_DAYS = 7
PROFILE = re.compile(r"^(first name|last name|full name|name|preferred (first )?name|email|phone|resume|resume/cv|cv|"
                     r"linkedin|github|portfolio|website|personal website|current location|location|city|"
                     r"current company|twitter|x \(twitter\))\b", re.I)
COVER = re.compile(r"cover letter", re.I)


def _kind(label: str) -> str:
    return "profile" if PROFILE.search(label.strip()) else "custom"


def _cover_status(questions, extra_optional=False):
    for q in questions:
        if COVER.search(q["label"]):
            return "required" if q["required"] else "optional"
    return "optional" if extra_optional else "not_asked"


# ---------------- per-ATS fetchers ----------------

def fetch_greenhouse(url, ident, cfg):
    board = None
    u = urlparse(url)
    if "greenhouse.io" in u.netloc:
        m = re.match(r"/(?:embed/job_app\?for=)?([^/?]+)", u.path)
        board = m.group(1) if m else None
    if not board and cfg and cfg.get("ats") == "greenhouse":
        board = cfg["id"]
    if not board:
        return {"status": "unavailable", "note": "Greenhouse board token not found in the job URL"}
    d = get_json(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{ident[1]}", params={"questions": "true"})
    qs = []
    for q in d.get("questions") or []:
        fields = q.get("fields") or []
        qs.append({
            "label": q.get("label", "").strip(), "required": bool(q.get("required")),
            "type": "/".join(f.get("type", "") for f in fields),
            "options": [v.get("label") for f in fields for v in (f.get("values") or [])],
            "kind": "profile" if any(f.get("name") in ("first_name", "last_name", "email", "phone", "resume",
                                                         "resume_text") for f in fields) else _kind(q.get("label", "")),
        })
        if any(f.get("name") == "cover_letter" for f in fields):
            qs[-1]["label"] = qs[-1]["label"] or "Cover Letter"
    for q in d.get("location_questions") or []:
        qs.append({"label": q.get("label", ""), "required": bool(q.get("required")), "type": "location",
                   "options": [], "kind": "profile"})
    for block in d.get("compliance") or []:
        for q in block.get("questions") or []:
            qs.append({"label": q.get("label", ""), "required": bool(q.get("required")),
                       "type": "/".join(f.get("type", "") for f in q.get("fields") or []),
                       "options": [v.get("label") for f in q.get("fields") or [] for v in (f.get("values") or [])],
                       "kind": "eeo"})
    return {"status": "ok", "source": "greenhouse", "apply_url": d.get("absolute_url") or url,
            "questions": qs, "cover_letter": _cover_status(qs)}


def fetch_lever(url, ident, cfg):
    u = urlparse(url)
    site = u.path.strip("/").split("/")[0]
    apply_url = f"https://jobs.lever.co/{site}/{ident[1]}/apply"
    soup = BeautifulSoup(get_text(apply_url, headers={"Accept": "text/html"}), "html.parser")
    qs = []
    for li in soup.select("li.application-question"):
        lab = li.select_one(".application-label")
        if not lab:
            continue
        raw = lab.get_text(" ", strip=True)
        required = "✱" in raw or bool(li.select_one(".required"))
        label = raw.replace("✱", "").strip()
        field = li.select_one(".application-field") or li
        if field.select("input[type=radio]"):
            typ, opts = "radio", [x.get_text(" ", strip=True) for x in field.select("label")]
        elif field.select("input[type=checkbox]"):
            typ, opts = "checkbox", [x.get_text(" ", strip=True) for x in field.select("label")]
        elif field.select("select"):
            typ, opts = "select", [o.get_text(strip=True) for o in field.select("option") if o.get("value")]
        elif field.select("textarea"):
            typ, opts = "textarea", []
        elif field.select("input[type=file]"):
            typ, opts = "file", []
        else:
            typ, opts = "text", []
        qs.append({"label": label, "required": required, "type": typ, "options": [o for o in opts if o][:30],
                   "kind": _kind(label)})
    has_comments = bool(soup.select_one("textarea[name=comments]"))
    if has_comments:
        qs.append({"label": "Additional information (cover letter or anything else)", "required": False,
                   "type": "textarea", "options": [], "kind": "custom"})
    return {"status": "ok", "source": "lever", "apply_url": apply_url, "questions": qs,
            "cover_letter": _cover_status(qs, extra_optional=has_comments)}


ASHBY_QUERY = ("query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { "
               "jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) "
               "{ id applicationForm { sections { title fieldEntries { field isRequired } } } } }")


_ASHBY_LANE = threading.Semaphore(2)  # Ashby's form endpoint rate-limits bursts


def fetch_ashby(url, ident, cfg):
    org = urlparse(url).path.strip("/").split("/")[0]
    with _ASHBY_LANE:
        time.sleep(0.4)
        d = _ashby_form(org, ident[1])
    return _ashby_parse(d, org, ident)


def _ashby_form(org, posting_id):
    return post_json("https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting",
                  {"operationName": "ApiJobPosting", "query": ASHBY_QUERY,
                   "variables": {"organizationHostedJobsPageName": org, "jobPostingId": posting_id}},
                  headers={"Content-Type": "application/json"})


def _ashby_parse(d, org, ident):
    posting = (d.get("data") or {}).get("jobPosting")
    if not posting:
        return {"status": "unavailable", "note": "Ashby returned no application form"}
    qs = []
    for sec in (posting.get("applicationForm") or {}).get("sections") or []:
        for fe in sec.get("fieldEntries") or []:
            f = fe.get("field") or {}
            label = f.get("title") or f.get("path") or ""
            qs.append({"label": label, "required": bool(fe.get("isRequired")), "type": f.get("type", ""),
                       "options": [v.get("label") for v in (f.get("selectableValues") or [])],
                       "kind": "eeo" if re.search(r"gender|race|ethnicit|veteran|disabilit", label, re.I) else _kind(label)})
    return {"status": "ok", "source": "ashby", "apply_url": f"https://jobs.ashbyhq.com/{org}/{ident[1]}/application",
            "questions": qs, "cover_letter": _cover_status(qs)}


FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby}
UNSUPPORTED_NOTES = {
    "workday": "Workday shows its questions only after sign-in",
    "smartrecruiters": "SmartRecruiters screening questions are not public",
}


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sweep_board(origin):
    """Config-like entry for a 🔭 board-sweep origin ("sweep:greenhouse:stripe")."""
    parts = (origin or "").split(":")
    return {"ats": parts[1], "id": parts[2]} if len(parts) == 3 and parts[0] == "sweep" else None


def collect(db: dict, cache, companies: list, budget: int = 300) -> dict:
    """Return {job key: application block} for every open job, fetching what's missing or stale."""
    by_name = {c["name"]: c for c in companies}
    now = time.time()
    out, todo = {}, []
    for key, j in db.items():
        if j.get("status") != "open":
            continue
        ident = ats_identity(j["url"])
        ats = ident[0] if ident else None
        if ats not in FETCHERS:
            note = UNSUPPORTED_NOTES.get(ats, "This site's application form isn't fetched yet; apply on the company site")
            out[key] = {"status": "unavailable", "source": ats or "company site", "apply_url": j["url"],
                        "cover_letter": "unknown", "questions": [], "custom_question_count": 0, "note": note}
            continue
        cached = cache.get(f"app:{key}")
        if cached and now - cached.get("t", 0) < REFRESH_DAYS * 86400:
            out[key] = cached["a"]
        else:
            if cached:
                out[key] = cached["a"]  # serve the stale copy if this run's budget runs out
            todo.append((j.get("posted_at") or j["first_seen"], key, j, ident, ats))

    todo.sort(key=lambda t: -t[0])  # newest postings first

    def work(item):
        _, key, j, ident, ats = item
        try:
            a = FETCHERS[ats](j["url"], ident, by_name.get(j.get("origin")) or _sweep_board(j.get("origin")))
        except Exception as exc:
            a = {"status": "error", "source": ats, "apply_url": j["url"], "cover_letter": "unknown",
                 "questions": [], "note": f"{type(exc).__name__}: {exc}"[:200]}
        a.setdefault("questions", [])
        a.setdefault("cover_letter", "unknown")
        a["custom_question_count"] = sum(1 for q in a["questions"] if q.get("kind") == "custom")
        a["fetched_at"] = _iso(time.time())
        if a["status"] != "error":
            cache.put(f"app:{key}", t=time.time(), a=a)
        return key, a

    for key, a in pmap(work, todo[:budget], workers=8):
        out[key] = a
    return out
