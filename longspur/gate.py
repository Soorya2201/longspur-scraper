"""Scan gate: keeps scheduled scans about 3 hours apart without running GitHub Free out of minutes.

GitHub's scheduler drops many cron runs on free accounts (real gaps were 7-10 h for a "*/2" cron), so scan.yml
offers it a chance every hour (:17 and :47) and this gate, run first, decides whether that chance scans:
  - skip when the last scan started less than MIN_GAP minutes ago (one scan per ~3 h, never back to back)
  - when this month's Actions minutes are on track to pass BUDGET, widen the gap to SLOW_GAP (~4 h), so the
    2,000 free minutes of a private repo last the whole month
Manual and push runs always scan. Reads only the repo's own run list (GITHUB_TOKEN, actions: read).

    python -m longspur.gate        # prints run=true|false and the reason; writes run=... to $GITHUB_OUTPUT
"""
from __future__ import annotations

import calendar
import json
import os
import urllib.request
from datetime import datetime, timezone

MIN_GAP = 170            # minutes between scheduled scans: every 3 h (cron chances come every hour)
SLOW_GAP = 230           # ~4 h, only when this month's minutes are running short
BUDGET = 1850            # projected Actions minutes per month that triggers the slow gap (GitHub Free: 2,000)
RESERVE = 40             # minutes kept for the weekly report and Friday outreach runs still to come this month


def decide(now: datetime, last_scan_start: datetime | None, scan_minutes: float, other_minutes: float = 0,
           budget: int = BUDGET, min_gap: int = MIN_GAP, slow_gap: int = SLOW_GAP) -> tuple[bool, str]:
    """Only the scan's minutes are projected over the month; other workflows (the monthly startup radar, the
    weekly report) are counted as spent plus RESERVE, since one long monthly run says nothing about the rate."""
    days = calendar.monthrange(now.year, now.month)[1]
    elapsed = (now.day - 1) + (now.hour * 60 + now.minute) / 1440
    projected = scan_minutes / max(elapsed, 1.0) * days + other_minutes + RESERVE
    gap = slow_gap if projected > budget else min_gap
    why = f"projected {projected:.0f}/{budget} min this month, gap {gap} min"
    if last_scan_start is None:
        return True, f"no earlier scan; {why}"
    since = (now - last_scan_start).total_seconds() / 60
    if since < gap:
        return False, f"last scan {since:.0f} min ago < {gap}; {why}"
    return True, f"last scan {since:.0f} min ago; {why}"


def _api(path: str) -> dict:
    req = urllib.request.Request(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}{path}", headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def main() -> None:
    now = datetime.now(timezone.utc)
    this_run = os.environ.get("GITHUB_RUN_ID", "")
    month = now.strftime("%Y-%m-01")
    runs, page = [], 1
    while True:                                   # every workflow's runs this month (minutes are shared)
        got = _api(f"/actions/runs?created=>={month}&per_page=100&page={page}").get("workflow_runs", [])
        runs += got
        if len(got) < 100 or page >= 10:
            break
        page += 1
    def minutes(r):
        return max(0.0, (_ts(r["updated_at"]) - _ts(r["run_started_at"])).total_seconds()) / 60 + 0.5
    timed = [r for r in runs if r.get("run_started_at") and str(r["id"]) != this_run]
    scan_used = sum(minutes(r) for r in timed if r.get("path", "").endswith("scan.yml"))
    other_used = sum(minutes(r) for r in timed if not r.get("path", "").endswith("scan.yml"))
    scans = [r for r in runs if r.get("path", "").endswith("scan.yml") and str(r["id"]) != this_run
             and r.get("conclusion") in (None, "success", "failure") and r.get("status") != "queued"
             and r.get("run_started_at")]
    started = [_ts(r["run_started_at"]) for r in scans if r.get("conclusion") != "skipped"
               and not (r.get("conclusion") == "success" and (_ts(r["updated_at"]) - _ts(r["run_started_at"])).total_seconds() < 120)]
    run, why = decide(now, max(started) if started else None, scan_used, other_used)
    print(f"run={'true' if run else 'false'}  ({why})")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"run={'true' if run else 'false'}\n")


if __name__ == "__main__":
    main()
