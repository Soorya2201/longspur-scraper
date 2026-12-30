"""Postings a new Master's graduate can apply to, although a number of years appears in them."""
import pytest

from longspur.classify import extract_yoe


@pytest.mark.parametrize("line,required", [
    ("Bachelor's degree with 2+ years of experience, or a Master's degree", None),
    ("BS in Computer Science and 3 years of experience or MS", None),
    ("PhD in ML or a related field (new graduates welcome), or 2+ years of applied research experience.", None),
    # still a requirement
    ("Bachelor's degree with 5+ years of experience, or a Master's degree with 3+ years of experience", 3),
    ("3+ years of experience and a Bachelor's or Master's degree in Computer Science", 3),
    ("BS or MS degree with 4+ years of experience", 4),
    ("Bachelor's degree and 5+ years of experience; Bachelor's or Master's degree required", 5),
    ("5+ years of RTL design experience (10+ preferred)", 5),
    ("2+ years of software engineering experience", 2),
])
def test_required_years(line, required):
    assert extract_yoe(line)[0] == required


def test_another_line_still_counts():
    assert extract_yoe("BS and 2+ years of experience, or a Master's degree\n5+ years of experience with C++")[0] == 5


def test_preferred_years_stay_a_preference():
    assert extract_yoe("3+ years of experience preferred")[:2] == (None, 3)
