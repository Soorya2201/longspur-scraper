"""Board discovery for the 🔭 board sweep.

Job-board systems have no "list every company" API, so the sweep needs a list of board names
(slugs) to crawl. This module collects slugs from places that link to job boards, checks each one
against the board API, and keeps the result in data/boards/registry.json:

  1. Public job-list feeds (Simplify new-grad + internships, other new-grad repos): every
     greenhouse.io / ashbyhq.com link in them names a board.
  2. Our own data: every Greenhouse / Ashby URL we have ever stored.
  3. Common Crawl's URL index (best effort; its API is often overloaded, then it's skipped).
  4. Web search through Firecrawl (only when FIRECRAWL_API_KEY is set; a few queries a week).
  5. Y Combinator: every US / remote YC company marked as hiring, tried under its YC name on both systems.

Boards already in config/companies.yaml are skipped (they are crawled directly). A board that
returns 404 on two weekly checks in a row is dropped. The scan refreshes the registry when it is
older than `sweep.refresh_days`; `python -m longspur.discover` forces a refresh.
"""
from __future__ import annotations

import csv
import json
import logging
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import yaml

from .http import get_json, get_text, post_json, session

log = logging.getLogger("longspur")

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "data" / "boards" / "registry.json"

SLUG_RE = {
    "greenhouse": re.compile(r"(?:job-boards|boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([A-Za-z0-9_-]+)"),
    "ashby": re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9._%-]+)"),
    "lever": re.compile(r"jobs\.lever\.co/([A-Za-z0-9._-]+)"),
    "workable": re.compile(r"apply\.workable\.com/([A-Za-z0-9_-]+)"),
    "rippling": re.compile(r"ats\.rippling\.com/(?:[a-z]{2}-[A-Z]{2}/)?([A-Za-z0-9_-]+)"),
    "bamboohr": re.compile(r"https?://([a-z0-9-]+)\.bamboohr\.com"),
}
YC_SYSTEMS = ("greenhouse", "ashby")     # where from_yc() tries a company's YC name
NOT_A_BOARD = {"embed", "jobs", "api", "job_app", "v1", "b", "meeting", "careers", "includes", "robots.txt", "www", "app", "j", "apply"}
DEFAULT_FEEDS = [
    "https://raw.githubusercontent.com/SimplifyJobs/New-Grad-Positions/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2026-Internships/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/vanshb03/New-Grad-2026/dev/.github/scripts/listings.json",
    "https://raw.githubusercontent.com/speedyapply/2026-SWE-College-Jobs/main/README.md",
]
CC_HOSTS = {"ashby": ["jobs.ashbyhq.com"], "greenhouse": ["job-boards.greenhouse.io", "boards.greenhouse.io"],
            "workable": ["apply.workable.com"], "rippling": ["ats.rippling.com"]}


def load() -> dict:
    if REGISTRY.exists():
        return json.loads(REGISTRY.read_text())
    return {"refreshed_at": 0, "boards": {}}


def save(reg: dict) -> None:
    REGISTRY.parent.mkdir(parents=True, exist_ok=True)
    reg["boards"] = dict(sorted(reg["boards"].items()))
    REGISTRY.write_text(json.dumps(reg, indent=1, sort_keys=True) + "\n")


def _slugs(text: str, names=None) -> dict:
    """{(ats, slug): company name or ""} for every board link in text."""
    out = {}
    for ats, rx in SLUG_RE.items():
        for m in rx.finditer(text):
            slug = m.group(1).strip(".")
            slug = slug if ats == "lever" else slug.lower()      # Lever's names are case-sensitive
            if slug and slug.lower() not in NOT_A_BOARD:
                out.setdefault((ats, slug), "")
    return out


def from_feeds(urls) -> dict:
    found = {}
    for url in urls:
        try:
            text = get_text(url, timeout=60)
        except Exception as exc:
            log.info("discover: feed %s failed: %s", url, exc)
            continue
        if url.endswith(".json"):
            try:
                for item in json.loads(text):  # Simplify-style listings carry the company name
                    for key in _slugs(item.get("url", "")):
                        if item.get("company_name"):
                            found[key] = item["company_name"]
                        else:
                            found.setdefault(key, "")
            except ValueError:
                pass
        for key in _slugs(text):
            found.setdefault(key, "")
    return found


def from_own_data() -> dict:
    found = {}
    path = ROOT / "data" / "all_jobs.csv"
    if path.exists():
        with path.open(encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                for key in _slugs(row.get("url", "")):
                    found.setdefault(key, row.get("company", ""))
    return found


def from_common_crawl(max_pages: int = 20) -> dict:
    """Best effort: the index API is often overloaded (504s), so one plain attempt, no retries,
    and the first failure ends the whole step."""
    found = {}
    try:
        index = requests.get("https://index.commoncrawl.org/collinfo.json", timeout=30).json()[0]["cdx-api"]
        for ats, hosts in CC_HOSTS.items():
            for host in hosts:
                for page in range(max_pages):
                    r = requests.get(index, params={"url": f"{host}/*", "output": "text", "fl": "url", "page": page},
                                     timeout=60)
                    if r.status_code == 400 or not r.text.strip():  # past the last page
                        break
                    r.raise_for_status()
                    found.update({k: "" for k in _slugs(r.text) if k[0] == ats and k not in found})
    except Exception as exc:
        log.info("discover: Common Crawl unavailable (%s); kept %d boards from it", exc, len(found))
    return found


def from_search(queries, limit: int = 50) -> dict:
    key = os.environ.get("FIRECRAWL_API_KEY")
    found = {}
    if not key or not queries:
        return found
    for q in queries:
        try:
            data = post_json("https://api.firecrawl.dev/v2/search", {"query": q, "limit": limit},
                             headers={"Authorization": f"Bearer {key}"}, timeout=90)
        except Exception as exc:
            log.info("discover: search %r failed (%s)", q, exc)
            continue
        for item in (data.get("data") or {}).get("web", []) or []:
            found.update({k: v for k, v in _slugs(item.get("url", "")).items() if k not in found})
    return found


def from_yc(now: float | None = None) -> dict:
    """YC startups often name their board after their YC slug (halluminate -> jobs.ashbyhq.com/halluminate).
    Most have no board, and ~2,600 checks at once trip both APIs' limits (2026-12-29), so each weekly refresh tries
    a quarter of the names, plus every company that joined YC's directory in the last 60 days."""
    now = now or time.time()
    week = int(now // (7 * 86400)) % 4
    from .sources import yc
    try:
        rows = [c for c in json.loads(get_text(yc.HIRING, timeout=60)) if yc.eligible(c)]
    except Exception as exc:
        log.info("discover: YC list failed: %s", exc)
        return {}
    rows = [c for c in rows if int(c.get("id") or 0) % 4 == week or now - (c.get("launched_at") or 0) < 60 * 86400]
    return {(ats, c["slug"].lower()): c["name"] for c in rows for ats in YC_SYSTEMS}


LANE_URLS = {"lever": "https://api.lever.co/v0/postings/{}?mode=json&limit=100",
             "workable": "https://apply.workable.com/api/v1/widget/accounts/{}",
             "rippling": "https://api.rippling.com/platform/api/ats/v1/board/{}/jobs",
             "bamboohr": "https://{}.bamboohr.com/careers/list"}


def board_info(ats: str, slug: str):
    """(exists, company name, job count). Raises on network errors so a flaky check isn't a 404."""
    s = session()
    if ats == "greenhouse":
        r = s.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}", timeout=25)
        if r.status_code == 404:
            return False, "", 0
        r.raise_for_status()
        name = r.json().get("name") or ""
        jobs = s.get(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs", timeout=25).json().get("jobs", [])
        return True, name, len(jobs)
    if ats in LANE_URLS:
        try:
            data = get_json(LANE_URLS[ats].format(slug), timeout=25)
        except requests.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return False, "", 0
            raise
        rows = data if isinstance(data, list) else data.get("jobs") or data.get("result") or []
        return True, (data.get("name") or "") if isinstance(data, dict) else "", len(rows)
    r = s.get(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=25)
    if r.status_code == 404:
        return False, "", 0
    r.raise_for_status()
    count = len(r.json().get("jobs", []))
    name = ""
    try:
        q = ("query O($n: String!) { organization: organizationFromHostedJobsPageName("
             "organizationHostedJobsPageName: $n, searchContext: JobBoard) { name } }")
        data = post_json("https://jobs.ashbyhq.com/api/non-user-graphql?op=O",
                         {"operationName": "O", "variables": {"n": slug}, "query": q}, timeout=25)
        name = ((data.get("data") or {}).get("organization") or {}).get("name") or ""
    except Exception:
        pass
    return True, name, count


def _clean_name(name: str, slug: str) -> str:
    name = re.sub(r"\s*(careers?( page)?|jobs?|job board)\s*$", "", (name or "").strip(), flags=re.I).strip()
    return name or slug.replace("-", " ").title()


def refresh(profile: dict, companies: list, force: bool = False) -> dict:
    """Rebuild the registry when stale. Returns a small summary dict (empty when nothing ran)."""
    cfg = profile.get("sweep", {}) or {}
    reg = load()
    if not force and time.time() - reg.get("refreshed_at", 0) < float(cfg.get("refresh_days", 7)) * 86400:
        return {}
    t0 = time.time()
    configured = {(c["ats"], str(c.get("id", "")).lower()) for c in companies}
    found = {}
    sources = {
        "feeds": from_feeds(cfg.get("feeds") or DEFAULT_FEEDS),
        "own data": from_own_data(),
        "common crawl": from_common_crawl() if cfg.get("common_crawl", True) else {},
        "search": from_search(cfg.get("search_queries") or [], int(cfg.get("search_limit", 50))),
        "yc": from_yc(),
    }
    for label, got in sources.items():
        for key, name in got.items():
            entry = found.setdefault(key, {"name": "", "via": []})
            entry["name"] = entry["name"] or name
            entry["via"].append(label)
    boards = reg["boards"]
    # Check every candidate plus every known board (that's how dead boards get pruned).
    todo = sorted({k for k in found if (k[0], k[1].lower()) not in configured} |
                  {tuple(b.split(":", 1)) for b in boards if tuple(b.split(":", 1)) not in configured})

    def check(key):
        try:
            return key, board_info(*key)
        except Exception:
            return key, None

    # The lane systems ask for a slow client: only names we don't know yet, one at a time per system, up to 5 minutes
    # (the rest wait for the next refresh; the sweep itself reads the known boards all week).
    lane = {a: [k for k in todo if k[0] == a and f"{a}:{k[1]}" not in boards] for a in LANE_URLS}

    def check_lane(keys):
        out, end = [], time.time() + 300
        for k in keys:
            if time.time() > end:
                break
            out.append(check(k))
            time.sleep(1)
        return out

    with ThreadPoolExecutor(len(lane)) as lane_ex, ThreadPoolExecutor(16) as ex:
        running = [lane_ex.submit(check_lane, keys) for keys in lane.values()]
        results = list(ex.map(check, [k for k in todo if k[0] not in LANE_URLS]))
        for f in running:
            results += f.result()
    added = dropped = 0
    now = time.time()
    for (ats, slug), info in results:
        bkey = f"{ats}:{slug}"
        old = boards.get(bkey)
        if info is None:  # network error: keep whatever we had
            continue
        exists, name, count = info
        if not exists:
            if old:
                old["misses"] = old.get("misses", 0) + 1
                if old["misses"] >= 2:
                    del boards[bkey]
                    dropped += 1
            continue
        seed = found.get((ats, slug), {})
        if not old:
            added += 1
            old = boards[bkey] = {"first_seen": round(now)}
        old.update({"ats": ats, "slug": slug, "name": _clean_name(name or seed.get("name", "") or old.get("name", ""), slug),
                    "jobs": count, "misses": 0})
        old["via"] = sorted(set(old.get("via", [])) | set(seed.get("via", [])))
    for bkey in [b for b in boards if tuple(b.split(":", 1)) in configured]:
        del boards[bkey]  # now crawled directly
    reg["refreshed_at"] = round(now)
    save(reg)
    summary = {"boards": len(boards), "added": added, "dropped": dropped, "checked": len(todo),
               "found": {k: len(v) for k, v in sources.items()}, "seconds": round(time.time() - t0)}
    log.info("discover: %s", summary)
    return summary


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    profile = yaml.safe_load((ROOT / "config" / "profile.yaml").read_text())
    companies = yaml.safe_load((ROOT / "config" / "companies.yaml").read_text())
    print(json.dumps(refresh(profile, companies, force=True), indent=1))


if __name__ == "__main__":
    main()
