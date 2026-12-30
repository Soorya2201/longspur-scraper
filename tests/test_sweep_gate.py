"""The board sweep's extra gate: California roles are never lost for lack of an entry-level word."""
from longspur.classify import Verdict, sweep_gate


def test_california_sweep_roles_need_only_an_engineering_title():
    v = Verdict(keep=True, bucket="no_yoe")                     # no years stated, no "new grad" in the title
    title = "Software Engineer – Frontend / Backend / Fullstack"
    assert sweep_gate(title, v, "bay") == (True, "")           # Padlet, San Francisco
    assert sweep_gate(title, v, "ca") == (True, "")            # Los Angeles, San Diego, ...
    assert sweep_gate(title, v, "tx") == (True, "")            # no years asked: kept in Texas / US-remote too (2026-12-30)
    assert sweep_gate(title, v, "remote_us") == (True, "")
    assert sweep_gate("Data Analyst", v, "tx") == (False, "sweep: no entry-level signal")
    assert sweep_gate(title, v) == (False, "sweep: no entry-level signal")


def test_non_engineering_titles_still_dropped_in_california():
    v = Verdict(keep=True, bucket="no_yoe")
    assert sweep_gate("Customer Support Associate", v, "bay")[0] is False


def test_software_development_and_ml_titles_count_as_engineering():
    v = Verdict(keep=True, bucket="intern")
    for title in ("Software Development Intern (Reporting and Visualization), Summer 2027",
                  "Machine Learning Intern", "AI Intern, Summer 2027", "Data Science Intern"):
        assert sweep_gate(title, v, "bay") == (True, ""), title
    assert sweep_gate("Marketing Associate Contractor", v, "bay")[0] is False


def test_ai_gig_and_non_engineering_ai_titles_dropped():
    v = Verdict(keep=True, bucket="no_yoe")
    for title in ("Computer Sciences - Graduates - AI Training - Fresno, US",      # Prolific
                  "AI Training Contributor - Spanish (US) - Remote",               # LILT
                  "Generative AI Associate - Flexible Hours",                      # Innodata
                  "AI Strategist", "AI Operations Specialist", "AI Product Management Intern",
                  "Data Privacy and AI Associate", "Break Into AI Careers Coach", "AI Biologist - Microscopy",
                  "Program Officer, AI Resources", "SG&A AI Implementation Intern",
                  "Junior Doctor - AI Research Participants - United States (Remote)"):
        assert sweep_gate(title, v, "bay") == (False, "sweep: not an engineering title"), title
    for title in ("AI Resident", "Founding AI/ML Engineer", "AI Research Intern (PhD)", "ML Research Intern",
                  "Research Engineer, AI Evals", "Machine Learning Engineer L3", "AI/ML Intern Summer 2027",
                  "Spring '27 Intern - ML / Perception / Robotics", "Software Engineer, Operations Platform"):
        assert sweep_gate(title, v, "bay") == (True, ""), title
