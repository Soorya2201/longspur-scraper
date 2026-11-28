"""🔭 Board sweep: crawl every Greenhouse / Ashby board in data/boards/registry.json.

These are companies that are NOT in config/companies.yaml (see longspur/discover.py for how the
boards are found). It runs as one source so the README's coverage table stays readable; each job
keeps its own board as `origin` ("sweep:greenhouse:stripe") so closing works per board.

Cheap by design: Greenhouse's job list without descriptions, then one detail request only for
titles/locations that pass the filters (cached across scans). Ashby returns everything in one call.
Roles outside CA/TX are not collected, except 💵 US roles on Ashby boards (they come with descriptions, so
main.py can keep those whose posted pay reaches $100k).
"""
from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor

from .. import discover, locations as loc
from ..http import session
from ..models import Job
from ..text import html_to_text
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


def fetch(entry: dict, ctx) -> list:
    boards = list(discover.load().get("boards", {}).values())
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

    with ThreadPoolExecutor(workers) as ex:
        results = list(ex.map(one, boards))
    ok = {o for o, got in results if got is not None}
    ctx.sweep = {"boards": len(boards), "ok": ok, "all": {o for o, _ in results},
                 "us_pay": ctx.sweep.get("us_pay", []),
                 "greenhouse": sum(1 for b in boards if b["ats"] == "greenhouse"),
                 "ashby": sum(1 for b in boards if b["ats"] == "ashby")}
    ctx.stats.setdefault(entry["name"], {})["board_total"] = len(boards)
    return [job for _o, got in results if got for job in got]
