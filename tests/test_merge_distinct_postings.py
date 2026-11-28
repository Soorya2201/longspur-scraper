"""Regression tests (2026-11-24): the merge must not collapse different postings that share a title, and a
graduation window in a title is not an internship season."""
import yaml

from longspur.classify import TitleGate
from longspur.main import merge
from longspur.models import Job


def gh(i, title, company="SpaceX"):
    return Job(source="greenhouse", company=company, title=title, url=f"https://boards.greenhouse.io/spacex/jobs/{i}",
               native_id=str(i), locations=["Hawthorne, CA"])


def test_same_title_different_ids_are_kept_apart_and_credited_to_the_crawler():
    direct = [gh(1, "New Graduate Engineer, Software (Starfall)"), gh(2, "New Graduate Engineer, Software (Starship)"),
              gh(3, "New Graduate Engineer, Software (Starlink)")]
    feed = [gh(2, "Software Engineer New Grad - Software - Starship")]
    m = merge([({"name": "SpaceX", "ats": "greenhouse"}, direct),
               ({"name": "Simplify New-Grad feed", "ats": "simplify"}, feed)])
    assert sorted(m) == ["greenhouse:1", "greenhouse:2", "greenhouse:3"]
    assert all(origin == "SpaceX" for _job, origin in m.values())


def test_feed_copy_without_an_ats_id_still_merges_by_title():
    direct = [gh(7, "Software Engineer, New Grad")]
    feed = [Job(source="simplify", company="SpaceX", title="Software Engineer - New Grad",
                url="https://simplify.jobs/p/abc", native_id="abc", locations=["Hawthorne, CA"])]
    m = merge([({"name": "SpaceX", "ats": "greenhouse"}, direct),
               ({"name": "Simplify New-Grad feed", "ats": "simplify"}, feed)])
    assert list(m) == ["greenhouse:7"]


def test_graduation_window_is_not_an_internship():
    g = TitleGate(yaml.safe_load(open("config/profile.yaml")))
    ok, _r, fams = g.check("Software Engineer I, Entry-Level (Graduation Date: Fall 2026-Summer 2027) - US")
    assert ok and "internship" not in fams                       # a full-time role, not an internship
    ok, _r, fams = g.check("Software Engineer Intern (Summer 2027)")
    assert ok and "internship" in fams                           # 💼 kept, in the Internships section


def _intern(title, extra=""):
    from longspur.classify import classify
    g = TitleGate(yaml.safe_load(open("config/profile.yaml")))
    d = "Join us as a software engineering intern for summer 2027 building services in Python. " * 4 + extra
    return classify(Job(source="x", company="Acme", title=title, url="u", native_id=title,
                        locations=["San Jose, CA"], description=d), g)


def test_internships_are_kept_unless_they_require_going_back_to_school():
    v = _intern("Software Engineering Intern (Summer 2027)")
    assert v.keep and v.bucket == "intern"
    assert not _intern("ML Intern", "Candidates must be returning to school after the internship.").keep
    assert not _intern("Data Science Intern", "Expected graduation date of December 2028.").keep
    assert _intern("AI Research Intern", "Open to students graduating in May 2027.").keep
    assert not _intern("Software Engineer Intern - Part-Time").keep
    assert not _intern("Marketing Intern").keep
