"""🛂 F-1 / OPT screen (longspur/workauth.py): drop roles needing citizenship, a clearance, or no sponsorship;
never drop on EEO boilerplate or a role that says nothing."""
import pytest

from longspur.workauth import block

BLOCKED = [
    "Must be a U.S. citizen.",
    "US Citizenship is required for this position.",
    "THIS POSITION REQUIRES U.S. CITIZENSHIP.",
    "Due to ITAR, applicants must be a U.S. person.",
    "Must be a U.S. Citizen or Permanent Resident.",
    "This position requires an active Secret clearance.",
    "Must be eligible to obtain and maintain a DoD Secret clearance.",
    "Ability to obtain a TS/SCI clearance with a polygraph",
    "CLEARANCE REQUIRED FOR START:\nYes",
    "We are unable to sponsor visas for this role.",
    "Will not sponsor now or in the future.",
    "No visa sponsorship.",
    "Visa sponsorship is not available for this position.",
    "Applicants must be authorized to work in the U.S. without the need for current or future sponsorship.",
    "Sponsorship now or in the future is NOT available for this position",
    "IBM will not be providing visa sponsorship for this position now or in the future.",
    "This position is not eligible for visa sponsorship.",
    "Veeva does not provide sponsorship for employment visa status (e.g., H-1B, OPT, or TN status).",
]
ALLOWED = [
    "",
    "We consider applicants without regard to race, color, citizenship status, national origin.",
    "Ability to obtain a security clearance is a plus.",
    "This role does not require a security clearance.",
    "Minimum Clearance Required to Start: None",
    "CLEARANCE REQUIRED FOR START:\nNo",
    "We sponsor H-1B visas.",
    "Visa sponsorship is available.",
    "We offer visa sponsorship for qualified candidates.",
    "We welcome international students and support OPT and H-1B.",
    "Candidates must be authorized to work in the United States.",
    "U.S. Citizen ONLY requirements (needed for some roles) will be included in the Required Qualifications section.",
    "Must comply with export control laws without sponsorship for an export license.",
]


@pytest.mark.parametrize("text", BLOCKED)
def test_blocked(text):
    assert block("Software Engineer", text), text


@pytest.mark.parametrize("text", ALLOWED)
def test_allowed(text):
    assert block("Software Engineer", text) is None, block("Software Engineer", text)


def test_title_and_simplify_flag():
    assert block("Software Engineer (TS/SCI)", "")
    assert block("Software Engineer", "", "U.S. Citizenship is Required")[0] == "requires US citizenship"
    assert block("Software Engineer", "", "Does Not Offer Sponsorship")[0] == "no visa sponsorship"
    assert block("Software Engineer", "", "Offers Sponsorship") is None


def test_classify_drops_blocked_role(ctx):
    """profile.yaml hides these roles (exclude_restricted: true)."""
    from longspur.classify import classify
    from longspur.models import Job
    job = Job("t", "Co", "Software Engineer", "u", "1", ["San Francisco"], "Must be a U.S. citizen. 0-1 years.",
              via_simplify=True)
    v = classify(job, ctx.gate)
    assert not v.keep and v.reason == "requires US citizenship"


def test_ibm_jobs_judged_one_by_one():
    """No company-wide IBM rule: a role is hidden only when its own full posting says no; an unread one is ❗."""
    from longspur.classify import TitleGate, auth_blocked, classify
    from longspur.main import load_yaml
    from longspur.models import Job
    from longspur.render import render
    from longspur.sources.ibm import UNVERIFIED
    profile = load_yaml("profile.yaml")
    gate = TitleGate(profile)
    gate.add_company_rules(load_yaml("companies.yaml"))
    base = "Entry Level. Build backend services in Python and Java for IBM Cloud customers. " * 5
    j = Job(source="ibm", company="IBM", title="Associate Software Developer 2027", url="u", native_id="1",
            locations=["San Jose, US, United States"], grad_hint=True,
            description=base + "IBM will not be providing visa sponsorship for this position now or in the future.")
    v = classify(j, gate)
    assert not v.keep and v.reason == "no visa sponsorship"
    j.description = base                                        # this posting says nothing: it stays
    v = classify(j, gate)
    assert v.keep and v.auth is None
    j.auth_note = UNVERIFIED                                    # full posting not read yet: ❗
    assert classify(j, gate).auth[:2] == ("mention", "sponsorship not verified")
    assert not auth_blocked({"company": "IBM", "title": "Associate Data Engineer"}, gate)
    assert auth_blocked({"company": "Acme", "title": "SWE", "auth": ["block", "no visa sponsorship", "x"]}, gate)
    assert auth_blocked({"company": "Acme", "title": "SWE", "sponsorship": "U.S. Citizenship is Required"}, gate)
    assert not auth_blocked({"company": "Acme", "title": "SWE", "auth": ["mention", "m", "x"]}, gate)
    rec = {"company": "Acme", "title": "Hidden Role Xyz", "url": "https://x", "locations": ["San Jose, CA"],
           "loc_tier": "bay", "bucket": "grad", "score": 80, "status": "open", "first_seen": 1e10,
           "posted_at": None, "auth": ["block", "no visa sponsorship", "We cannot sponsor."], "warnings": []}
    readme, lists = render({"k": rec}, profile, {"data_changed_at": 1e9, "sources": [], "stats": {}})
    assert "Hidden Role Xyz" not in readme and not any("Hidden Role Xyz" in t for t in lists.values())


def test_ibm_source_reads_each_full_posting(monkeypatch):
    from longspur.sources import firecrawl, ibm

    class Cache(dict):
        def get(self, k): return dict.get(self, k)
        def put(self, k, **v): self[k] = v

    class Ctx:
        stats, market, cache = {}, [], Cache()
        def screen(self, title, locs): return "keep"
    hits = {"hits": {"total": {"value": 2}, "hits": [
        {"_id": "a", "_source": {"title": "Entry Level Software Developer 2027", "url": "https://careers.ibm.com/x?jobId=1",
                                 "description": "teaser", "field_keyword_18": "Entry Level", "field_keyword_19": "San Jose, US"}},
        {"_id": "b", "_source": {"title": "Data Scientist 2027", "url": "https://careers.ibm.com/x?jobId=2",
                                 "description": "teaser", "field_keyword_18": "Entry Level", "field_keyword_19": "Austin, US"}}]}}
    calls = iter([hits, {"hits": {"total": {"value": 2}, "hits": []}}])
    monkeypatch.setattr(ibm, "post_json", lambda *a, **k: next(calls))
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test")
    pages = {"https://careers.ibm.com/x?jobId=1": {"markdown": "Full posting. " * 60 + "We will not sponsor visas.",
                                                    "metadata": {"url": "https://careers.ibm.com/x?jobId=1"}},
             "https://careers.ibm.com/x?jobId=2": {"markdown": "", "metadata": {"url": "https://careers.ibm.com/en_US/closedjob"}}}
    monkeypatch.setattr(firecrawl, "_scrape", lambda url, formats: pages[url])
    jobs = ibm.fetch({"name": "IBM", "ats": "ibm"}, Ctx())
    assert "will not sponsor" in jobs[0].description and not jobs[0].auth_note
    assert jobs[1].description.endswith("teaser") and jobs[1].auth_note == ibm.UNVERIFIED
    assert Ctx.cache.get("ibm:detail:1")["d"].startswith("Full posting")
    assert Ctx.stats["IBM"]["detail_read"] == 1 and Ctx.stats["IBM"]["detail_unread"] == 1


# 🛑 / ❗ marking (exclude_restricted: false): keep the role, show why
from longspur.workauth import screen  # noqa: E402


@pytest.mark.parametrize("text,level", [
    ("IBM will not be providing visa sponsorship for this position now or in the future.", "block"),
    ("Must be a U.S. citizen.", "block"),
    ("Sponsorship may be considered for exceptional candidates.", "mention"),
    ("This role is subject to ITAR export control regulations.", "mention"),
    ("Candidates must be authorized to work in the United States.", None),
    ("This position is generally not eligible for new visa sponsorship.", "block"),
    ("If you prefer that your profile not be used in this process, you can opt out at any time.", None),
    ("This position is eligible for company sponsored benefits, including medical and 401(k).", None),
    ("• Company sponsored Life and AD&D coverage", None),
    ("- Visa sponsorships", None),
    ("This position may require access to information protected under U.S. export control laws.", "mention"),
    ("We sponsor H-1B visas.", None),
    ("We consider applicants without regard to citizenship status.", None),
])
def test_screen_levels(text, level):
    got = screen("Software Engineer", text)
    assert (got[0] if got else None) == level


def test_company_policy_marks_teaser_feeds():
    assert screen("Associate Data Engineer 2027", "A short teaser.", company_policy="none")[0] == "block"


def test_classify_keeps_and_marks_when_not_excluding():
    from longspur.classify import TitleGate, classify
    from longspur.main import load_yaml
    from longspur.models import Job
    profile = load_yaml("profile.yaml")
    profile["work_authorization"] = {"exclude_restricted": False}
    gate = TitleGate(profile)
    gate.add_company_rules([{"name": "IBM", "sponsorship": "none"}])
    desc = "New grad software engineer role building Python services. " * 6
    j = Job(source="x", company="Acme", title="Software Engineer, New Grad", url="u", native_id="1",
            locations=["San Jose, CA"], description=desc + " We are unable to sponsor visas for this role.")
    v = classify(j, gate)
    assert v.keep and v.auth[0] == "block" and "sponsor" in v.auth[2]
    j.description, j.company = desc, "IBM"
    assert classify(j, gate).auth[0] == "block"
    j.company = "Acme"
    assert classify(j, gate).auth is None
    profile["work_authorization"] = {"exclude_restricted": True}
    j.description += " No visa sponsorship."
    assert not classify(j, TitleGate(profile)).keep


def test_ibm_us_wide_entry_level_roles_are_read_too(monkeypatch):
    """A 🗽 role outside the home locations (screen says 'market') can still reach the README, so it is read too."""
    from longspur.sources import firecrawl, ibm

    class Cache(dict):
        def get(self, k): return dict.get(self, k)
        def put(self, k, **v): self[k] = v

    class Ctx:
        stats, market, cache = {}, [], Cache()
        def screen(self, title, locs): return "market"
    hits = {"hits": {"total": {"value": 1}, "hits": [{"_id": "a", "_source": {
        "title": "AI Security Researcher", "url": "https://careers.ibm.com/x?jobId=9", "description": "teaser",
        "field_keyword_18": "Entry Level", "field_keyword_19": "Yorktown Heights, US"}}]}}
    calls = iter([hits, {"hits": {"total": {"value": 1}, "hits": []}}])
    monkeypatch.setattr(ibm, "post_json", lambda *a, **k: next(calls))
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test")
    monkeypatch.setattr(firecrawl, "_scrape", lambda url, formats: {
        "markdown": "Research role. " * 60 + "IBM will not be providing visa sponsorship for this position now or in the future.",
        "metadata": {"url": url}})
    ibm.fetch({"name": "IBM", "ats": "ibm"}, Ctx())
    assert "visa sponsorship" in Ctx.market[0].description and not Ctx.market[0].auth_note
