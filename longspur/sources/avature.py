"""Avature career sites (e.g. jobs.ea.com/en_US/careers): server-rendered search pages list title and
location; descriptions come from each JobDetail page.

config:
  - name: Electronic Arts
    ats: avature
    list_url: https://jobs.ea.com/en_US/careers/SearchJobs/?listFilterMode=1
    pages: 6            # 50 results per page
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap


def fetch(company: dict, ctx) -> list:
    rows, seen = [], set()
    sep = "&" if "?" in company["list_url"] else "?"
    offset = 0                    # some sites (apply.deloitte.com) ignore jobRecordsPerPage and serve 10 a page
    for page in range(int(company.get("pages", 6))):
        url = f"{company['list_url']}{sep}jobRecordsPerPage=50&jobOffset={offset}"
        soup = BeautifulSoup(get_text(url, headers={"Accept": "text/html"}), "html.parser")
        found = 0
        for a in soup.select('a.link_result[href*="/JobDetail/"], h3 a[href*="/JobDetail/"]'):
            href = a["href"].split("?")[0]
            if href in seen:
                continue
            seen.add(href)
            found += 1
            art = a.find_parent("article") or a.find_parent("li") or a.parent
            place = art.select_one(".list-item-location") if art else None
            if place is None and art:    # Deloitte: "Deloitte US | Deloitte Consulting LLP | Lake Mary, Florida, United States"
                spans = art.select(".article__header__text__subtitle span")
                place = spans[-1] if spans else None
            rows.append((href, a.get_text(" ", strip=True), [place.get_text(" ", strip=True)] if place else None))
        if not found:
            break
        offset += found
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)
    cands = [r for r in rows if ctx.prefilter(r[1], r[2])]

    def detail(r):
        key = f"avature:{r[0]}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            page = BeautifulSoup(get_text(r[0], headers={"Accept": "text/html"}), "html.parser")
            body = page.select_one(".article--details, .section__content, main") or page
            rec = {"d": html_to_text(str(body))[:20000]}
            ctx.cache.put(key, **rec)
        return r, rec

    return [Job(source="avature", company=company["name"], title=title, url=url,
                native_id=(re.search(r"/(\d+)/?$", url) or re.search(r"(.*)", url)).group(1),
                locations=locs or [], description=rec["d"])
            for (url, title, locs), rec in pmap(detail, cands[: ctx.detail_budget], workers=4)]
