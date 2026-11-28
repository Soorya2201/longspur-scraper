"""🎓 USC coverage: per-company title rules (companies.yaml) and the CS@USC newsletter / ISI student-board source."""
import pytest

from longspur.classify import TitleGate, classify
from longspur.main import load_yaml
from longspur.models import Job
from longspur.sources import usc


@pytest.fixture(scope="module")
def gate():
    g = TitleGate(load_yaml("profile.yaml"))
    g.add_company_rules(load_yaml("companies.yaml"))
    return g


USC = "University of Southern California"


@pytest.mark.parametrize("title,ok", [
    ("Research Programmer II", True),                 # the global filter drops "II" and doesn't know "programmer"
    ("Research Programmer I (1 YR- Fixed Term)", True),
    ("Research Engineer", True),
    ("EDA Infrastructure Engineer", True),
    ("Biostatistician I", True),
    ("Data Scientist (ITS)", True),
    ("Postdoctoral Scholar - Research Associate", False),
    ("Senior Research Engineer", False),
    ("RN Clinical - 4 Fl ICU", False),
    ("Speech Pathologist", False),
])
def test_usc_title_rule(gate, title, ok):
    assert gate.check(title, USC)[0] is ok


def test_rules_stay_per_company(gate):
    assert gate.check("Research Programmer II")[0] is False        # not USC: global rules
    assert gate.check("Speech Therapist - Speech Therapy Unit")[0] is False


def test_usc_accepts_up_to_three_years(gate):
    desc = "Minimum qualifications: Bachelor's degree in computer science and 2 years of programming experience. " * 4
    j = Job(source="workday", company=USC, title="Research Programmer II", url="u", native_id="1",
            locations=["Los Angeles, CA"], description=desc)
    v = classify(j, gate)
    assert v.keep and "asks 2+ yrs" in v.warnings
    j.company = "Acme"
    assert not classify(j, gate).keep


RSS = """<?xml version="1.0"?><rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/"><channel>
<item><title>[MS] Paid Research Position within the AI-Reinforce MedTech Program</title>
<link>https://www.cs.usc.edu/newsletter/ms-paid-research/</link><pubDate>Wed, 04 Nov 2026 10:00:00 +0000</pubDate>
<content:encoded><![CDATA[<p>Paid research assistant, Python and PyTorch.</p>]]></content:encoded></item>
<item><title>[UG]Part-Time Web Developer Position</title><link>https://x/ug</link>
<pubDate>Tue, 10 Nov 2026 10:00:00 +0000</pubDate></item>
<item><title>[UG] UC Berkeley Master of Analytics</title><link>https://x/ad</link>
<pubDate>Wed, 21 Oct 2026 10:00:00 +0000</pubDate></item>
<item><title>[UG/MS/PhD]Free 10-Day Technology Training Programs</title><link>https://x/t</link>
<pubDate>Tue, 13 Oct 2026 10:00:00 +0000</pubDate></item>
</channel></rss>"""


class Resp:
    def __init__(self, body):
        self.content, self.text = body.encode(), body

    def raise_for_status(self):
        pass


def test_newsletter_keeps_ms_positions_only(monkeypatch, gate):
    monkeypatch.setattr(usc.requests, "get", lambda *a, **k: Resp(RSS))
    jobs = usc.fetch({"name": "USC CS newsletter", "ats": "usc", "feed": "newsletter"}, None)
    assert [j.title for j in jobs] == ["Paid Research Position within the AI-Reinforce MedTech Program [MS]"]
    assert jobs[0].grad_hint and jobs[0].posted_at and classify(jobs[0], gate).keep


def test_isi_board_reads_the_position_dropdown(monkeypatch):
    page = ('<select><option value="">Select a postion</option><option value="1085">1085 - Student Developer Intern '
            '(Unpaid)</option></select><select><option>Fall</option><option>2027</option></select>')
    monkeypatch.setattr(usc.requests, "get", lambda *a, **k: Resp(page))
    jobs = usc.fetch({"name": "USC ISI student positions", "ats": "usc", "feed": "isi"}, None)
    assert [(j.native_id, j.title) for j in jobs] == [("1085", "Student Developer Intern (Unpaid)")]
