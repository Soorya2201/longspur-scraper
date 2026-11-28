"""Daily Workday refresh from this Mac, shared with the GitHub scans.

Workday blocks most requests from GitHub's servers (every tenant refused on the first request in scan
44441775040), but answers a home connection (38 / 45 tenants in a test from this Mac). So once a day this
refreshes every Workday tenant here and commits the results to data/workday/state.json.gz; the hourly GitHub
scans adopt any tenant result that is newer than their own (sources/workday.py: adopt_shared) and only try
Workday themselves for tenants this hasn't refreshed in workday_every_hours.

    python -m longspur.workday_local            # refresh, write data/workday/state.json.gz
    python -m longspur.workday_local --push     # ... then commit and push that file

Scheduled by com.soorya.longspur.workday.plist (run_workday_refresh.sh). Big companies (FAANG+, 🎯 priority)
go first; a tenant that still refuses after the waits keeps yesterday's result and is retried next run.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .classify import TitleGate
from .main import load_yaml, run_source
from .render import is_faang
from .sources import Ctx, DescCache, registry
from .sources import workday as wd

ROOT = Path(__file__).resolve().parent.parent
SHARED = ROOT / "data" / "workday" / "state.json.gz"
LOCAL_CACHE = ROOT / "data" / "cache" / "workday_local.json.gz"
log = logging.getLogger("longspur")


def load_shared(path: Path = SHARED) -> dict:
    if not path.exists():
        return {}
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception as exc:
        log.warning("shared Workday state unreadable (%s)", exc)
        return {}


def refresh(minutes: float = 75, every_hours: float = 20, only=None,
            retry_waits=(60, 180, 300), retry_minutes: float = 60) -> dict:
    profile = load_yaml("profile.yaml")
    tenants = [c for c in load_yaml("companies.yaml") if c.get("enabled", True) and c.get("ats") == "workday"]
    if only:
        tenants = [c for c in tenants if c["name"].lower() in {n.lower() for n in only}]
    cache = DescCache(LOCAL_CACHE)
    shared = load_shared()
    for c in tenants:  # start from what is already shared, so a tenant refused today keeps its last result
        st = shared.get(wd._state_key(c))
        if st and (cache.get(wd._state_key(c)) or {}).get("at", 0) < st.get("at", 0):
            cache.put(wd._state_key(c), **st)
    gate = TitleGate(profile)
    gate.add_company_rules(tenants)
    ctx = Ctx(profile=profile, gate=gate, cache=cache)
    lim = dict(profile.get("limits", {}) or {})
    lim.update(workday_every_hours=every_hours, workday_per_scan=len(tenants), workday_max_minutes=minutes)
    wd.configure({**profile, "limits": lim})
    plan = wd.plan(tenants, cache, {**profile, "limits": lim},
                   lambda c: is_faang(c["name"], profile) or bool(c.get("priority")), skip_refusers=False,
                   mac_backoff=not only)  # a named --only run tries those tenants regardless
    todo = sorted((c for c in tenants if c.get("_wd_refresh")), key=lambda c: c.get("_wd_rank", 0))
    log.info("Workday local refresh: %s", plan)
    fetchers, ok, failed = registry(), [], []
    with ThreadPoolExecutor(int(lim.get("workday_workers", 3))) as ex:
        for entry, jobs, err, secs in ex.map(lambda c: run_source(c, fetchers, ctx), todo):
            st = cache.get(wd._state_key(entry)) or {}
            (failed if st.get("failed") or err else ok).append(entry["name"])
            log.info("%-30s %3d roles %6.1fs %s", entry["name"], len(jobs), secs, st.get("failed") or err or "ok")
    # Second pass: the tenants that refused (429) or dropped the connection get one more try each, one at a time
    # with long waits, after the shard has had time to cool down. This is what gets the wd3 / wd103 tenants
    # (Samsung, NXP, PwC, Accenture, ...) that refuse a busy client but answer a patient one.
    if failed and retry_waits:
        retry = [c for c in tenants if c["name"] in set(failed)]
        log.info("Workday retry pass: %d tenants, waits %s", len(retry), retry_waits)
        time.sleep(retry_waits[0])
        wd.configure({**profile, "limits": {**lim, "workday_429_waits": list(retry_waits),
                                            "workday_max_minutes": retry_minutes,
                                            "workday_slow_shards": {k: max(float(v), 5.0) for k, v in
                                                                    (lim.get("workday_slow_shards") or
                                                                     {"wd3": 2.0, "wd103": 2.0}).items()}}})
        for c in retry:
            c["_wd_refresh"] = True
            entry, jobs, err, secs = run_source(c, fetchers, ctx)
            st = cache.get(wd._state_key(entry)) or {}
            if not (st.get("failed") or err):
                failed.remove(entry["name"])
                ok.append(entry["name"])
            log.info("retry %-24s %3d roles %6.1fs %s", entry["name"], len(jobs), secs, st.get("failed") or err or "ok")
    out = dict(load_shared()) if only else {}
    for c in tenants:
        st = cache.get(wd._state_key(c)) or {}
        if "jobs" in st:
            out[wd._state_key(c)] = {k: st[k] for k in ("at", "jobs", "market") if k in st}
    SHARED.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(SHARED, "wt", encoding="utf-8") as fh:
        json.dump(out, fh, separators=(",", ":"), sort_keys=True)
    cache.save()
    summary = {"tenants": len(tenants), "refreshed": len(ok), "refused_or_failed": len(failed),
               "shared": len(out), "failed": failed}
    log.info("Workday local refresh done: %s", {k: v for k, v in summary.items() if k != "failed"})
    return summary


def sync_to_main() -> None:
    """Start from GitHub's latest main, keeping only our own Workday results file.

    This clone exists only to produce data/workday/state.json.gz. A merge here (an autostash pop, a dropped
    connection mid-pull) once left it stuck with unmerged files for days, so every commit failed. Resetting
    instead of merging can't get stuck: nothing else in this clone is ours to keep.
    """
    def git(*a):
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True)
    saved = SHARED.read_bytes() if SHARED.exists() else None
    for cmd in (("merge", "--abort"), ("rebase", "--abort")):
        git(*cmd)
    if git("fetch", "-q", "origin", "main").returncode != 0:
        log.warning("git fetch failed; refreshing with the current copy")
        return
    git("reset", "-q", "--hard", "origin/main")
    if saved is not None:
        SHARED.write_bytes(saved)  # results of earlier runs that never reached GitHub


def push() -> None:
    rel = str(SHARED.relative_to(ROOT))
    def git(*a, check=True):
        return subprocess.run(["git", *a], cwd=ROOT, check=check, capture_output=True, text=True)
    git("add", rel)
    if git("diff", "--cached", "--quiet", check=False).returncode == 0:
        log.info("no Workday changes to push")
        return
    git("commit", "-m", f"Workday refresh from Mac {time.strftime('%Y-%m-%d %H:%M %Z')}")
    for attempt in range(4):
        git("pull", "--rebase", "-X", "theirs", "origin", "main", check=False)
        if git("push", check=False).returncode == 0:
            log.info("pushed %s", rel)
            return
        time.sleep(15)
    raise SystemExit("could not push the Workday refresh")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true")
    ap.add_argument("--minutes", type=float, default=75)
    ap.add_argument("--only", nargs="*", help="refresh just these Workday companies (by name), ignoring the 20h rule")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    if args.push:
        sync_to_main()
    refresh(minutes=args.minutes, every_hours=0 if args.only else 20, only=args.only)
    if args.push:
        push()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
