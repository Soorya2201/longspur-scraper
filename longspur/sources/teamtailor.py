"""Teamtailor career sites: the public jobs.rss feed includes full descriptions and locations.

config: {ats: teamtailor, host: careers.spectrocloud.com}
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

from ..http import get_text
from ..models import Job
from ..text import html_to_text

TT = "{https://teamtailor.com/locations}"


def fetch(company: dict, ctx) -> list:
    root = ET.fromstring(get_text(f"https://{company['host']}/jobs.rss", headers={"Accept": "application/rss+xml"}))
    jobs = []
    for item in root.iter("item"):
        title = item.findtext("title", "")
        locs = []
        for l in item.iter(f"{TT}location"):
            locs.append(", ".join(x for x in [l.findtext(f"{TT}city"), l.findtext(f"{TT}country")] if x))
        if item.findtext("remoteStatus", "") == "fully":
            locs.append("Remote")
        if not ctx.prefilter(title, [l for l in locs if l] or None):
            continue
        link = item.findtext("link", "")
        posted = None
        try:
            posted = parsedate_to_datetime(item.findtext("pubDate", "")).timestamp()
        except (TypeError, ValueError):
            pass
        jobs.append(Job(source="teamtailor", company=company["name"], title=title.strip(), url=link,
                        native_id=re.sub(r"\D", "", link.split("/jobs/")[-1].split("-")[0]) or link,
                        locations=locs, description=html_to_text(item.findtext("description", "")), posted_at=posted))
    return jobs
