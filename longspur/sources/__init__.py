"""Crawlers. Each module exposes fetch(company: dict, ctx: Ctx) -> list[Job].

Contract: crawlers apply ctx.prefilter(title, locations) as early as possible so that
expensive per-job detail requests only happen for plausible matches, and they read and
write ctx.cache so a posting's description is downloaded once, not every 30 minutes.
"""
from __future__ import annotations

import gzip
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

from .. import locations as loc

log = logging.getLogger("longspur")


class DescCache:
    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        self.data: Dict[str, dict] = {}
        if path.exists():
            try:
                with gzip.open(path, "rt", encoding="utf-8") as fh:
                    self.data = json.load(fh)
            except Exception as exc:
                log.warning("description cache unreadable (%s); starting fresh", exc)

    def get(self, key: str) -> Optional[dict]:
        with self.lock:
            item = self.data.get(key)
            if item:
                item["seen"] = time.time()
            return item

    def put(self, key: str, **values) -> None:
        with self.lock:
            item = self.data.setdefault(key, {})
            item.update(values)
            item["seen"] = time.time()

    def save(self, max_idle_days: int = 21) -> None:
        cutoff = time.time() - max_idle_days * 86400
        with self.lock:
            self.data = {k: v for k, v in self.data.items() if v.get("seen", 0) >= cutoff}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(self.path, "wt", encoding="utf-8") as fh:
                json.dump(self.data, fh)


@dataclass
class Ctx:
    profile: dict
    gate: object
    cache: DescCache
    stats: Dict[str, dict] = field(default_factory=dict)
    market: list = field(default_factory=list)  # entry-level US roles outside CA/TX: skills report, or 💵 if $100k+
    sweep: dict = field(default_factory=dict)   # 🔭 board sweep bookkeeping (boards crawled / ok), see sources/sweep.py

    def screen(self, title: str, locations, company: str = "") -> Optional[str]:
        """'keep' for roles the README wants, 'market' for a matching title anywhere else in the US
        (counted only in the weekly skills analysis), None otherwise."""
        if self.prefilter(title, locations, company):
            return "keep"
        if locations and self.profile.get("analysis", {}).get("market_pool", True) \
                and self.gate.check(title, company)[0] and loc.is_us(locations):
            return "market"
        return None

    def prefilter(self, title: str, locations=None, company: str = "") -> bool:
        """Title gate + location. Pass company= from FAANG+ crawlers: under the 💵 rule any US location passes."""
        ok, _, _ = self.gate.check(title, company)
        if not ok:
            return False
        if locations is None:  # location unknown until detail fetch
            return True
        if loc.wanted(loc.classify(locations), self.profile):
            return True
        if not loc.is_us(locations):
            return False
        # 🗽 a title that says new grad / early career passes anywhere in the US, at every crawler: the 🗽 rule
        # in main.py used to see only the Greenhouse / Lever / Ashby pool, so a Workday / Eightfold / iCIMS
        # "Software Engineer - Early Career" outside CA / TX was dropped here first (2026-12-14)
        if loc.new_grad_cfg(self.profile) and loc.NEW_GRAD_TITLE.search(title or ""):
            return True
        return loc.us_wide(company, self.profile)

    @property
    def detail_budget(self) -> int:
        return int(self.profile.get("limits", {}).get("detail_budget_per_company", 120))


def pmap(fn, items, workers: int = 6) -> list:
    """Parallel map that drops (and logs) items whose call raised."""
    from concurrent.futures import ThreadPoolExecutor

    def safe(x):
        try:
            return fn(x)
        except Exception as exc:
            log.debug("detail fetch failed: %s", exc)
            errors.append(exc)
            return None

    items, errors = list(items), []
    with ThreadPoolExecutor(workers) as ex:
        got = [r for r in ex.map(safe, items) if r is not None]
    # each failure is a role lost this scan: say so (Rippling's 403s went unnoticed for lack of this)
    if errors and len(errors) >= max(1, len(items) // 4):
        log.warning("DETAILS LOST: %d of %d job pages failed in %s: %s", len(errors), len(items),
                    getattr(fn, "__module__", "?").rsplit(".", 1)[-1], str(errors[0])[:160])
    return got


def registry():
    from . import (amazon, apple, ashby, atlassian, avature, bamboohr, eightfold, firecrawl, gem, google, greenhouse,
                   ibm, icims, jibe, jobvite, jsonld, lever, microsoft, oracle, phenom, rippling, simplify, smartrecruiters, speedrun,
                   successfactors, sweep, taleo, teamtailor, tiktok, usc, workable, workday, yc)
    return {
        "greenhouse": greenhouse.fetch,
        "lever": lever.fetch,
        "ashby": ashby.fetch,
        "workday": workday.fetch,
        "usc": usc.fetch,
        "smartrecruiters": smartrecruiters.fetch,
        "microsoft": microsoft.fetch,      # Eightfold PCSX (Microsoft, Qualcomm)
        "pcsx": microsoft.fetch,
        "eightfold": eightfold.fetch,      # Eightfold apply/v2 (Netflix)
        "oracle": oracle.fetch,
        "jibe": jibe.fetch,
        "rippling": rippling.fetch,
        "bamboohr": bamboohr.fetch,
        "teamtailor": teamtailor.fetch,
        "gem": gem.fetch,
        "workable": workable.fetch,
        "jobvite": jobvite.fetch,
        "avature": avature.fetch,
        "atlassian": atlassian.fetch,
        "ibm": ibm.fetch,
        "firecrawl": firecrawl.fetch,
        "phenom": phenom.fetch,           # Phenom career sites (BCG): results embedded in the page
        "icims": icims.fetch,             # iCIMS classic portals (careers-<co>.icims.com)
        "successfactors": successfactors.fetch,   # SAP SuccessFactors Recruiting Marketing sites
        "taleo": taleo.fetch,             # Oracle Taleo career sections
        "speedrun": speedrun.fetch,
        "google": google.fetch,
        "apple": apple.fetch,
        "amazon": amazon.fetch,
        "jsonld": jsonld.fetch,
        "tiktok": tiktok.fetch,
        "simplify": simplify.fetch,
        "sweep": sweep.fetch,
        "yc": yc.fetch,                   # YC startups hiring now (ycombinator.com job pages)
    }


def skip_intern(ctx, title: str) -> bool:
    """For a posting the ATS marks as an internship: skip it unless 💼 internships are on (profile.yaml
    roles.internships.include) and its title says so too, so it lands in the Internships section, never in a
    full-time one."""
    gate = getattr(ctx, "gate", None)
    rx = getattr(gate, "intern_titles", None) if getattr(gate, "intern_ok", False) else None
    return not (rx and rx.search(title or ""))
