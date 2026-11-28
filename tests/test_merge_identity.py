"""Two different postings must never merge just because their titles normalise alike (Amazon / Apple links
carry no ATS id), and the feed's copy of a role we crawled ourselves must merge into ours."""
from longspur import main as M
from longspur.models import Job


def _job(src, url, title, nid, **kw):
    return Job(source=src, company="Amazon", title=title, url=url, native_id=nid, locations=[], **kw)


def test_same_title_different_amazon_ids_stay_separate_and_simplify_merges_into_ours():
    a1 = _job("amazon", "https://www.amazon.jobs/en/jobs/10583340/a", "Software Development Engineer, Early Career - 2027 (US)", "10583340")
    a2 = _job("amazon", "https://www.amazon.jobs/en/jobs/10593902/b", "Software Development Engineer (Database) Early Career 2027", "10593902")
    feed = _job("simplify", "https://amazon.jobs/en/jobs/10593902/c", "Software Development Engineer - Database", "x",
                via_simplify=True)
    merged = M.merge([({"name": "Amazon", "ats": "amazon"}, [a1, a2]),
                      ({"name": "Simplify New-Grad feed", "ats": "simplify"}, [feed])])
    assert set(merged) == {"amazon:10583340", "amazon:10593902"}
    assert merged["amazon:10593902"][0].via_simplify and merged["amazon:10593902"][1] == "Amazon"


def test_apple_generic_titles_stay_separate():
    mk = lambda n: Job(source="apple", company="Apple", title="Software Engineer", native_id=n, locations=[],
                       url=f"https://jobs.apple.com/en-us/details/{n}/software-engineer")
    merged = M.merge([({"name": "Apple", "ats": "apple"}, [mk("200689349"), mk("200687375")])])
    assert len(merged) == 2


def test_fuzzy_title_match_still_merges_when_one_side_has_no_identity():
    a = _job("amazon", "https://www.amazon.jobs/en/jobs/1/a", "Data Engineer I", "1")
    b = _job("otherfeed", "https://example.com/careers/data-engineer", "Data Engineer I", "zz")
    assert len(M.merge([({"name": "Amazon", "ats": "amazon"}, [a]), ({"name": "f", "ats": "simplify"}, [b])])) == 1


def test_oracle_careers_and_cloud_links_are_one_role():
    from longspur.models import alias_key
    a = alias_key("https://careers.oracle.com/en/sites/jobsearch/job/346357")
    b = alias_key("https://eeho.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_45001/job/346357")
    c = alias_key("https://edel.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_2001/job/346357")
    assert a == b == "oraclecx:eeho:346357" and c != a


def test_apple_bare_us_city_passes_us_check():
    from longspur import locations as loc
    assert loc.is_us(["Orlando, United States"]) and loc.classify(["Cupertino, United States"]) == "bay"
