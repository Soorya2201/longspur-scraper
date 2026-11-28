"""Find and verify the careers board (ATS) behind a list of company names, for config/companies.yaml.

    python -m longspur.find_boards names.txt out.json

For each name, in order:
  1. Job links we already hold: every SimplifyJobs listing (new-grad + internships, active or not) and every
     URL in data/all_jobs.csv for that company. A Workday / Greenhouse / Lever / Ashby / iCIMS / SmartRecruiters /
     Oracle / Workable / Eightfold link names the board directly.
  2. Board-name guesses on the Greenhouse, Lever and Ashby APIs (accepted only when the board name matches, or the
     board lists postings and nothing contradicts it).
  3. The company's own careers page (guessed domain), scanned for links to one of those systems.
Every candidate is checked live; the result says which system, the config entry, and how many postings it lists.
"""
from __future__ import annotations

import csv
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import requests

from .models import norm_company

ROOT = Path(__file__).resolve().parent.parent
FEEDS = [
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
]
UA = {"User-Agent": "Mozilla/5.0 (Macintosh) Longspur board finder"}
S = requests.Session()
S.headers.update(UA)

SUFFIX = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company|the|plc|group|holdings|technologies|technology|"
                    r"software|systems|solutions|americas?|usa|us|global|international)\b\.?", re.I)


def slug_guesses(name: str) -> list:
    base = re.sub(r"\(.*?\)|,.*$| - .*$", "", name).strip()
    core = SUFFIX.sub("", base).strip()
    out = []
    for s in (core, base):
        a = re.sub(r"[^a-z0-9]", "", s.lower())
        b = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
        out += [a, b]
    first = re.sub(r"[^a-z0-9]", "", core.lower().split()[0]) if core.split() else ""
    out += [(out[0] + "inc") if out else "", first]
    return [s for s in dict.fromkeys(out) if len(s) >= 2]


def _names_match(a: str, b: str) -> bool:
    x, y = norm_company(a), norm_company(b)
    return bool(x and y and (x == y or x in y or y in x))


# ---------------------------------------------------------------------------------------------- URL -> board
def board_from_url(url: str):
    """(ats, config-dict) from a job or careers URL, or None."""
    if not url:
        return None
    u = urlparse(url if "://" in url else "https://" + url)
    host, path = (u.netloc or "").lower(), u.path
    parts = [p for p in path.split("/") if p]
    if "myworkdayjobs.com" in host or "myworkdaysite.com" in host:
        if "myworkdaysite.com" in host:          # wd5.myworkdaysite.com/en-US/recruiting/<tenant>/<site>/...
            p = [x for x in parts if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
            if len(p) >= 3 and p[0] == "recruiting":
                return "workday", {"host": host, "tenant": p[1], "site": p[2]}
            return None
        p = [x for x in parts if not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", x)]
        if p and p[0] not in ("wday", "job"):
            return "workday", {"host": host, "tenant": host.split(".")[0], "site": p[0]}
        return None
    m = re.search(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)", url)
    if m and m.group(1) not in ("embed", "jobs"):
        return "greenhouse", {"id": m.group(1).lower()}
    m = re.search(r"[?&]for=([A-Za-z0-9_-]+)", url) if "greenhouse.io" in url else None
    if m:
        return "greenhouse", {"id": m.group(1).lower()}
    if host == "jobs.lever.co" and parts:
        return "lever", {"id": parts[0]}
    if host == "jobs.ashbyhq.com" and parts:
        return "ashby", {"id": parts[0]}
    if host.endswith(".icims.com") and not host.startswith("www."):
        return "icims", {"host": host}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com") and parts:
        return "smartrecruiters", {"id": parts[0]}
    if host == "apply.workable.com" and parts:
        return "workable", {"id": parts[0]}
    m = re.search(r"/sites/(CX[_A-Za-z0-9]*)", path)
    if ".oraclecloud.com" in host and m:
        return "oracle", {"host": host, "site": m.group(1),
                          "job_url": f"https://{host}/hcmUI/CandidateExperience/en/sites/{m.group(1)}/job/{{id}}"}
    return None


# ---------------------------------------------------------------------------------------------- live checks
def check(ats: str, cfg: dict) -> dict:
    """{'ok', 'postings', 'name', 'sample'} for a board, read live."""
    try:
        if ats == "greenhouse":
            r = S.get(f"https://boards-api.greenhouse.io/v1/boards/{cfg['id']}/jobs", timeout=20)
            if not r.ok:
                return {"ok": False}
            jobs = r.json().get("jobs", [])
            meta = S.get(f"https://boards-api.greenhouse.io/v1/boards/{cfg['id']}", timeout=20)
            return {"ok": True, "postings": len(jobs), "name": (meta.json() or {}).get("name", "") if meta.ok else "",
                    "sample": [(j["title"], (j.get("location") or {}).get("name", "")) for j in jobs]}
        if ats == "lever":
            r = S.get(f"https://api.lever.co/v0/postings/{cfg['id']}?mode=json", timeout=20)
            if not r.ok or not isinstance(r.json(), list):
                return {"ok": False}
            return {"ok": True, "postings": len(r.json()), "name": "",
                    "sample": [(j.get("text", ""), (j.get("categories") or {}).get("location", "")) for j in r.json()]}
        if ats == "ashby":
            r = S.get(f"https://api.ashbyhq.com/posting-api/job-board/{cfg['id']}", timeout=20)
            if not r.ok:
                return {"ok": False}
            jobs = r.json().get("jobs", [])
            return {"ok": True, "postings": len(jobs), "name": "",
                    "sample": [(j.get("title", ""), j.get("location", "")) for j in jobs]}
        if ats == "workday":
            url = f"https://{cfg['host']}/wday/cxs/{cfg['tenant']}/{cfg['site']}/jobs"
            r = S.post(url, json={"limit": 20, "offset": 0, "searchText": "", "appliedFacets": {}}, timeout=25)
            if r.status_code == 429:
                return {"ok": None, "postings": 0, "name": "", "sample": [], "note": "rate-limited while checking"}
            if not r.ok:
                return {"ok": False}
            d = r.json()
            return {"ok": True, "postings": d.get("total", 0), "name": "",
                    "sample": [(j.get("title", ""), j.get("locationsText", "")) for j in d.get("jobPostings", [])]}
        if ats == "smartrecruiters":
            r = S.get(f"https://api.smartrecruiters.com/v1/companies/{cfg['id']}/postings?limit=100", timeout=20)
            if not r.ok:
                return {"ok": False}
            d = r.json()
            return {"ok": d.get("totalFound", 0) > 0, "postings": d.get("totalFound", 0), "name": "",
                    "sample": [(j.get("name", ""), (j.get("location") or {}).get("city", "")) for j in d.get("content", [])]}
        if ats in ("icims", "workable", "oracle"):
            probe = {"icims": f"https://{cfg.get('host')}/jobs/search?ss=1",
                     "workable": f"https://apply.workable.com/api/v1/widget/accounts/{cfg.get('id')}",
                     "oracle": f"https://{cfg.get('host')}/hcmUI/CandidateExperience/en/sites/{cfg.get('site')}/requisitions"}[ats]
            r = S.get(probe, timeout=20)
            return {"ok": r.ok, "postings": None, "name": "", "sample": []}
    except Exception as exc:  # network errors count as "not verified"
        return {"ok": False, "error": str(exc)[:80]}
    return {"ok": False}


# ---------------------------------------------------------------------------------------------- per company
def known_urls() -> dict:
    """norm company -> list of job URLs from the Simplify feeds and our own history."""
    out: dict = {}
    for feed in FEEDS:
        try:
            for l in S.get(feed, timeout=60).json():
                out.setdefault(norm_company(l.get("company_name", "")), []).append(l.get("url", ""))
        except Exception:
            pass
    p = ROOT / "data" / "all_jobs.csv"
    if p.exists():
        for r in csv.DictReader(p.open()):
            out.setdefault(norm_company(r["company"]), []).append(r.get("url", ""))
    return out


ATS_LINK = re.compile(r"https?://[^\s\"'<>]*(?:myworkdayjobs\.com|myworkdaysite\.com|greenhouse\.io|jobs\.lever\.co|"
                      r"jobs\.ashbyhq\.com|icims\.com|smartrecruiters\.com|apply\.workable\.com|oraclecloud\.com)[^\s\"'<>]*",
                      re.I)


def careers_page_links(name: str) -> list:
    links = []
    for s in slug_guesses(name)[:3]:
        for url in (f"https://www.{s}.com/careers", f"https://{s}.com/careers", f"https://careers.{s}.com"):
            try:
                r = S.get(url, timeout=12, allow_redirects=True)
            except Exception:
                continue
            if r.ok:
                links += [r.url] + ATS_LINK.findall(r.text)
                if links[1:]:
                    return links
    return links


def find(name: str, urls: dict) -> dict:
    tried, notes = set(), []

    def try_board(ats, cfg, how, need_match=False):
        key = (ats, json.dumps(cfg, sort_keys=True))
        if key in tried:
            return None
        tried.add(key)
        res = check(ats, cfg)
        if res.get("ok") is False:
            return None
        if need_match and res.get("name") and not _names_match(res["name"], name):
            notes.append(f"{ats}:{cfg.get('id')} is '{res['name']}'")
            return None
        if need_match and not res.get("name") and not res.get("postings"):
            return None
        return {**res, "board_name": res.get("name", ""), "name": name, "ats": ats, "config": cfg, "how": how}

    # 1. links we already hold
    from collections import Counter
    boards = Counter()
    for u in urls.get(norm_company(name), []):
        b = board_from_url(u)
        if b:
            boards[(b[0], json.dumps(b[1], sort_keys=True))] += 1
    for (ats, cfg), _n in boards.most_common(3):
        hit = try_board(ats, json.loads(cfg), "job links we already had")
        if hit:
            return hit
    # 2. board-name guesses: only the company's full name (a first-word guess like "applied" or "pulse" names some
    #    other company's board). Greenhouse must also report a matching board name; Ashby / Lever report none.
    full = [g for g in slug_guesses(name)[:4] if len(g) >= 4]
    for s in full:
        for ats in ("greenhouse", "ashby", "lever"):
            hit = try_board(ats, {"id": s}, f"board name guess '{s}'", need_match=True)
            if hit and (ats != "greenhouse" or hit.get("board_name")):
                return hit
    # 3. the company's careers page
    for link in careers_page_links(name):
        b = board_from_url(link)
        if b:
            hit = try_board(b[0], b[1], "linked from the company's careers page")
            if hit:
                return hit
    return {"name": name, "ats": None, "how": "no board found", "notes": notes}


def main(argv=None) -> int:
    argv = argv or sys.argv[1:]
    names = [l.strip() for l in Path(argv[0]).read_text().splitlines() if l.strip()]
    urls = known_urls()
    with ThreadPoolExecutor(12) as ex:
        res = list(ex.map(lambda n: find(n, urls), names))
    Path(argv[1]).write_text(json.dumps(res, indent=1))
    found = [r for r in res if r.get("ats")]
    print(f"{len(found)}/{len(res)} boards found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
