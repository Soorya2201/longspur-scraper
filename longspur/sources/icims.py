"""iCIMS classic career portals (careers-<company>.icims.com): SRI, Schwab, ICE, Liberty Mutual, ...

The search page lists every opening with plain HTTP (keyword searches need a cookie, the full list doesn't),
20 a page via ?pr=<page>, and each link carries the title as its slug, so off-target roles are dropped before
any detail request. Each job page embeds a schema.org JobPosting (title, locations, description, date).

config: {ats: icims, host: careers-sri.icims.com}
Every US role is read: CA/TX/remote ones are returned, the rest go to ctx.market (the 💵 $100k+ pool).
"""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import unquote

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap
from .jsonld import jobposting_locations, parse_jobposting


def listing_links(html: str, host: str) -> dict:
    """{job id: title from the slug} for every job link on one search page."""
    out = {}
    for jid, slug in re.findall(rf'href="https?://{re.escape(host)}/jobs/(\d+)/([^/"?]+)/job', html):
        out.setdefault(jid, re.sub(r"\s+", " ", unquote(slug).replace("-", " ")).strip())
    return out


def parse_job(html: str) -> dict:
    """{title, locations, description, posted} from a job page's JobPosting, or {} when it has none."""
    jp = parse_jobposting(html)
    if not jp:
        return {}
    posted = None
    try:
        posted = datetime.fromisoformat(str(jp.get("datePosted", "")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    return {"t": html_to_text(jp.get("title") or ""), "locs": jobposting_locations(jp),
            "d": html_to_text(jp.get("description") or ""), "posted": posted}


def fetch(company: dict, ctx) -> list:
    host = company["host"]
    found = {}
    for pr in range(int(company.get("max_pages", 30))):
        page = listing_links(get_text(f"https://{host}/jobs/search", params={"ss": 1, "in_iframe": 1, "pr": pr}), host)
        new = {k: v for k, v in page.items() if k not in found}
        if not new:
            break
        found.update(new)
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(found)
    picked = [jid for jid, slug in found.items() if ctx.gate.check(slug)[0]]   # slug title: free screen

    def detail(jid):
        key = f"icims:{host}:{jid}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            rec = parse_job(get_text(f"https://{host}/jobs/{jid}/job", params={"in_iframe": 1})) or {"d": ""}
            ctx.cache.put(key, **rec)
        return jid, rec

    jobs = []
    for jid, rec in pmap(detail, picked[: ctx.detail_budget], workers=4):
        title, locs = rec.get("t") or found[jid], rec.get("locs") or []
        verdict = ctx.screen(title, locs)          # CA/TX/remote -> jobs, rest of the US -> 💵 pool, else drop
        if not verdict:
            continue
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="icims", company=company["name"], title=title, url=f"https://{host}/jobs/{jid}/job",
            native_id=jid, locations=locs, description=rec.get("d", ""), posted_at=rec.get("posted"),
        ))
    return jobs
