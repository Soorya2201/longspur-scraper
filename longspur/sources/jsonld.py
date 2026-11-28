"""Generic crawler for career sites with no known API.

Most career sites embed schema.org JobPosting JSON-LD on each job page (Google for Jobs requires it).
Given a listing page and a regex for job links, this collects job URLs, then reads each page's
JobPosting block: title, description, location, datePosted.

config:
  - name: Example Co
    ats: jsonld
    list_urls: ["https://example.com/careers?location=california"]
    link_pattern: '/careers/jobs/\\d+'      # regex for job-detail hrefs on the listing page
    max_jobs: 150
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap


def parse_jobposting(html: str):
    """Return the first JobPosting object found in a page's JSON-LD, or None."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            node = stack.pop()
            if isinstance(node, dict):
                t = node.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    return node
                stack.extend(v for v in node.values() if isinstance(v, (dict, list)))
            elif isinstance(node, list):
                stack.extend(node)
    return None


def jobposting_locations(jp: dict):
    out = []
    locs = jp.get("jobLocation") or []
    for l in locs if isinstance(locs, list) else [locs]:
        addr = (l or {}).get("address") or {}
        if isinstance(addr, str):
            out.append(addr)
            continue
        out.append(", ".join(x for x in [addr.get("addressLocality"), addr.get("addressRegion"),
                                          addr.get("addressCountry") if isinstance(addr.get("addressCountry"), str) else ""] if x))
    if jp.get("jobLocationType") == "TELECOMMUTE":
        out.append("Remote - US")
    return [l for l in out if l]


def fetch(company: dict, ctx) -> list:
    pattern = re.compile(company["link_pattern"])
    links = []
    for list_url in company["list_urls"]:
        soup = BeautifulSoup(get_text(list_url, headers={"Accept": "text/html"}), "html.parser")
        for a in soup.find_all("a", href=True):
            href = urljoin(list_url, a["href"]).split("#")[0]
            if pattern.search(href) and href not in links:
                links.append(href)
    links = links[: int(company.get("max_jobs", 150))]

    def detail(url):
        key = f"jsonld:{url}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            jp = parse_jobposting(get_text(url, headers={"Accept": "text/html"}))
            if not jp:
                return None
            rec = {"t": jp.get("title", ""), "d": html_to_text(jp.get("description", "")),
                   "locs": jobposting_locations(jp), "posted": jp.get("datePosted", "")}
            ctx.cache.put(key, **rec)
        return url, rec

    jobs = []
    for url, rec in pmap(detail, links, workers=4):
        if not ctx.prefilter(rec["t"], rec["locs"] or None):
            continue
        posted = None
        try:
            posted = datetime.fromisoformat(rec["posted"][:10]).timestamp() if rec.get("posted") else None
        except ValueError:
            pass
        jobs.append(Job(source="jsonld", company=company["name"], title=rec["t"].strip(), url=url, native_id=url,
                        locations=rec["locs"], description=rec["d"], posted_at=posted))
    return jobs
