"""Oracle Taleo career sections (<company>.taleo.net/careersection/<section>): LBNL, UT Southwestern, ...

Search is a JSON endpoint (POST careersection/rest/jobboard/searchjobs, 25 a page) returning each requisition's
number, title and date. A job page embeds its full text in the "initialHistory" form field ("!|!"-separated,
URL-encoded); the description is its longest chunk. The portal id comes from the section's search page.

config: {ats: taleo, host: lbl.taleo.net, section: "5", location: "Berkeley, CA"}
  location: where the section's jobs are, used when the search shows no location column (single-site employers)
  optional: portal (read from the page when absent), keywords: [...]
Every US role is read: CA/TX/remote ones are returned, the rest go to ctx.market (the 💵 $100k+ pool).
"""
from __future__ import annotations

import re
from datetime import datetime
from urllib.parse import unquote

from ..http import get_text, post_json
from ..models import Job
from ..text import html_to_text
from . import pmap


def portal_id(html: str) -> str:
    m = re.search(r"portal=(\d+)", html)
    return m.group(1) if m else ""


def _query(keyword: str, page: int) -> dict:
    return {"multilineEnabled": False, "sortingSelection": {"sortBySelectionParam": "3", "ascendingSortingOrder": "false"},
            "fieldData": {"fields": {"KEYWORD": keyword, "LOCATION": ""}, "valid": True},
            "filterSelectionParam": {"searchFilterSelections": []},
            "advancedSearchFiltersSelectionParam": {"searchFilterSelections": []}, "pageNo": page}


def parse_search(data: dict, default_location: str) -> list:
    """[(contest number, title, posted text, [locations])] from one search response."""
    out = []
    for r in data.get("requisitionList") or []:
        col = r.get("column") or []
        if len(col) < 2:
            continue
        locs = [re.sub(r"\s+", " ", str(l)).strip(" []\"") for l in r.get("locationsColumns") or [] if l] or \
            ([default_location] if default_location else [])
        out.append((str(col[0]), str(col[1]).strip(), str(col[2]) if len(col) > 2 else "", locs))
    return out


def description(html: str) -> str:
    m = re.search(r'name="initialHistory"[^>]*value="([^"]*)"', html)
    if not m:
        return ""
    chunks = unquote(m.group(1)).split("!|!")
    return html_to_text(max(chunks, key=len).replace("\\:", ":")) if chunks else ""


def fetch(company: dict, ctx) -> list:
    host, section = company["host"], str(company["section"])
    root = f"https://{host}/careersection"
    portal = str(company.get("portal") or portal_id(get_text(f"{root}/{section}/jobsearch.ftl", params={"lang": "en"})))
    if not portal:
        raise RuntimeError(f"no Taleo portal id on {root}/{section}/jobsearch.ftl")
    found = {}
    for kw in company.get("keywords") or [""]:
        for page in range(1, int(company.get("max_pages", 40)) + 1):
            data = post_json(f"{root}/rest/jobboard/searchjobs?lang=en&portal={portal}", _query(kw, page),
                             headers={"tz": "GMT-08:00"})
            rows = parse_search(data, company.get("location", ""))
            for r in rows:
                found.setdefault(r[0], r)
            paging = data.get("pagingData") or {}
            if not rows or page * int(paging.get("pageSize") or 25) >= int(paging.get("totalCount") or 0):
                break
    ctx.stats.setdefault(company["name"], {})["board_total"] = len(found)
    picked = [(r, v) for r in found.values() for v in [ctx.screen(r[1], r[3])] if v]

    def detail(item):
        (no, *_), _v = item
        key = f"taleo:{host}:{no}"
        rec = ctx.cache.get(key)
        if not (rec and "d" in rec):
            rec = {"d": description(get_text(f"{root}/{section}/jobdetail.ftl", params={"job": no, "lang": "en"}))}
            ctx.cache.put(key, **rec)
        return item, rec

    jobs = []
    for ((no, title, posted, locs), verdict), rec in pmap(detail, picked[: ctx.detail_budget], workers=4):
        ts = None
        try:
            ts = datetime.strptime(posted, "%b %d, %Y").timestamp()
        except ValueError:
            pass
        (jobs if verdict == "keep" else ctx.market).append(Job(
            source="taleo", company=company["name"], title=title,
            url=f"{root}/{section}/jobdetail.ftl?job={no}", native_id=no, locations=locs,
            description=rec["d"], posted_at=ts,
        ))
    return jobs
