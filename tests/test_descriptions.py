"""Job descriptions: junk text is recognised, feed postings are read through each site's API, and a job whose
posting can't be read is saved as ❓ (match unknown) instead of a low title-only score."""
from __future__ import annotations

import json
from urllib.parse import urlparse

from longspur import main
from longspur.sources import simplify
from longspur.text import readable_description

REAL = (
    "You will work closely with experienced engineers, architects, product managers and designers to translate "
    "business requirements into functional software. This role combines frontend development, database "
    "development and application integration. Required qualifications: practical software development "
    "experience, data structures and algorithms, SQL and relational databases, React, APIs, unit testing and "
    "debugging. Preferred: experience integrating large language models into applications, Python, Java or "
    "TypeScript, CI/CD pipelines. Bachelor's degree in Computer Science or a related field. Benefits include "
    "medical, dental and vision insurance."
)


def test_junk_is_not_a_description():
    for junk in ["", "Oracle", "BambooHR", "Verisk Careers | Verisk", "Cummins Talent Acquisition",
                 "•  • on  • :  •  •  • :  •  :  :  • :  •  •  •  • " * 6,
                 "Powering our way of life. You are using an unsupported browser. To use this site, please use a "
                 "supported browser such as Chrome, Firefox, Edge or Safari. " * 4,
                 # IBM's feed teaser: a real sentence, but only a teaser
                 "Professional. A career in IBM Consulting is built on long-term client relationships and close "
                 "collaboration worldwide. You'll work with visionaries across multiple industries to improve the "
                 "hybrid cloud and AI journey for the most innovative and valuable companies in the world."]:
        assert not readable_description(junk), junk[:40]
    assert readable_description(REAL)


def test_score_unknown_is_saved():
    # it was missing from STABLE_FIELDS, so every ❓ was stripped from jobs.json and never shown
    assert "score_unknown" in main.STABLE_FIELDS


def test_oracle_cloud_feed_link_reads_the_requisition_api(monkeypatch):
    asked = []

    def fake(url, params=None, **kw):
        asked.append((urlparse(url).netloc, params["finder"]))
        return {"items": [{"ExternalDescriptionStr": f"<p>{REAL}</p>"}]}
    monkeypatch.setattr(simplify, "get_json", fake)
    monkeypatch.setattr(simplify, "get_text", lambda *a, **k: "<title>Oracle</title>")
    text = simplify.resolve_description(
        "https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_45001/job/100001")
    assert readable_description(text)
    assert asked == [("eeho.fa.us2.oraclecloud.com", 'ById;Id="100001",siteNumber=CX_45001')]
    asked.clear()
    simplify.resolve_description("https://careers.oracle.com/en/sites/jobsearch/job/100002")
    assert asked == [("eeho.fa.us2.oraclecloud.com", 'ById;Id="100002",siteNumber=CX_45001')]


def test_bamboohr_and_ukg_pro(monkeypatch):
    monkeypatch.setattr(simplify, "get_json", lambda url, **kw:
                        {"result": {"jobOpening": {"description": REAL}}} if url.endswith("/careers/412/detail") else {})
    assert simplify.resolve_description("https://geekplus.bamboohr.com/careers/412/") == REAL
    page = ('<script>var opportunity = new US.Opportunity.CandidateOpportunityDetail('
            + json.dumps({"Description": f"<p>{REAL}</p>"}) + ');</script>')
    monkeypatch.setattr(simplify, "get_text", lambda *a, **k: page)
    assert simplify.resolve_description(
        "https://recruiting.ultipro.com/X/JobBoard/abc/OpportunityDetail?opportunityId=1") == REAL


def test_feed_refetches_a_cached_page_title(ctx, monkeypatch):
    import time
    listing = {"id": "o1", "company_name": "Oracle", "title": "Software Engineer 1", "url": "u1",
               "locations": ["San Francisco, CA"], "active": True, "date_posted": time.time() - 3600}
    # cached by the old resolver: four tries, all of which saved the page title
    ctx.cache.put("simplify:o1", d="Oracle", tries=4)
    monkeypatch.setattr(simplify, "get_json", lambda url, **kw: [listing])
    monkeypatch.setattr(simplify, "resolve_description", lambda url: REAL)
    [job] = simplify.fetch({"name": "Simplify"}, ctx)
    assert job.description == REAL


def test_a_worse_answer_never_replaces_a_good_description(ctx, monkeypatch):
    import time
    listing = {"id": "o2", "company_name": "A", "title": "Software Engineer", "url": "u2",
               "locations": ["San Francisco, CA"], "active": True, "date_posted": time.time() - 3600}
    ctx.cache.put("simplify:o2", d="BambooHR", tries=1, v=simplify.RESOLVER_VERSION)
    monkeypatch.setattr(simplify, "get_json", lambda url, **kw: [listing])
    monkeypatch.setattr(simplify, "resolve_description", lambda url: "")
    [job] = simplify.fetch({"name": "Simplify"}, ctx)
    assert not readable_description(job.description)
    assert ctx.cache.get("simplify:o2")["tries"] == 2
