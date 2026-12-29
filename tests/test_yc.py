"""YC startups source: which companies are watched, what is kept, and that a 429 stops the requests."""
import html
import json
import time

import pytest

from longspur.sources import yc
from longspur.classify import classify

CO = {"slug": "acme", "name": "Acme", "isHiring": True, "status": "Active", "launched_at": 1,
      "regions": ["United States of America"]}


def row(i, title="Software Engineer", exp="Any (new grads ok)", **kw):
    return {"id": i, "title": title, "url": f"/companies/acme/jobs/{i}", "location": "San Francisco, CA, US",
            "type": "Full-time", "salaryRange": "$120K - $160K", "minExperience": exp,
            "visa": "US citizenship/visa not required", "createdAt": "11 days", **kw}


def page(**props):
    return f'<div id="app" data-page="{html.escape(json.dumps({"props": props}))}"></div>'


class Resp:
    def __init__(self, text="", status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        assert self.status_code < 400


@pytest.fixture
def site(monkeypatch):
    calls, pages = [], {}

    def get(self, url, **kw):
        calls.append(url)
        r = pages.get(url.replace(yc.BASE, ""))
        return r or Resp(page(job={"description": "## Role\nBuild things with our team."}))
    monkeypatch.setattr(yc.requests.Session, "get", get)
    monkeypatch.setattr(yc, "get_json", lambda url: [CO])
    monkeypatch.setattr(yc, "with_own_board", lambda: {"boarded"})
    return calls, pages


CFG = {"name": "YC", "ats": "yc", "gap_seconds": 0}


def test_keeps_new_grad_and_skips_senior_old_and_contract(site, ctx):
    calls, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[
        row(1), row(2, exp="8+ years"), row(3, createdAt="8 months"), row(4, type="Contract"),
        row(5, title="Account Executive"), row(6, location="London, England, GB")]))
    jobs = yc.fetch(CFG, ctx)
    assert [j.native_id for j in jobs] == ["1"]
    v = classify(jobs[0], ctx.gate)
    assert v.keep and v.bucket in ("grad", "masters")
    assert len(calls) == 2                                   # the list + one description, none for dropped roles


def test_reserves_from_cache_until_due(site, ctx):
    calls, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[row(1)]))
    first = yc.fetch(CFG, ctx)
    n = len(calls)
    again = yc.fetch(CFG, ctx)
    assert len(calls) == n and [j.key for j in again] == [j.key for j in first]
    assert again[0].posted_at == first[0].posted_at


def test_429_stops_requests_and_keeps_known_roles(site, ctx):
    calls, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[row(1)]))
    yc.fetch(CFG, ctx)
    ctx.cache.data[yc.STATE]["companies"]["acme"]["at"] = 0
    pages["/companies/acme/jobs"] = Resp(status=429)
    n = len(calls)
    assert len(yc.fetch(CFG, ctx)) == 1 and len(calls) == n + 1


def test_company_that_stops_hiring_drops_out(site, ctx, monkeypatch):
    _, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[row(1)]))
    yc.fetch(CFG, ctx)
    monkeypatch.setattr(yc, "get_json", lambda url: [{**CO, "slug": "other", "isHiring": True, "name": "Other"}])
    pages["/companies/other/jobs"] = Resp(page(jobPostings=[]))
    assert yc.fetch(CFG, ctx) == []


def test_visa_only_role_is_flagged_not_hidden(site, ctx):
    _, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[row(1, visa="US citizen/visa only")]))
    v = classify(yc.fetch(CFG, ctx)[0], ctx.gate)
    assert v.keep and v.auth[0] == "mention"


def test_posted():
    now = time.time()
    assert yc.posted("about 2 months", now) == now - 60 * 86400
    assert yc.posted("", now) is None


def test_company_with_its_own_board_is_left_to_the_sweep(site, ctx, monkeypatch):
    calls, _ = site
    monkeypatch.setattr(yc, "get_json", lambda url: [{**CO, "slug": "boarded"}])
    assert yc.fetch(CFG, ctx) == [] and calls == []


def test_missing_descriptions_are_read_before_company_pages(site, ctx):
    calls, pages = site
    pages["/companies/acme/jobs"] = Resp(page(jobPostings=[row(1)]))
    pages["/companies/acme/jobs/1"] = Resp(status=429)
    assert yc.fetch(CFG, ctx) == []                          # not shown without its description
    del pages["/companies/acme/jobs/1"]
    ctx.cache.data[yc.STATE]["companies"]["acme"]["at"] = 0
    calls.clear()
    assert len(yc.fetch(CFG, ctx)) == 1
    assert calls[0].endswith("/jobs/1")


def test_discovery_tries_every_yc_slug_once_in_four_weeks(monkeypatch):
    from longspur import discover
    rows = [{**CO, "slug": f"c{i}", "id": i} for i in range(8)] + [{**CO, "slug": "x", "id": 9, "isHiring": False}]
    monkeypatch.setattr(discover, "get_text", lambda url, **kw: json.dumps(rows))
    now = time.time()
    weeks = [discover.from_yc(now + w * 7 * 86400) for w in range(4)]
    assert all(len(w) == 4 for w in weeks)                   # 2 names x 2 systems
    assert set().union(*weeks) == {(a, f"c{i}") for a in ("ashby", "greenhouse") for i in range(8)}
    new = [{**CO, "slug": "fresh", "id": 1, "launched_at": now}]
    monkeypatch.setattr(discover, "get_text", lambda url, **kw: json.dumps(new))
    assert all(discover.from_yc(now + w * 7 * 86400) for w in range(4))
