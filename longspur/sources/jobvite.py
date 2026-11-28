"""Jobvite career sites (jobs.jobvite.com/<slug>/jobs): the listing page is plain HTML with titles and
locations; descriptions come from each job page.

config: {ats: jobvite, id: nutanix}
"""
from __future__ import annotations

from urllib.parse import urljoin

from bs4 import BeautifulSoup

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap


def fetch(company: dict, ctx) -> list:
    slug = company["id"]
    base = f"https://jobs.jobvite.com/{slug}/jobs?nl=1"  # nl=1 skips the redirect to an iframe-embedding site
    soup = BeautifulSoup(get_text(base, headers={"Accept": "text/html"}), "html.parser")
    rows, seen = [], set()
    # Full listing is a table (td.jv-job-list-name / td.jv-job-list-location); featured jobs use divs.
    for a in soup.select(f'a[href*="/{slug}/job/"]'):
        url = urljoin(base, a["href"]).split("?")[0]
        if url in seen:
            continue
        seen.add(url)
        box = a.find_parent("tr") or a.find_parent(class_="jv-featured-job") or a.parent
        title = a.select_one(".jv-job-list-name").get_text(" ", strip=True) if a.select_one(".jv-job-list-name") \
            else a.get_text(" ", strip=True)
        place = box.select_one(".jv-job-list-location, .jv-featured-job-location") if box else None
        loc_text = " ".join(place.get_text(" ", strip=True).split()) if place else ""
        # "2 Locations" hides the real list: leave location unknown so the detail page decides.
        rows.append((url, title, [loc_text] if loc_text and "Locations" not in loc_text else None))
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)
    cands = [r for r in rows if ctx.prefilter(r[1], r[2])]

    def detail(r):
        url, title, locs = r
        key = f"jobvite:{url}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            page = BeautifulSoup(get_text(url, headers={"Accept": "text/html"}), "html.parser")
            body = page.select_one(".jv-job-detail-description") or page
            meta = page.select_one(".jv-job-detail-meta")
            rec = {"d": html_to_text(str(body))[:20000],
                   "l": " ".join(meta.get_text(" ", strip=True).split()) if meta else ""}
            ctx.cache.put(key, **rec)
        return r, rec

    jobs = []
    for (url, title, locs), rec in pmap(detail, cands[: ctx.detail_budget], workers=4):
        locs = locs or [l.strip() for l in rec.get("l", "").split("·")[-1:] if l.strip()]
        if not ctx.prefilter(title, locs or None):
            continue
        jobs.append(Job(source="jobvite", company=company["name"], title=title, url=url,
                        native_id=url.rstrip("/").split("/")[-1], locations=locs, description=rec["d"]))
    return jobs
