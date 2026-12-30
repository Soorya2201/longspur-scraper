"""🔭 Board sweep: crawl every Greenhouse / Ashby board in data/boards/registry.json.

These are companies that are NOT in config/companies.yaml (see longspur/discover.py for how the
boards are found). It runs as one source so the README's coverage table stays readable; each job
keeps its own board as `origin` ("sweep:greenhouse:stripe") so closing works per board.

Cheap by design: Greenhouse's job list without descriptions, then one detail request only for
titles/locations that pass the filters (cached across scans). Ashby returns everything in one call.

Lever, Workable, Rippling and BambooHR boards (added 2026-12-30) are read in lanes: one board at a time per system, with
a pause, each board every few hours. A board that isn't due keeps its roles; only a board that was read can close them.

Roles outside CA/TX are not collected, except 💵 US roles on Ashby boards (they come with descriptions, so
main.py can keep those whose posted pay reaches $100k).
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .. import discover, locations as loc
from ..http import session
from ..models import Job
from ..text import html_to_text
from . import bamboohr, lever, rippling, workable
from .ashby import fetch as ashby_fetch
from .greenhouse import _ts

log = logging.getLogger("longspur")


def _greenhouse(board: dict, ctx) -> list:
    slug, name = board["slug"], board["name"]
    s = session()
    r = s.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", timeout=25)
    r.raise_for_status()
    jobs, market = [], []
    for j in r.json().get("jobs", []):
        locs = [l for l in [(j.get("location") or {}).get("name", "")] if l]
        seen = ctx.screen(j.get("title", ""), locs)
        if not seen or (seen == "market" and not loc.us_pool_on(ctx.profile)):
            continue
        ck = f"sweep:greenhouse:{j['id']}"
        cached = ctx.cache.get(ck)
        if cached and cached.get("updated") == j.get("updated_at"):
            desc = cached.get("desc", "")
        else:
            d = s.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{j['id']}", timeout=25)
            desc = html_to_text(d.json().get("content", "")) if d.ok else ""
            ctx.cache.put(ck, desc=desc, updated=j.get("updated_at"))
        (jobs if seen == "keep" else market).append(Job(
            source="greenhouse", company=name, title=j["title"].strip(), url=j.get("absolute_url", ""),
            native_id=str(j["id"]), locations=locs, description=desc,
            posted_at=_ts(j.get("first_published")) or _ts(j.get("updated_at")),
        ))
    # 💵 US roles outside CA/TX: main.py keeps the ones whose posted pay reaches $100k (as the Ashby sweep does).
    if market:
        with _US_PAY_LOCK:
            ctx.sweep.setdefault("us_pay", []).extend((j, f"sweep:greenhouse:{slug}") for j in market)
    return jobs


_US_PAY_LOCK = threading.Lock()


class _Quiet:
    """The scan's ctx, minus the side outputs (US-wide pool, per-source stats) the sweep doesn't feed."""

    def __init__(self, ctx):
        self._ctx, self.market, self.stats = ctx, [], {}

    def __getattr__(self, item):
        return getattr(self._ctx, item)


def _ashby(board: dict, ctx) -> list:
    q = _Quiet(ctx)
    jobs = ashby_fetch({"name": board["name"], "id": board["slug"]}, q)
    # 💵 US roles outside CA/TX come back with descriptions: main.py keeps the ones that pay $100k+.
    if q.market and loc.us_pool_on(ctx.profile):
        origin = f"sweep:ashby:{board['slug']}"
        with _US_PAY_LOCK:
            ctx.sweep.setdefault("us_pay", []).extend((j, origin) for j in q.market)
    return jobs


# system -> (crawler, seconds between boards). api.lever.co asks for 1 s between requests; Workable answers 429 fast.
LANES = {"lever": (lever.fetch, 1.0), "workable": (workable.fetch, 1.0),
         "rippling": (rippling.fetch, 0.5), "bamboohr": (bamboohr.fetch, 0.3)}


def _lane(ats: str, boards: list, ctx) -> list:
    """[(origin, jobs)] for the boards of one system that are due, longest-unread first, until time runs out."""
    cfg = ctx.profile.get("sweep", {}) or {}
    every, deadline = float(cfg.get("lane_every_hours", 5)) * 3600, time.time() + 60 * float(cfg.get("lane_max_minutes", 6))
    crawl, gap = LANES[ats]
    last = {b["slug"]: (ctx.cache.get(f"sweep:lane:{ats}:{b['slug']}") or {}).get("at", 0) for b in boards}
    out, refused = [], 0
    for b in sorted((b for b in boards if time.time() - last[b["slug"]] >= every), key=lambda b: last[b["slug"]]):
        if time.time() > deadline or refused >= 3:
            break
        origin, q = f"sweep:{ats}:{b['slug']}", _Quiet(ctx)
        try:
            jobs = crawl({"name": b["name"], "id": b["slug"]}, q)
        except Exception as exc:
            log.debug("sweep %s failed: %s", origin, exc)
            if getattr(getattr(exc, "response", None), "status_code", None) == 429:
                refused += 1                    # not marked as read: first in line next scan
                time.sleep(gap)
                continue
            jobs = None
        else:
            refused = 0
        ctx.cache.put(f"sweep:lane:{ats}:{b['slug']}", at=time.time())
        if jobs is not None and q.market and loc.us_pool_on(ctx.profile):
            with _US_PAY_LOCK:
                ctx.sweep.setdefault("us_pay", []).extend((j, origin) for j in q.market)
        for job in jobs or []:
            job.origin = origin
        out.append((origin, jobs))
        time.sleep(gap)
    return out


def fetch(entry: dict, ctx) -> list:
    every_board = list(discover.load().get("boards", {}).values())
    boards = [b for b in every_board if b["ats"] not in LANES]
    lanes = {a: [b for b in every_board if b["ats"] == a] for a in LANES}
    workers = int(ctx.profile.get("sweep", {}).get("workers", 16))

    def one(board):
        origin = f"sweep:{board['ats']}:{board['slug']}"
        try:
            got = (_greenhouse if board["ats"] == "greenhouse" else _ashby)(board, ctx)
        except Exception as exc:
            log.debug("sweep %s failed: %s", origin, exc)
            return origin, None
        for job in got:
            job.origin = origin
        return origin, got

    with ThreadPoolExecutor(len(LANES)) as lane_ex, ThreadPoolExecutor(workers) as ex:
        running = [lane_ex.submit(_lane, a, bs, ctx) for a, bs in lanes.items() if bs]
        results = list(ex.map(one, boards))
        for f in running:
            results += f.result()
    ok = {o for o, got in results if got is not None}
    ctx.sweep = {"boards": len(every_board), "ok": ok, "all": {f"sweep:{b['ats']}:{b['slug']}" for b in every_board},
                 "waiting": len(every_board) - len(results),
                 "us_pay": ctx.sweep.get("us_pay", []),
                 "greenhouse": sum(1 for b in boards if b["ats"] == "greenhouse"),
                 "ashby": sum(1 for b in boards if b["ats"] == "ashby")}
    ctx.stats.setdefault(entry["name"], {})["board_total"] = len(every_board)
    return [job for _o, got in results if got for job in got]
