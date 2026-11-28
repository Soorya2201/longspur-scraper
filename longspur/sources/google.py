"""Google Careers. The results page embeds its job data (with full descriptions) in an
AF_initDataCallback 'ds:1' blob, so one request per 20 jobs gives everything we need.

config: {ats: google, location: "California, USA", levels: [EARLY]}
  levels: Google's own experience filter. EARLY = new grad / ~1 yr. Add MID to widen.
"""
from __future__ import annotations

import json
import re
import time

from .. import locations as loc
from ..http import get_text
from ..models import Job
from ..text import html_to_text

BASE = "https://www.google.com/about/careers/applications/jobs/results/"
DS1 = re.compile(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel", re.S)


def _page(params):
    html = get_text(BASE, params=params, headers={"Accept": "text/html"})
    m = DS1.search(html)
    if not m:
        return [], 0
    data = json.loads(m.group(1))
    return data[0] or [], data[2] if len(data) > 2 and data[2] else 0


def _field(row, i):
    try:
        v = row[i]
        return v[1] if isinstance(v, list) and len(v) > 1 else (v or "")
    except IndexError:
        return ""


def fetch(company: dict, ctx) -> list:
    jobs, seen = [], set()
    where = "United States" if loc.us_wide(company["name"], ctx.profile) else company.get("location", "California, USA")
    for level, place in [(lv, w) for lv in company.get("levels", ["EARLY"]) for w in (where if isinstance(where, list) else [where])]:
        page = 1
        while page <= int(company.get("max_pages", 40)):
            params = [("location", place), ("page", page)]
            if level:
                params.append(("target_level", level))
            rows, total = _page(params)
            if not rows:
                break
            for r in rows:
                jid = str(r[0])
                if jid in seen:
                    continue
                seen.add(jid)
                title = r[1] or ""
                locs = [l[0] for l in (r[9] or []) if l]
                if not ctx.prefilter(title, locs, company["name"]):
                    continue
                desc = "\n\n".join(html_to_text(_field(r, i)) for i in (10, 3, 4) if _field(r, i))
                slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
                jobs.append(Job(
                    source="google", company=company["name"], title=title.strip(), url=f"{BASE}{jid}-{slug}",
                    native_id=jid, locations=locs, description=desc,
                    posted_at=(r[12][0] if len(r) > 12 and r[12] else None),
                ))
            if page * 20 >= total:
                break
            page += 1
            time.sleep(0.3)
    return jobs
