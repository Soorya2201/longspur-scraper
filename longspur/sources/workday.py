"""Workday CXS crawler (used by NVIDIA, Salesforce, Adobe, Cisco, Intel, ...).

1. Read the tenant's location facets and select the California / Bay Area (and Texas, when enabled) ones,
   so we only page through those postings instead of a 2,000-job global list.
   scope: us (and FAANG+ under the 💵 rule): select the United States country facet instead (or no facet),
   so roles elsewhere in the US are read too: main.py keeps them when the posted pay reaches $100k.
2. Title-prefilter each listing.
3. Fetch details (description, full location list, start date) only for survivors, cached by job id.
   CA / TX / remote-US roles are returned; other US roles go to ctx.market (the 💵 pool).

Rate limits. Workday answers 429 to an IP that asks too much at once, across all tenants: with every Workday
company crawled on every 2-hourly scan, 250-360 of ~390 tenants failed per run (Nov 2026). So:
  * one lane per Workday shard (wd1, wd5, ...): at most `workday_concurrency` requests in flight, spaced
    `workday_min_gap` seconds apart (strict shards in `workday_slow_shards`: one at a time, longer gap), and a
    429 waits (Retry-After, else `workday_429_waits`: 15 / 40 s) before retrying; a tenant that still refuses
    is not asked again this scan;
  * each tenant is refreshed once every `workday_every_hours` (24); in between, and when a refresh fails,
    the last good result is re-served from the cache, so its roles stay listed;
  * main.py picks which tenants refresh in a scan (`workday_per_scan`): never refreshed / failed last time
    and FAANG+ / 🎯 priority first, then the stalest. See plan().
"""
from __future__ import annotations

import dataclasses
import gzip
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from pathlib import Path

import requests

from .. import locations as loc
from ..http import BROWSER_UA
from ..models import Job
from ..text import html_to_text, readable_description
from . import pmap

DETAIL_TRIES = 3     # empty Workday detail answers retried this many scans before the job stays ❓
PAGE = 20
log = logging.getLogger("longspur")

# ---------------------------------------------------------------------------------------------- the Workday lanes
# Workday rate-limits per data-center shard (wd1, wd3, wd5, wd103, ...): in a live test on 2026-11-19 every 429
# came from wd3 / wd103 tenants while wd1 / wd5 tenants never failed. So each shard gets its own lane, and the
# strict shards (workday_slow_shards) one request at a time with a longer gap.
_CFG = {"gap": 0.6, "concurrency": 2, "slow": {"wd3": 2.0, "wd103": 2.0}, "deadline": float("inf")}
_LANES: dict = {}
_LANES_LOCK = threading.Lock()
_TRIPPED: dict = {}   # tenant host -> why: a tenant that still refused after every wait is skipped this scan
_local = threading.local()


def _shard(url: str) -> str:
    m = re.search(r"//(?:[^./]+\.)?(wd\d+)\.myworkday(?:jobs|site)\.com", url)
    return m.group(1) if m else "workday"


def _lane(shard: str):
    with _LANES_LOCK:
        if shard not in _LANES:
            slow = shard in _CFG["slow"]
            _LANES[shard] = {"sem": threading.BoundedSemaphore(1 if slow else _CFG["concurrency"]),
                             "gap": float(_CFG["slow"][shard]) if slow else _CFG["gap"],
                             "lock": threading.Lock(), "last": 0.0, "tripped": "", "refused_in_row": 0}
        return _LANES[shard]


class RateLimited(Exception):
    pass


class ShardResting(Exception):
    """GitHub only: this Workday shard refused several tenants in a row this scan, so the rest of it is left to
    the Mac refresh. Not a refusal by the tenant itself, so it doesn't count towards handing that tenant to the Mac."""


class Deferred(Exception):
    """Not this scan's turn and nothing cached yet: the source counts as not scanned, so its roles stay open."""


def configure(profile: dict) -> None:
    lim = profile.get("limits", {}) or {}
    _CFG["concurrency"] = int(lim.get("workday_concurrency", 2))
    _CFG["gap"] = float(lim.get("workday_min_gap", 0.6))
    _CFG["slow"] = dict(lim.get("workday_slow_shards") or {"wd3": 2.0, "wd103": 2.0})
    _CFG["waits"] = tuple(lim.get("workday_429_waits") or (15, 40))
    # On GitHub Actions Workday refuses most tenants by IP and the Mac refreshes every tenant twice a day, so
    # waiting out a 429 there only burns Actions minutes (~11 of a 17-minute scan on 2026-11-27). On CI: no waits,
    # and a shard rests for the scan after `workday_shard_rest_after_ci` refusals in a row (any success resets
    # it, so NVIDIA / Adobe still refresh when their neighbours refuse).
    _CFG["shard_rest_after"] = 0
    if os.environ.get("GITHUB_ACTIONS") == "true":
        _CFG["waits"] = tuple(lim.get("workday_429_waits_ci", ()))
        _CFG["shard_rest_after"] = int(lim.get("workday_shard_rest_after_ci", 3))
    _LANES.clear()
    _TRIPPED.clear()
    # no new refresh starts after this; later tenants keep their cached result (or wait) until the next scan
    _CFG["deadline"] = time.time() + float(lim.get("workday_max_minutes", 12)) * 60


def _session():
    s = getattr(_local, "s", None)
    if s is None:   # no urllib3 auto-retry here: this module waits itself, outside the lane
        s = _local.s = requests.Session()
        s.headers.update({"User-Agent": BROWSER_UA, "Accept": "application/json"})
    return s


def _call(method: str, url: str, payload=None):
    waits = _CFG.get("waits", (15, 40))
    lane = _lane(_shard(url))
    host = url.split("/wday")[0].split("//")[-1]
    if host in _TRIPPED:   # this tenant already refused us after every wait this scan: don't ask again
        raise RateLimited(f"{host} is rate-limiting this scan")
    rest_after = _CFG.get("shard_rest_after", 0)
    if rest_after and lane["refused_in_row"] >= rest_after:
        raise ShardResting(f"{_shard(url)} refused {lane['refused_in_row']} tenants in a row this scan")
    for attempt in range(len(waits) + 1):
        with lane["sem"]:
            with lane["lock"]:
                pause = lane["last"] + lane["gap"] - time.time()
                if pause > 0:
                    time.sleep(pause)
                lane["last"] = time.time()
            try:
                r = _session().request(method, url, json=payload, timeout=30,
                                       headers={"Content-Type": "application/json"} if payload is not None else None)
            except (requests.ConnectionError, requests.Timeout) as exc:
                r, conn_err = None, exc
        if r is None:   # dropped connection / timeout (Wi-Fi waking up, a slow shard): wait and retry like a 429
            if attempt < len(waits):
                time.sleep(float(waits[attempt]))
                continue
            raise conn_err
        if r.status_code in (429, 503) and attempt < len(waits):
            time.sleep(float(r.headers.get("Retry-After") or waits[attempt]))
            continue
        if r.status_code == 429:
            # stop asking this tenant for the rest of the scan (it keeps its cached result and goes first next
            # scan). Per tenant, not per shard: on GitHub's IPs some tenants on a shard refuse while others answer,
            # and a shard-wide breaker (2026-11-19 02:05 scan) skipped NVIDIA / Adobe because HPE / AT&T refused.
            _TRIPPED[host] = "429"
            with lane["lock"]:
                lane["refused_in_row"] += 1
            raise RateLimited(f"429 from {url.split('/wday')[0]} after {len(waits)} waits")
        r.raise_for_status()
        if lane["refused_in_row"]:
            with lane["lock"]:
                lane["refused_in_row"] = 0
        return r.json()


def post_json(url, payload, headers=None):
    return _call("POST", url, payload)


def get_json(url, headers=None):
    return _call("GET", url)


# ---------------------------------------------------------------------------------------------- daily schedule
def _state_key(company: dict) -> str:
    return f"workday-state:{company['host']}/{company['site']}"


SHARED = Path(__file__).resolve().parents[2] / "data" / "workday" / "state.json.gz"


def adopt_shared(companies: list, cache, path: Path = SHARED) -> int:
    """Take any tenant result the Mac's daily refresh (longspur/workday_local.py) shared that is newer than ours."""
    if not path.exists():
        return 0
    try:
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            shared = json.load(fh)
    except Exception as exc:
        log.warning("shared Workday state unreadable (%s)", exc)
        return 0
    n = 0
    for c in companies:
        if c.get("ats") != "workday":
            continue
        st = shared.get(_state_key(c))
        if st and st.get("at", 0) > (cache.get(_state_key(c)) or {}).get("at", 0):
            cache.put(_state_key(c), at=st["at"], jobs=st.get("jobs", []), market=st.get("market", []), failed="")
            n += 1
    return n


def plan(companies: list, cache, profile: dict, is_big, skip_refusers: bool = True,
         mac_backoff: bool = False) -> dict:
    """Mark which Workday tenants refresh in this scan (entry['_wd_refresh']). Returns counts for the log.

    skip_refusers: a tenant that refused this machine `workday_refusals_to_skip` scans in a row (Workday blocks
    GitHub's IPs for whole shards such as wd3 / wd103) is left to the Mac's daily refresh and only re-tried here
    every `workday_refuser_retry_days`, so it stops eating this scan's slots. The Mac passes False.

    mac_backoff (the Mac's refresh): a tenant refused `workday_mac_refusals_to_back_off` times in a row is retried
    only every `workday_mac_retry_days_never` days (never answered) or `workday_mac_retry_days_seen` days (has
    answered before); one success resets the count. Its last good result stays shared meanwhile."""
    adopted = adopt_shared(companies, cache)
    lim = profile.get("limits", {}) or {}
    every = float(lim.get("workday_every_hours", 24)) * 3600
    per_scan = int(lim.get("workday_per_scan", 45))
    max_refusals = int(lim.get("workday_refusals_to_skip", 3))
    retry_after = float(lim.get("workday_refuser_retry_days", 3)) * 86400
    mac_refusals = int(lim.get("workday_mac_refusals_to_back_off", 4))
    mac_retry_never = float(lim.get("workday_mac_retry_days_never", 7)) * 86400
    mac_retry_seen = float(lim.get("workday_mac_retry_days_seen", 2)) * 86400
    now = time.time()
    wd = [c for c in companies if c.get("ats") == "workday"]
    due, mac_only, backed_off = [], 0, 0
    for c in wd:
        st = cache.get(_state_key(c)) or {}
        c["_wd_refresh"] = False
        if skip_refusers and st.get("refusals", 0) >= max_refusals and now - st.get("tried", 0) < retry_after:
            c["_wd_mac_only"] = True
            mac_only += 1
            continue
        if mac_backoff and st.get("refusals", 0) >= mac_refusals:
            # The Mac too: a tenant that keeps refusing it (wd3 tenants that reject this client) is tried weekly,
            # or every couple of days if it has answered before, instead of costing every run minutes of waits.
            wait = mac_retry_seen if st.get("at") else mac_retry_never
            if now - st.get("tried", 0) < wait:
                backed_off += 1
                continue
        if "jobs" not in st or now - st.get("at", 0) >= every or st.get("failed"):
            due.append((c, st))
    # never fetched or failed last time, then FAANG+ / priority, then the stalest
    due.sort(key=lambda cs: ("jobs" in cs[1] and not cs[1].get("failed"), not is_big(cs[0]), cs[1].get("at", 0)))
    for rank, (c, _st) in enumerate(due[:per_scan]):
        c["_wd_refresh"], c["_wd_rank"] = True, rank
    out = {"workday": len(wd), "from_mac": adopted, "left_to_mac": mac_only, "due": len(due),
           "refreshing": min(len(due), per_scan)}
    if mac_backoff:
        out["backed_off"] = backed_off
    return out


def _dump(jobs):
    return [dataclasses.asdict(j) for j in jobs]


def _load(rows):
    names = {f.name for f in dataclasses.fields(Job)}
    return [Job(**{k: v for k, v in r.items() if k in names}) for r in rows or []]


def _find_location_facets(facets, out, tiers=(loc.BAY, loc.CA)):
    for f in facets or []:
        param = f.get("facetParameter") or ""
        values = f.get("values") or []
        if values and "values" in values[0]:
            _find_location_facets(values, out, tiers)
            continue
        if param.lower() in ("locations", "locationhierarchy1", "locationhierarchy2", "location", "primarylocation") \
                or "location" in param.lower():
            for v in values:
                tier = loc.classify([v.get("descriptor", "")])
                if tier in tiers:
                    out.setdefault(param, []).append(v["id"])


US_NAME = re.compile(r"^(united states( of america)?|usa|us)$", re.I)


def _find_country_facet(facets, out):
    """The United States value of the tenant's country facet ({param: [id]}), if it has one."""
    for f in facets or []:
        param = f.get("facetParameter") or ""
        values = f.get("values") or []
        if values and "values" in values[0]:
            _find_country_facet(values, out)
            continue
        if "country" in param.lower():
            for v in values:
                if US_NAME.match((v.get("descriptor") or "").strip()):
                    out.setdefault(param, []).append(v["id"])


def _posted(text):
    t = (text or "").lower()
    now = time.time()
    if "today" in t:
        return now
    if "yesterday" in t:
        return now - 86400
    m = re.search(r"(\d+)\+?\s*days?", t)
    return now - int(m.group(1)) * 86400 if m else None


def fetch(company: dict, ctx) -> list:
    """Refresh this tenant if plan() picked it, else re-serve its last good result (roles stay listed)."""
    key = _state_key(company)
    st = ctx.cache.get(key) or {}
    if company.get("_wd_refresh", True) and time.time() > _CFG["deadline"]:
        company["_wd_refresh"] = False           # out of time this scan: still due, first in line next scan
    if not company.get("_wd_refresh", True) and "jobs" not in st:
        raise Deferred("refreshed by the Mac's daily Workday run (Workday refuses GitHub for this tenant)"
                       if company.get("_wd_mac_only") else "waiting for its daily Workday slot")
    if not company.get("_wd_refresh", True):
        ctx.market.extend(_load(st.get("market")))
        ctx.stats.setdefault(company["name"], {})["workday"] = f"cached from {time.strftime('%m-%d %H:%M', time.gmtime(st['at']))} UTC"
        return _load(st["jobs"])
    market: list = []
    try:
        jobs = _fetch_live(company, ctx, market)
    except ShardResting as exc:
        if "jobs" not in st:
            raise Deferred(f"left to the Mac's Workday run ({exc})")
        ctx.market.extend(_load(st.get("market")))
        ctx.stats.setdefault(company["name"], {})["workday"] = \
            f"cached from {time.strftime('%m-%d %H:%M', time.gmtime(st['at']))} UTC ({exc})"
        return _load(st["jobs"])
    except Exception as exc:
        if isinstance(exc, RateLimited):   # count refusals in a row; plan() hands repeat refusers to the Mac
            ctx.cache.put(key, refusals=st.get("refusals", 0) + 1, tried=time.time())
        if "jobs" in st:   # keep the last good result listed; retry first next scan
            ctx.cache.put(key, failed=f"{type(exc).__name__}: {exc}"[:200])
            ctx.market.extend(_load(st.get("market")))
            log.warning("%s: Workday refresh failed (%s); kept the result from %s", company["name"], exc,
                        time.strftime("%m-%d %H:%M", time.gmtime(st["at"])))
            return _load(st["jobs"])
        ctx.cache.put(key, failed=f"{type(exc).__name__}: {exc}"[:200])
        raise
    ctx.cache.put(key, at=time.time(), jobs=_dump(jobs), market=_dump(market), failed="", refusals=0,
                  tried=time.time())
    ctx.market.extend(market)
    return jobs


def _fetch_live(company: dict, ctx, market: list) -> list:
    host, tenant, site = company["host"], company["tenant"], company["site"]
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    headers = {"Accept": "application/json", "Content-Type": "application/json"}

    first = post_json(f"{base}/jobs", {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": ""}, headers=headers)
    facets = {}
    scope_us = company.get("scope") == "us" or loc.us_wide(company["name"], ctx.profile)
    if scope_us:                                         # 💵 every US role (FAANG+ and scope: us companies)
        _find_country_facet(first.get("facets"), facets)
    else:
        _find_location_facets(first.get("facets"), facets,
                              tuple(t for t in (loc.BAY, loc.CA, loc.TX) if loc.wanted(t, ctx.profile)))
    # Prefer the most specific facet ("locations" / Sites) when several match.
    if "locations" in facets:
        facets = {"locations": facets["locations"]}
    elif facets:
        k = next(iter(facets))
        facets = {k: facets[k]}

    data = post_json(f"{base}/jobs", {"appliedFacets": facets, "limit": PAGE, "offset": 0, "searchText": ""},
                     headers=headers) if facets else first
    # scope: us reads the newest 500 US postings by default (new-grad roles are recent; keeps each scan short)
    total = min(data.get("total", 0), int(company.get("max_pages", 25 if company.get("scope") == "us" else 200)) * PAGE)
    postings = list(data.get("jobPostings", []))

    limited: list = []

    def page(offset):
        try:
            return _page(offset)
        except (RateLimited, ShardResting) as exc:   # a partial list must fail the refresh, not shrink it
            limited.append(exc)
            raise

    def _page(offset):
        return post_json(f"{base}/jobs", {"appliedFacets": facets, "limit": PAGE, "offset": offset, "searchText": ""},
                         headers=headers).get("jobPostings", [])

    for rows in pmap(page, range(PAGE, total, PAGE), workers=2):
        postings.extend(rows)
    if limited:   # a partial list would drop (and later close) roles: fail the refresh, keep the last good one
        raise limited[0]

    if not scope_us and loc.new_grad_cfg(ctx.profile):
        # 🗽 the location facets above only list CA / TX roles: also ask for new-grad roles anywhere (first page of
        # each search, ranked by relevance), keeping only titles that say new grad / early career (2026-12-14)
        have = {p.get("externalPath") for p in postings}
        for q in ("new grad", "early career", "university graduate"):
            try:
                rows = post_json(f"{base}/jobs", {"appliedFacets": {}, "limit": PAGE, "offset": 0, "searchText": q},
                                 headers=headers).get("jobPostings", [])
            except Exception as exc:           # never let the extra search fail the tenant's refresh
                log.debug("%s: Workday new-grad search %r failed: %s", company["name"], q, exc)
                continue
            for p in rows:
                if p.get("externalPath") not in have and loc.NEW_GRAD_TITLE.search(p.get("title", "")):
                    have.add(p.get("externalPath"))
                    p["_new_grad_search"] = True
                    postings.append(p)

    candidates = []
    for p in postings:
        title = p.get("title", "")
        lt = p.get("locationsText", "")
        # "3 Locations" can't be judged until the detail call; otherwise check now.
        known = None if (re.match(r"^\d+ Locations?$", lt) or (facets and not scope_us and not p.get("_new_grad_search"))) \
            else [lt]
        if scope_us:
            ok = ctx.gate.check(title, company["name"])[0] if known is None else \
                ctx.screen(title, known, company["name"]) is not None
        else:
            ok = ctx.prefilter(title, known, company["name"])
        if ok:
            candidates.append(p)

    def detail(p):
        try:
            return _detail(p)
        except (RateLimited, ShardResting) as exc:   # a partial list must fail the refresh, not shrink it
            limited.append(exc)
            raise

    def _done(rec):   # a readable description, or given up after DETAIL_TRIES empty answers
        return bool(rec) and "d" in rec and (readable_description(rec["d"]) or rec.get("tries", 1) >= DETAIL_TRIES)

    def _detail(p):
        key = f"workday:{tenant}:{p['externalPath']}"
        cached = ctx.cache.get(key)
        if _done(cached):
            return p, cached
        info = get_json(f"{base}{p['externalPath']}", headers=headers).get("jobPostingInfo", {})
        rec = {
            "d": html_to_text(info.get("jobDescription", "")),
            "locs": [info.get("location", "")] + list(info.get("additionalLocations") or []),
            "url": info.get("externalUrl") or f"https://{host}/{site}{p['externalPath']}",
            "start": info.get("startDate"),
            # an empty answer used to be cached for good, so the job never got a description (❓ forever)
            "tries": (cached or {}).get("tries", 1 if cached else 0) + 1,
        }
        if cached and readable_description(cached.get("d") or "") and not readable_description(rec["d"]):
            rec["d"] = cached["d"]
        ctx.cache.put(key, **rec)
        return p, rec

    fresh = [p for p in candidates if not _done(ctx.cache.get(f"workday:{tenant}:{p['externalPath']}"))]
    cached = [p for p in candidates if p not in fresh]
    todo = cached + fresh[: ctx.detail_budget]
    jobs = []
    details = pmap(detail, todo, workers=2)
    if limited:
        raise limited[0]
    for p, rec in details:
        locs = [l for l in rec["locs"] if l] or [p.get("locationsText", "")]
        # CA / TX / remote-US (and FAANG+ anywhere in the US) -> jobs; elsewhere in the US -> the 💵 pool.
        # Before: everything outside CA/TX/remote was dropped here, so NVIDIA's Seattle roles never got the 💵 check.
        verdict = ctx.screen(p["title"], locs, company["name"]) if scope_us else \
            ("keep" if ctx.prefilter(p["title"], locs, company["name"]) else None)   # 🗽 new-grad titles anywhere in the US
        if not verdict:
            continue
        posted = None
        if rec.get("start"):
            try:
                posted = datetime.fromisoformat(rec["start"]).timestamp()
            except ValueError:
                pass
        (jobs if verdict == "keep" else market).append(Job(
            source="workday", company=company["name"], title=p["title"].strip(), url=rec["url"],
            native_id=(p.get("bulletFields") or [p["externalPath"]])[0], locations=locs,
            description=rec["d"], posted_at=posted or _posted(p.get("postedOn")),
        ))
    ctx.stats.setdefault(company["name"], {})["deferred_details"] = max(0, len(fresh) - ctx.detail_budget)
    return jobs
