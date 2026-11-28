from __future__ import annotations

from ..http import get_json
from . import skip_intern
from ..models import Job
from ..text import html_to_text


def fetch(company: dict, ctx) -> list:
    site = company["id"]
    jobs, skip, total = [], 0, 0
    while True:
        page = get_json(f"https://api.lever.co/v0/postings/{site}", params={"mode": "json", "skip": skip, "limit": 100})
        if not isinstance(page, list) or not page:
            break
        total += len(page)
        for p in page:
            cats = p.get("categories") or {}
            locs = cats.get("allLocations") or [cats.get("location", "")]
            if (cats.get("commitment") or "").lower().startswith("intern") and skip_intern(ctx, p.get("text", "")):
                continue
            verdict = ctx.screen(p.get("text", ""), locs)
            if not verdict:
                continue
            parts = [p.get("descriptionPlain") or html_to_text(p.get("description", ""))]
            for block in p.get("lists", []):
                parts.append(block.get("text", ""))
                parts.append(html_to_text(block.get("content", "")))
            parts.append(p.get("additionalPlain") or "")
            sal = p.get("salaryRange") or {}
            (jobs if verdict == "keep" else ctx.market).append(Job(
                source="lever", company=company["name"], title=p["text"].strip(), url=p.get("hostedUrl", ""),
                native_id=p["id"], locations=[l for l in locs if l], description="\n".join(x for x in parts if x),
                posted_at=(p.get("createdAt") or 0) / 1000 or None,
                remote=(p.get("workplaceType") == "remote"),
                salary=f"${sal['min']:,}–${sal['max']:,}" if sal.get("min") and sal.get("max") else "",
            ))
        if len(page) < 100:
            break
        skip += 100
    ctx.stats.setdefault(company["name"], {})["board_total"] = total
    return jobs
