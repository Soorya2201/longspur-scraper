"""Page parsers, checked against real (trimmed) responses saved in tests/fixtures/."""
import json

from conftest import fixture
from longspur.sources import icims, phenom, successfactors, taleo
from longspur.sources.firecrawl import _slug_title, _title


def test_icims_listing_and_job():
    links = icims.listing_links(fixture("icims_list.html"), "careers-sri.icims.com")
    assert len(links) >= 3 and all(k.isdigit() for k in links)
    assert all(t and "%" not in t and "-" not in t for t in links.values())      # slug -> readable title
    job = icims.parse_job(fixture("icims_job.html"))
    assert job["t"] == "Test Engineers I"
    assert any("NJ" in l or "Princeton" in l or "US" in l for l in job["locs"])
    assert len(job["d"]) > 300 and job["posted"]


def test_successfactors_rows_total_description():
    html = fixture("sf_list.html")
    rows = successfactors.parse_rows(html)
    assert rows and all(h.startswith("/job/") and h.rstrip("/").split("/")[-1].isdigit() for h, _, _ in rows)
    assert any("San Jose" in where for _, _, where in rows)
    assert all(title and "<" not in title for _, title, _ in rows)
    assert successfactors.total_results(html) > 100
    d = successfactors.description(fixture("sf_job.html"))
    assert len(d) > 300 and "<" not in d


def test_taleo_search_detail_portal():
    data = json.loads(fixture("taleo_search.json"))
    rows = taleo.parse_search(data, "Berkeley, CA")
    assert len(rows) == 3 and rows[0][0].isdigit() and rows[0][1] and rows[0][3] == ["Berkeley, CA"]
    assert taleo.portal_id(fixture("taleo_jobsearch.html")) == "24160117539"
    d = taleo.description(fixture("taleo_job.html"))
    assert len(d) > 300 and "!|!" not in d


def test_phenom_embedded_results():
    res = phenom._embedded(fixture("phenom_search.html"), "eagerLoadRefineSearch")
    jobs = res["data"]["jobs"]
    assert jobs[0]["title"].startswith("Forward Deployed AI Engineer") and jobs[0]["multi_location"]
    assert phenom._embedded("<html>nothing</html>", "eagerLoadRefineSearch") == {}


def test_firecrawl_title_skips_site_banner():
    md = ("# Build your Career at Tesla\n\n[Go to search](x)\n\n# Software Engineer, Inference Infrastructure\n\n"
          "| Location | Palo Alto, California |\n")
    slug = _slug_title("https://www.tesla.com/careers/search/job/software-engineer-inference-infrastructure-222387")
    assert _title(md, slug) == "Software Engineer, Inference Infrastructure"
    assert _title("# Software Engineer, University Grad\n", "") == "Software Engineer, University Grad"
    assert _title("# Careers\n\n## Join us", "ml engineer") == "Ml Engineer"       # only banners: use the slug
