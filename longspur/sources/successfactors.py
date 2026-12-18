"""SAP SuccessFactors career sites (Recruiting Marketing: jobs.supermicro.com, careers.qorvo.com, ...).

The search page is plain HTML, 25 rows a page via ?startrow=<n>, each row with the title, the job link and the
location, so title and location are screened before any detail request. Job pages carry schema.org microdata;
the description is the itemprop="description" element.

config: {ats: successfactors, base: "https://jobs.supermicro.com"}   (base may include a path: .../nrg)
optional: keywords: [...] (each keyword is its own search; a site with more than max_pages x 25 jobs, default
40 pages, is searched with KEYWORDS automatically). The newer "unified" layout (a JS app over
/services/recruiting/v1/jobs: Seagate, Norfolk Southern) gives facility names, not cities, and isn't read.
Every US role is read: CA/TX/remote ones are returned, the rest go to ctx.market (the 💵 $100k+ pool).
"""
from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

from ..http import get_text
from ..models import Job
from ..text import html_to_text
from . import pmap

PAGE = 25
KEYWORDS = ["software", "engineer", "developer", "data", "machine learning", "AI", "scientist", "analyst"]


def parse_rows(html: str) -> list:
    """[(href, title, location)] for each result row of a search page."""
    out = []
    for row in re.split(r'<tr class="data-row', html)[1:]:
        a = re.search(r'<a[^>]*href="([^"]*/job/[^"]+/\d+/?)"[^>]*class="jobTitle-link"[^>]*>(.*?)</a>', row, re.S) or \
            re.search(r'<a[^>]*class="jobTitle-link"[^>]*href="([^"]*/job/[^"]+/\d+/?)"[^>]*>(.*?)</a>', row, re.S)
        if not a:
            continue
        locs = re.findall(r'<span class="jobLocation">\s*(.*?)\s*</span>', row, re.S)
        out.append((a.group(1), unescape(re.sub(r"<[^>]+>", "", a.group(2))).strip(),
                    unescape(re.sub(r"\s+", " ", re.sub(r"<small.*?</small>|<[^>]+>", "", locs[-1], flags=re.S))).strip() if locs else ""))
    return out


def total_results(html: str) -> int:
    m = re.search(r"of <b>([\d,]+)</b>", html)
    return int(m.group(1).replace(",", "")) if m else 0


class _ItemProp(HTMLParser):
    """Inner HTML of the first element carrying itemprop=<name> (nested tags counted, so it isn't cut short)."""

    def __init__(self, name):
        super().__init__(convert_charrefs=False)
        self.name, self.depth, self.tag, self.parts, self.done = name, 0, None, [], False

    def handle_starttag(self, tag, attrs):
        if self.done:
            return
        if self.depth:
            self.depth += tag == self.tag
            self.parts.append(self.get_starttag_text() or "")
        elif dict(attrs).get("itemprop") == self.name:
            self.tag, self.depth = tag, 1

    def handle_endtag(self, tag):
        if self.depth and not self.done:
            if tag == self.tag:
                self.depth -= 1
                if not self.depth:
                    self.done = True
                    return
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if self.depth and not self.done:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def description(html: str) -> str:
    p = _ItemProp("description")
    p.feed(html)
    return html_to_text("".join(p.parts))


def fetch(company: dict, ctx) -> list:
    base = company["base"].rstrip("/")
    origin = re.match(r"https?://[^/]+", base).group(0)
    rows = {}
    max_pages = int(company.get("max_pages", 40))
    keywords = company.get("keywords")
    if not keywords:                       # a site bigger than the page cap is searched by keyword instead
        first = get_text(f"{base}/search/", params={"q": "", "startrow": 0})
        keywords = KEYWORDS if total_results(first) > max_pages * PAGE else [""]
    for kw in keywords:
        for page in range(max_pages):
            html = get_text(f"{base}/search/", params={"q": kw, "startrow": page * PAGE})
            got = parse_rows(html)
            for href, title, where in got:
                rows.setdefault(href, (title, where))
            if len(got) < PAGE or (page + 1) * PAGE >= total_results(html):
                break
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(rows)

    picked = [(href, t, w, v) for href, (t, w) in rows.items() for v in [ctx.screen(t, [w])] if v]

    def detail(item):
        href = item[0]
        key = f"successfactors:{href}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            rec = {"d": description(get_text(origin + href))}
            ctx.cache.put(key, **rec)
        return item, rec

    jobs = []
    for (href, title, where, verdict), rec in pmap(detail, picked[: ctx.detail_budget], workers=4):
        jid = re.search(r"/(\d+)/?$", href).group(1)
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="successfactors", company=company["name"], title=title, url=origin + href,
            native_id=jid, locations=[where], description=rec["d"],
        ))
    return jobs
