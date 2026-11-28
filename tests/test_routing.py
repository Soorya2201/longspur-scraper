"""Every crawler routes the same way, checked offline with fake responses:
  CA / TX / remote-US  -> returned (shown in the README)
  elsewhere in the US  -> ctx.market (main.py keeps it when the posted pay reaches $100k, or FAANG+)
  outside the US, senior, intern, off-target -> dropped
"""
import json

from conftest import fixture
from longspur.sources import icims, oracle, simplify, smartrecruiters, successfactors, taleo, workday

DESC = "Entry-level role for new grads. 0-1 years of experience. Pay range $130,000 - $170,000."


def titles(jobs):
    return sorted(j.title for j in jobs)


# ---------- Workday ----------
def fake_workday(postings, facets):
    by_path = {p["externalPath"]: p for p in postings}

    def post_json(url, payload, **kw):
        return {"facets": facets, "total": len(postings),
                "jobPostings": postings if payload.get("offset", 0) == 0 else []}

    def get_json(url, **kw):
        p = by_path[url.split("/wday/cxs/t/site")[-1]]
        return {"jobPostingInfo": {"jobDescription": DESC, "location": p["locationsText"], "externalUrl": "u" + p["externalPath"]}}
    return post_json, get_json


POSTINGS = [
    {"title": "Software Engineer", "locationsText": "San Jose, California", "externalPath": "/job/1"},
    {"title": "Machine Learning Engineer", "locationsText": "Seattle, Washington, United States of America", "externalPath": "/job/2"},
    {"title": "Software Engineer", "locationsText": "London, United Kingdom", "externalPath": "/job/3"},
    {"title": "Senior Staff Software Engineer", "locationsText": "San Jose, California", "externalPath": "/job/4"},
]
COUNTRY = [{"facetParameter": "locationCountry", "values": [{"descriptor": "United States of America", "id": "us1"},
                                                            {"descriptor": "India", "id": "in1"}]}]


def test_workday_scope_us_routes_us_roles(ctx, monkeypatch):
    pj, gj = fake_workday(POSTINGS, COUNTRY)
    monkeypatch.setattr(workday, "post_json", pj)
    monkeypatch.setattr(workday, "get_json", gj)
    jobs = workday.fetch({"name": "Acme", "host": "h", "tenant": "t", "site": "site", "scope": "us"}, ctx)
    assert titles(jobs) == ["Software Engineer"] and jobs[0].locations == ["San Jose, California"]
    assert titles(ctx.market) == ["Machine Learning Engineer"]            # Seattle -> the 💵 pool


def test_workday_country_facet():
    out = {}
    workday._find_country_facet(COUNTRY, out)
    assert out == {"locationCountry": ["us1"]}


def test_workday_faang_keeps_us_roles(ctx, monkeypatch):
    """Regression: NVIDIA's roles outside CA/TX used to be dropped after the detail call."""
    pj, gj = fake_workday(POSTINGS, COUNTRY)
    monkeypatch.setattr(workday, "post_json", pj)
    monkeypatch.setattr(workday, "get_json", gj)
    jobs = workday.fetch({"name": "NVIDIA", "host": "h", "tenant": "t", "site": "site"}, ctx)
    kept = titles(jobs + ctx.market)
    assert "Machine Learning Engineer" in kept and "Software Engineer" in kept
    assert all("London" not in j.locations[0] for j in jobs + ctx.market)


def test_workday_default_scope_is_california_only(ctx, monkeypatch):
    facets = [{"facetParameter": "locations", "values": [{"descriptor": "San Jose, CA", "id": "sj"},
                                                        {"descriptor": "Seattle, WA", "id": "sea"}]}]
    pj, gj = fake_workday(POSTINGS[:1], facets)
    monkeypatch.setattr(workday, "post_json", pj)
    monkeypatch.setattr(workday, "get_json", gj)
    jobs = workday.fetch({"name": "Acme", "host": "h", "tenant": "t", "site": "site"}, ctx)
    assert titles(jobs) == ["Software Engineer"] and ctx.market == []


# ---------- Oracle ----------
REQS = [{"Id": "1", "Title": "Software Engineer", "PrimaryLocation": "Sunnyvale, CA, United States", "PostedDate": "2026-10-01"},
        {"Id": "2", "Title": "Data Scientist", "PrimaryLocation": "Austin, TX, United States", "PostedDate": "2026-10-01"},
        {"Id": "3", "Title": "Software Engineer", "PrimaryLocation": "Boston, MA, United States", "PostedDate": "2026-10-01"},
        {"Id": "4", "Title": "Software Engineer", "PrimaryLocation": "Bengaluru, Karnataka, India", "PostedDate": "2026-10-01"}]


def test_oracle_scope_us(ctx, monkeypatch):
    def get_json(url, params=None, **kw):
        if "Details" in url:
            return {"items": [{"ExternalDescriptionStr": DESC}]}
        if "facetsList" in params["finder"]:
            return {"items": [{"locationsFacet": [{"Id": "ca", "Name": "CA, United States"}]}]}
        return {"items": [{"requisitionList": REQS, "TotalJobsCount": len(REQS)}]}
    monkeypatch.setattr(oracle, "get_json", get_json)
    jobs = oracle.fetch({"name": "Acme", "host": "h", "site": "CX_1", "scope": "us", "keywords": ["software"]}, ctx)
    assert sorted(j.locations[0] for j in jobs) == ["Austin, TX, United States", "Sunnyvale, CA, United States"]
    assert [j.locations[0] for j in ctx.market] == ["Boston, MA, United States"]


# ---------- SmartRecruiters ----------
def test_smartrecruiters_routes(ctx, monkeypatch):
    posts = [{"id": "1", "name": "Software Engineer", "location": {"city": "San Diego", "region": "CA", "country": "us"}},
             {"id": "2", "name": "Software Engineer", "location": {"city": "Chicago", "region": "IL", "country": "us"}},
             {"id": "3", "name": "Principal Engineer", "location": {"city": "San Diego", "region": "CA", "country": "us"}}]

    def get_json(url, params=None, **kw):
        if url.endswith("/postings"):
            return {"content": posts if params["offset"] == 0 else [], "totalFound": len(posts)}
        return {"jobAd": {"sections": {"jobDescription": {"text": DESC}}}, "postingUrl": "u"}
    monkeypatch.setattr(smartrecruiters, "get_json", get_json)
    jobs = smartrecruiters.fetch({"name": "Acme", "id": "acme"}, ctx)
    assert [j.locations[0] for j in jobs] == ["San Diego, CA, US"]
    assert [j.locations[0] for j in ctx.market] == ["Chicago, IL, US"]


# ---------- iCIMS ----------
def icims_job(title, city, region):
    ld = {"@type": "JobPosting", "title": title, "description": DESC, "datePosted": "2026-10-01T00:00:00Z",
          "jobLocation": [{"address": {"addressLocality": city, "addressRegion": region, "addressCountry": "US"}}]}
    return f'<script type="application/ld+json">{json.dumps(ld)}</script>'


def test_icims_routes(ctx, monkeypatch):
    host = "careers-acme.icims.com"
    listing = "".join(f'<a href="https://{host}/jobs/{i}/{slug}/job?in_iframe=1">x</a>' for i, slug in
                      [(1, "software-engineer"), (2, "data-scientist"), (3, "senior-manager%2c-sales"), (4, "ml-engineer")])
    pages = {"1": icims_job("Software Engineer", "Menlo Park", "CA"), "2": icims_job("Data Scientist", "Ann Arbor", "MI"),
             "4": icims_job("ML Engineer", "Toronto", "ON").replace('"US"', '"CA-ON"').replace("Toronto", "Toronto, Canada")}

    def get_text(url, params=None, **kw):
        if url.endswith("/jobs/search"):
            return listing if params["pr"] == 0 else ""
        return pages[url.split("/jobs/")[1].split("/")[0]]
    monkeypatch.setattr(icims, "get_text", get_text)
    jobs = icims.fetch({"name": "Acme", "host": host}, ctx)
    assert titles(jobs) == ["Software Engineer"]
    assert titles(ctx.market) == ["Data Scientist"]           # senior manager screened out by the slug, Toronto dropped


# ---------- SuccessFactors ----------
def sf_row(jid, title, where):
    return (f'<tr class="data-row"><td><span class="jobTitle"><a href="/job/x-{jid}/{jid}/" class="jobTitle-link">'
            f'{title}</a></span><span class="jobLocation"> {where} </span></td></tr>')


def test_successfactors_routes(ctx, monkeypatch):
    page = ('<span class="paginationLabel">Results <b>1 – 3</b> of <b>3</b></span>' +
            sf_row(11, "Software Engineer", "San Jose, CA, US") + sf_row(12, "Software Engineer", "Durham, NC, US") +
            sf_row(13, "Software Engineer", "Chungho, Taiwan, TW"))
    monkeypatch.setattr(successfactors, "get_text",
                        lambda url, params=None, **kw: page if url.endswith("/search/") else fixture("sf_job.html"))
    jobs = successfactors.fetch({"name": "Acme", "base": "https://jobs.acme.com"}, ctx)
    assert [j.locations[0] for j in jobs] == ["San Jose, CA, US"] and len(jobs[0].description) > 300
    assert [j.locations[0] for j in ctx.market] == ["Durham, NC, US"]
    assert jobs[0].url == "https://jobs.acme.com/job/x-11/11/"


# ---------- Taleo ----------
def test_taleo_routes(ctx, monkeypatch):
    data = json.loads(fixture("taleo_search.json"))
    data["requisitionList"][0]["column"][1] = "Software Engineer"
    data["requisitionList"][1]["column"][1] = "Senior Staff Scientist"
    data["pagingData"]["totalCount"] = 3
    monkeypatch.setattr(taleo, "post_json", lambda url, payload, **kw: data)
    monkeypatch.setattr(taleo, "get_text", lambda url, params=None, **kw:
                        fixture("taleo_jobsearch.html") if "jobsearch" in url else fixture("taleo_job.html"))
    jobs = taleo.fetch({"name": "LBNL", "host": "lbl.taleo.net", "section": "5", "location": "Berkeley, CA"}, ctx)
    assert "Software Engineer" in titles(jobs) and "Senior Staff Scientist" not in titles(jobs)
    assert all(j.locations == ["Berkeley, CA"] and j.description for j in jobs)


# ---------- Simplify feed ----------
def test_simplify_reads_us_roles_for_the_pay_check(ctx, monkeypatch):
    import time
    now = time.time()
    listings = [{"id": "a", "company_name": "A", "title": "Software Engineer", "url": "u1", "locations": ["San Francisco, CA"],
                 "active": True, "date_posted": now - 3600},
                {"id": "b", "company_name": "B", "title": "Software Engineer", "url": "u2", "locations": ["Seattle, WA"],
                 "active": True, "date_posted": now - 60},
                {"id": "c", "company_name": "C", "title": "Software Engineer", "url": "u3", "locations": ["London, UK"],
                 "active": True, "date_posted": now - 60}]
    asked = []
    monkeypatch.setattr(simplify, "get_json", lambda url, **kw: listings)
    monkeypatch.setattr(simplify, "resolve_description", lambda url: asked.append(url) or DESC)
    jobs = simplify.fetch({"name": "Simplify"}, ctx)
    assert sorted(j.company for j in jobs) == ["A", "B"]          # Seattle read (pay check), London never
    assert asked == ["u1", "u2"]                                  # CA first, then newest
