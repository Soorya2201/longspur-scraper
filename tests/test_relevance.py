"""Jobs outside the field: dropped when clearly not tech, score-capped otherwise; real roles untouched."""
from pathlib import Path

import pytest
import yaml

from longspur.classify import TitleGate
from longspur.score import Scorer, TitleCaps

PROFILE = yaml.safe_load((Path(__file__).parent.parent / "config" / "profile.yaml").read_text())
GATE, CAPS = TitleGate(PROFILE), TitleCaps(PROFILE)


@pytest.mark.parametrize("title", [
    "Front End Entry Level", "Mobile Associate, Store-in-Store", "Board Certified Behavior Analyst (BCBA)",
    "Devops/ Java/OBIEE/Salesforce  training and placement", "ETL Informatica/ Networking/ Salesforce/Devops training and placemt",
    "SVP, COO - Cloud Success", "Software Engineering SMTS / LMTS - AI Core (REMOTE)", "Mgr, Algorithm Developer Member of Technical Staff",
])
def test_dropped(title):
    assert not GATE.check(title)[0]


@pytest.mark.parametrize("title", [
    "Front End Engineer, New Grad", "Front-End Developer - Entry Level", "Entry Level Front End Software Engineer",
    "Software Engineering AMTS (College Grad)", "Member of Technical Staff", "MTS/SMTS Software Engineer",
    "2027 Internship Behavior ML Engineer, Learned Manipulation Policies", "Mobile Product Engineer, Android",
    "Financial Analyst New Grad", "Data Analyst New Grad", "Software Engineer Asc - Early Career",
])
def test_kept(title):
    assert GATE.check(title)[0]


@pytest.mark.parametrize("title,cap", [
    ("Forward Deployed Strategist", 35), ("Diesel and Jet Fuel Trading Analyst", 35), ("Strategic Finance Analyst", 35),
    ("Research Scientist, Organic Chemistry", 45), ("Electrical Test Engineer, AI Satellites (Starmind)", 45),
    ("Forward Deployed Engineer", 99), ("Data Analyst, Associate - Private Equity Technology", 99),
    ("Product Security Analyst, Trust & Compliance", 99), ("Trading Systems Analyst", 99), ("Quantitative Financial Analyst 1", 99), ("Software Engineer, Tax Platform", 99),
    ("Analyst 2 - Credit Risk", 99), ("Business Analyst", 99), ("Electrical Design Engineer (FPGA Firmware)", 99),
    ("Applied Scientist, Life Sciences - Computational Chemistry", 99),
])
def test_caps(title, cap):
    assert CAPS.limit(title) == cap


def test_skills_cannot_lift_a_capped_title():
    desc = "Python, SQL, statistics, machine learning, AWS and data pipelines."
    sc = Scorer(desc, [], PROFILE, corpus=[desc])
    assert sc.score("Strategic Finance Analyst", desc, "grad", "bay", 0)["score"] <= 35
    assert sc.score("Data Engineer", desc, "grad", "bay", 0)["score"] > 70
