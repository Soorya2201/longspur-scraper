"""The board sweep's extra gate: California roles are never lost for lack of an entry-level word."""
from longspur.classify import Verdict, sweep_gate


def test_california_sweep_roles_need_only_an_engineering_title():
    v = Verdict(keep=True, bucket="no_yoe")                     # no years stated, no "new grad" in the title
    title = "Software Engineer – Frontend / Backend / Fullstack"
    assert sweep_gate(title, v, "bay") == (True, "")           # Padlet, San Francisco
    assert sweep_gate(title, v, "ca") == (True, "")            # Los Angeles, San Diego, ...
    assert sweep_gate(title, v, "tx") == (False, "sweep: no entry-level signal")
    assert sweep_gate(title, v, "remote_us") == (False, "sweep: no entry-level signal")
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
