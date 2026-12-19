"""Permanent CSV copies kept in the repo (GitHub renders them as searchable tables).

data/all_jobs.csv   every job Longspur has ever kept, open or closed, any age. Append-only: rows are
                    updated in place and never deleted, even after jobs.json forgets a closed job.
data/companies.csv  every company/source configured, with its all-jobs link and last scan result.
"""
from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path

JOB_COLS = ["key", "status", "bucket", "company", "title", "score", "priority", "faang", "loc_tier", "locations",
            "yoe_min", "masters", "via_simplify", "posted", "first_seen", "closed", "url", "origin", "score_unknown"]
CO_COLS = ["company", "priority", "ats", "jobs_board", "last_scan_ok", "jobs_in_scope", "error"]


def _date(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d") if ts else ""


def board_url(c: dict) -> str:
    a = c.get("ats")
    simple = {
        "greenhouse": "https://job-boards.greenhouse.io/{id}", "lever": "https://jobs.lever.co/{id}",
        "ashby": "https://jobs.ashbyhq.com/{id}", "smartrecruiters": "https://jobs.smartrecruiters.com/{id}",
        "bamboohr": "https://{id}.bamboohr.com/careers", "rippling": "https://ats.rippling.com/{id}/jobs",
    }
    if a in simple:
        return simple[a].format(id=c.get("id", ""))
    if a == "workday":
        return f"https://{c['host']}/{c['site']}"
    if a == "oracle":
        return c.get("job_url", "").rsplit("/job/", 1)[0] + "/jobs"
    if a in ("teamtailor",):
        return f"https://{c['host']}/jobs"
    if a in ("jibe", "eightfold", "pcsx", "microsoft"):
        return f"https://{c.get('host', '')}/"
    if a in ("firecrawl", "jsonld"):
        return (c.get("list_urls") or [""])[0]
    return {"google": "https://www.google.com/about/careers/applications/jobs/results/",
            "apple": "https://jobs.apple.com/en-us/search", "amazon": "https://www.amazon.jobs/en/search",
            "tiktok": "https://lifeattiktok.com/search",
            "simplify": "https://github.com/SimplifyJobs/New-Grad-Positions"}.get(a, "")


def write_all_jobs(path: Path, db: dict, is_faang) -> int:
    rows = {}
    if path.exists():
        with open(path, newline="", encoding="utf-8") as fh:
            rows = {r["key"]: r for r in csv.DictReader(fh)}
    for key, j in db.items():
        rows[key] = {
            "key": key, "status": j["status"], "bucket": j["bucket"], "company": j["company"], "title": j["title"],
            "score": j["score"], "priority": "yes" if j.get("priority") else "", "faang": "yes" if is_faang(j["company"]) else "",
            "loc_tier": j.get("loc_tier") or "", "locations": "; ".join(j.get("locations") or []),
            "yoe_min": "" if j.get("yoe_min") is None else j["yoe_min"], "masters": "yes" if j.get("masters") else "",
            "via_simplify": "yes" if j.get("via_simplify") else "", "posted": _date(j.get("posted_at")),
            "first_seen": _date(j.get("first_seen")), "closed": _date(j.get("closed_at")), "url": j["url"],
            "origin": j.get("origin") or "", "score_unknown": "yes" if j.get("score_unknown") else "",
        }
    for key, r in rows.items():  # jobs.json dropped it (closed > 30 days, or filtered): keep the row, mark it
        if key not in db and r["status"] == "open":
            r["status"] = "gone"
    # open first, then newest posting date first
    ordered = sorted(rows.values(), key=lambda r: (r["status"] != "open", r["posted"] or r["first_seen"]))
    ordered.sort(key=lambda r: r["status"] != "open")  # stable: keeps date order inside each group
    ordered = [r for r in ordered if r["status"] == "open"][::-1] + [r for r in ordered if r["status"] != "open"][::-1]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=JOB_COLS)
        w.writeheader()
        w.writerows(ordered)
    return len(ordered)


def write_companies(path: Path, companies: list, source_meta: list) -> None:
    meta = {m["name"]: m for m in source_meta}
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=CO_COLS)
        w.writeheader()
        for c in sorted(companies, key=lambda c: (not c.get("priority"), c["name"].lower())):
            m = meta.get(c["name"], {})
            w.writerow({"company": c["name"], "priority": "yes" if c.get("priority") else "", "ats": c["ats"],
                        "jobs_board": board_url(c), "last_scan_ok": "yes" if m.get("ok") else ("no" if m else ""),
                        "jobs_in_scope": m.get("count", ""), "error": (m.get("error") or "")[:120]})
