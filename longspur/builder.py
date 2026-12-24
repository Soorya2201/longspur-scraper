"""builder/: hand-off folder between Longspur (job finder) and the resume-builder agent, split by day.

builder/
  index.json                         every date folder with its pending / completed counts
  README.md, AGENT_PROMPT.md         contract + instructions for the builder
  <YYYY-MM-DD>/                      jobs posted that day (your time zone, same days as the README);
                                     first-seen day if the site gives no date
  older/                             jobs whose posting date was already 30+ days old when first found
    jobs/<job_id>.json               Longspur: one job, full JD text included
    jd_list_pending.json             Longspur: that day's jobs with no status yet, best first
    jd_list_completed.json           Longspur: that day's jobs the builder finished / failed / skipped
    resumes/<job_id>.docx            Builder: tailored resume
    answers/<job_id>.json            Builder: drafted answers to the application questions
    cover_letters/<job_id>.docx      Builder: cover letter, when the form asks for one
    status/<job_id>.json             Builder: {"status": "completed" | "failed" | "skipped", ...}
    summary.csv                      Builder appends one row per job (Longspur only writes the header)

Folders always match the README's day tables. When a job's posting day changes (the site corrects
its date, or a job was filed under an older rule), the job moves to the right folder together with
everything the builder made for it (status, resume, answers, cover letter, its summary.csv row).
Jobs that leave jobs.json are deleted, unless the builder already worked on them: those stay, marked
"job_status": "no longer listed".
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from .text import readable_description

SUMMARY_COLS = ["timestamp_utc", "job_id", "company", "title", "status", "resume_path", "match_score",
                "jd_url", "model", "notes"]
DATE_DIR = re.compile(r"^(\d{4}-\d{2}-\d{2}|older)$")
DAILY_WINDOW_DAYS = 30  # postings older than this go to builder/older/ instead of their own day folder


def job_id(key: str, company: str, title: str) -> str:
    slug = lambda s, n: re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:n]
    return f"{slug(company, 30)}--{slug(title, 50)}--{hashlib.sha1(key.encode()).hexdigest()[:8]}"


def _iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def _day(ts, tz=timezone.utc):
    return datetime.fromtimestamp(ts, tz=tz).strftime("%Y-%m-%d")


AGENT_DIRS = ("status", "resumes", "answers", "cover_letters")


def _move(b: Path, jid: str, src: str, dst: str) -> None:
    """Move a job and the builder's outputs for it from one date folder to another. If the target
    already has a file of the same name (the job was duplicated across folders), the target's copy wins."""
    for sub in ("jobs",) + AGENT_DIRS:
        for f in (b / src / sub).glob(f"{jid}*") if (b / src / sub).is_dir() else []:
            (b / dst / sub).mkdir(parents=True, exist_ok=True)
            target = b / dst / sub / f.name
            if target.exists():
                f.unlink()
            else:
                f.rename(target)
    old_sum, new_sum = b / src / "summary.csv", b / dst / "summary.csv"
    if old_sum.exists():
        rows = list(csv.reader(old_sum.open(encoding="utf-8")))
        mine = [r for r in rows[1:] if len(r) > 1 and r[1] == jid]
        if mine:
            with open(old_sum, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerows([rows[0]] + [r for r in rows[1:] if r not in mine])
            fresh = not new_sum.exists()
            with open(new_sum, "a", newline="", encoding="utf-8") as fh:
                w = csv.writer(fh)
                if fresh:
                    w.writerow(SUMMARY_COLS)
                w.writerows(mine)


def _question_lines(app: dict) -> list:
    """Every question on the application form as one readable line each, custom ones first."""
    qs = app.get("questions") or []
    if not qs:
        if app.get("status") == "pending":
            return ["Application form not fetched yet; it will appear after the next scan."]
        return [f"Application form not available here ({app.get('note') or 'company site'}). "
                "Open apply_link to see the questions."]
    order = {"custom": 0, "profile": 1, "eeo": 2}
    lines = []
    for q in sorted(qs, key=lambda q: order.get(q.get("kind"), 3)):
        tag = {"custom": "ANSWER", "profile": "PROFILE", "eeo": "EEO - do not auto-answer"}.get(q.get("kind"), "")
        req = "required" if q.get("required") else "optional"
        opts = f"  (options: {' | '.join(o for o in q.get('options') or [] if o)})" if q.get("options") else ""
        lines.append(f"[{tag}, {req}] {q.get('label', '').strip()}{opts}")
    return lines


def _apply_block(record: dict, j: dict, size) -> dict:
    app = record.get("application") or {}
    form = app.get("cover_letter", "unknown")
    if form == "required":
        need, why = "yes", "the application form requires a cover letter"
    elif size[0] in ("mid", "large"):
        need, why = "yes", f"{size[0]} company ({size[1]})"
    else:
        need, why = "no", f"{size[0]} company ({size[1]}); form says cover letter is {form.replace('_', ' ')}"
    return {
        "job_link": j["url"],
        "apply_link": app.get("apply_url") or j["url"],
        "company_size": size[0],
        "company_size_basis": size[1],
        "cover_letter_needed": need,
        "cover_letter_reason": why,
        "application_questions": _question_lines(app),
    }


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _migrate_flat_layout(b: Path) -> None:
    """Earlier versions kept everything in builder/jobs; fold leftovers into the dated layout."""
    old = b / "jobs"
    if old.is_dir():
        shutil.rmtree(old)  # regenerated below from jobs.json
    for name in ("jd_list_pending.json", "jd_list_completed.json"):
        (b / name).unlink(missing_ok=True)
    summary = b / "summary.csv"
    if summary.exists() and len(summary.read_text(encoding="utf-8").strip().splitlines()) <= 1:
        summary.unlink()  # header only: nothing the builder wrote
    for d in ("status", "resumes"):
        p = b / d
        if p.is_dir() and not [f for f in p.iterdir() if f.name != ".gitkeep"]:
            shutil.rmtree(p)


def export(root: Path, db: dict, descriptions: dict, sort_key, applications=None, sizes=None, tz=None) -> dict:
    tz = tz or timezone.utc
    applications = applications or {}
    sizes = sizes or {}
    b = root / "builder"
    b.mkdir(exist_ok=True)
    _migrate_flat_layout(b)

    # Where each job already lives, and what the builder has recorded.
    placed, statuses = {}, {}  # placed: job id -> every date folder holding its files (normally one)
    for day in sorted(d for d in b.iterdir() if d.is_dir() and DATE_DIR.match(d.name)):
        for f in (day / "jobs").glob("*.json"):
            placed.setdefault(f.stem, []).append(day.name)
        for f in (day / "status").glob("*.json"):
            statuses[f.stem] = _read(f) or {"status": "unreadable"}
            if day.name not in placed.setdefault(f.stem, []):
                placed[f.stem].append(day.name)

    by_day = {}
    live = set()
    moved = 0
    for key, j in db.items():
        jid = job_id(key, j["company"], j["title"])
        live.add(jid)
        ts = j.get("posted_at") or j["first_seen"]
        day = _day(ts, tz) if time.time() - ts <= DAILY_WINDOW_DAYS * 86400 else "older"
        here = placed.get(jid) or []
        if here and day == "older" and "older" not in here:
            day = _day(ts, tz)  # already filed by day: keep it under its real posting day as it ages
        for src in here:
            if src != day:  # wrong day (time zone fix, corrected posting date) or a duplicate: realign
                _move(b, jid, src, day)
                moved += 1
        ddir = b / day
        (ddir / "jobs").mkdir(parents=True, exist_ok=True)
        path = ddir / "jobs" / f"{jid}.json"
        old = _read(path)
        record = {
            "job_id": jid, "date_folder": day, "key": key, "company": j["company"], "title": j["title"],
            "url": j["url"], "job_status": j["status"], "section": j["bucket"], "match_score": j["score"], "score_unknown": bool(j.get("score_unknown")),
            "priority_company": bool(j.get("priority")), "locations": j.get("locations") or [],
            "location_tier": j.get("loc_tier"), "yoe_required_min": j.get("yoe_min"),
            "yoe_evidence": j.get("yoe_snippet") or "", "masters_mentioned": bool(j.get("masters")),
            "resume_skills_matched": j.get("matched_skills") or [],
            "jd_skills_missing_from_resume": j.get("missing_skills") or [],
            "warnings": j.get("warnings") or [], "salary": j.get("salary") or "",
            "posted_at": _iso(j.get("posted_at")), "first_seen": _iso(j.get("first_seen")),
            # only a readable posting: a page title like "Oracle" made the resume builder tailor from nothing
            "job_description": next((d for d in (descriptions.get(key), old.get("job_description"))
                                     if readable_description(d or "")), ""),
            "application": applications.get(key) or old.get("application")
            or {"status": "pending", "cover_letter": "unknown", "questions": [], "custom_question_count": 0,
                "note": "application form not fetched yet"},
            "output_resume": f"builder/{day}/resumes/{jid}.docx",
            "output_status": f"builder/{day}/status/{jid}.json",
            "output_answers": f"builder/{day}/answers/{jid}.json",
            "output_cover_letter": f"builder/{day}/cover_letters/{jid}.docx",
        }
        record.update(_apply_block(record, j, sizes.get(key, ("unknown", "size not known"))))
        if json.dumps(record, sort_keys=True) != json.dumps(old, sort_keys=True):
            path.write_text(json.dumps(record, indent=1, ensure_ascii=False), encoding="utf-8")
        by_day.setdefault(day, []).append((jid, j, record))

    # Jobs that left jobs.json but were duplicated across folders: keep only the earliest folder's copy.
    for jid, days in placed.items():
        if jid not in live and len(days) > 1:
            for src in days[1:]:
                _move(b, jid, src, days[0])

    # Drop job files for jobs that left jobs.json, unless the builder already worked on them.
    for day in [d for d in b.iterdir() if d.is_dir() and DATE_DIR.match(d.name)]:
        for f in (day / "jobs").glob("*.json"):
            if f.stem in live:
                continue
            if f.stem not in statuses:
                f.unlink()
                continue
            rec = _read(f)
            if rec and rec.get("job_status") != "no longer listed":
                rec["job_status"] = "no longer listed"
                rec["job_status_note"] = ("Removed from the README (closed, or it no longer passes the filters). "
                                          "Kept here because the builder already worked on it.")
                f.write_text(json.dumps(rec, indent=1, ensure_ascii=False), encoding="utf-8")

    index = []
    for day in sorted([d for d in b.iterdir() if d.is_dir() and DATE_DIR.match(d.name)],
                      key=lambda d: (d.name != "older", d.name), reverse=True):
        jobs_here = list((day / "jobs").glob("*.json")) if (day / "jobs").is_dir() else []
        agent_files = [p for sub in ("resumes", "status", "answers", "cover_letters") if (day / sub).is_dir()
                       for p in (day / sub).iterdir() if p.name != ".gitkeep"]
        if not jobs_here and not agent_files:
            shutil.rmtree(day)  # nothing left for this date
            continue
        for sub in ("resumes", "status", "answers", "cover_letters"):
            (day / sub).mkdir(exist_ok=True)
            (day / sub / ".gitkeep").touch()
        summary = day / "summary.csv"
        if not summary.exists():
            with open(summary, "w", newline="", encoding="utf-8") as fh:
                csv.writer(fh).writerow(SUMMARY_COLS)

        pending, done = [], []
        for jid, j, rec in by_day.get(day.name, []):
            app = rec.get("application") or {}
            entry = {"job_id": jid, "company": j["company"], "title": j["title"], "section": j["bucket"],
                     "cover_letter_needed": rec.get("cover_letter_needed", "no"),
                     "custom_questions": app.get("custom_question_count", 0),
                     "match_score": j["score"], "posted_at": rec["posted_at"], "url": j["url"],
                     "file": f"builder/{day.name}/jobs/{jid}.json"}
            st = statuses.get(jid)
            if st:
                done.append({**entry, "status": st.get("status"), "finished_at": st.get("finished_at"),
                             "resume": rec["output_resume"] if (day / "resumes" / f"{jid}.docx").exists() else None})
            elif j["status"] == "open" and (j.get("auth") or [""])[0] != "block":   # 🛑 won't sponsor: no resume
                pending.append((sort_key(j), entry))
        pending.sort(key=lambda t: t[0])
        pending_list = [dict(e, rank=i + 1) for i, (_, e) in enumerate(pending)]
        done.sort(key=lambda e: e.get("finished_at") or "", reverse=True)
        (day / "jd_list_pending.json").write_text(json.dumps(pending_list, indent=1, ensure_ascii=False), encoding="utf-8")
        (day / "jd_list_completed.json").write_text(json.dumps(done, indent=1, ensure_ascii=False), encoding="utf-8")
        index.append({"date": day.name, "jobs": len(jobs_here), "pending": len(pending_list),
                      "completed": len(done), "folder": f"builder/{day.name}"})

    (b / "index.json").write_text(json.dumps(index, indent=1), encoding="utf-8")
    return {"dates": len(index), "pending": sum(d["pending"] for d in index),
            "completed": sum(d["completed"] for d in index), "jobs": len(live), "moved": moved}
