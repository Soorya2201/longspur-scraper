"""Live smoke tests: one real site per job-board system, so a site that changes its pages shows up here first.
They hit the internet, so they only run with LONGSPUR_LIVE=1:  LONGSPUR_LIVE=1 python -m pytest tests/test_live.py
"""
import os

import pytest

from longspur.sources import registry

pytestmark = pytest.mark.skipif(os.environ.get("LONGSPUR_LIVE") != "1", reason="set LONGSPUR_LIVE=1 to hit live sites")

SITES = [
    {"name": "SRI International", "ats": "icims", "host": "careers-sri.icims.com"},
    {"name": "Super Micro Computer", "ats": "successfactors", "base": "https://jobs.supermicro.com"},
    {"name": "Lawrence Berkeley National Laboratory", "ats": "taleo", "host": "lbl.taleo.net", "section": "5",
     "location": "Berkeley, CA"},
    {"name": "BCG", "ats": "phenom", "base": "https://careers.bcg.com/global/en", "keywords": ["software engineer"]},
    {"name": "Hewlett Packard Enterprise", "ats": "workday", "host": "hpe.wd5.myworkdayjobs.com", "tenant": "hpe",
     "site": "acjobsite", "scope": "us", "max_pages": 5},
    {"name": "Fortinet", "ats": "oracle", "host": "edel.fa.us2.oraclecloud.com", "site": "CX_2001", "scope": "us",
     "keywords": ["software engineer"]},
    {"name": "Uber", "ats": "oracle", "host": "iaziqy.fa.ocs.oraclecloud.com", "site": "UberCareers"},
]


@pytest.mark.parametrize("site", SITES, ids=[s["name"] for s in SITES])
def test_site_reads_jobs(site, ctx):
    jobs = registry()[site["ats"]](site, ctx)
    seen = jobs + ctx.market
    assert seen, f"{site['name']}: no CA/TX/remote or other-US roles read"
    for j in seen:
        assert j.title and j.url.startswith("http") and j.locations, j
    assert any(len(j.description) > 200 for j in seen), "descriptions are empty: the detail parser broke"
