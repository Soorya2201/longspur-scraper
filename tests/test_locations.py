"""Location tiers (longspur/locations.py): California / Texas / remote-US are kept, the rest of the US only for
the 💵 $100k rule, and nothing outside the US."""
import pytest

from longspur import locations as L

CASES = [  # (locations, tier, is_us)
    (["San Francisco, CA"], "bay", True),
    (["Dublin, CA"], "bay", True),
    (["Los Angeles, CA"], "ca", True),
    (["Austin, TX"], "tx", True),
    (["Remote"], "remote_us", True),
    (["Remote - United States"], "remote_us", True),
    (["United States", "Remote"], "remote_us", True),
    (["New York, NY", "Remote"], "remote_us", True),
    (["Washington D.C.", "Remote"], "remote_us", True),
    (["San Francisco", "Remote"], "bay", True),
    (["Pittsburgh, San Mateo, Bengaluru"], "bay", True),
    (["Seattle, WA"], None, True),
    (["Vancouver", "New York City"], None, True),
    (["London", "Remote"], None, False),
    (["Toronto", "Remote"], None, False),
    (["Remote", "Ireland"], None, False),
    (["Canada", "Remote"], None, False),
    (["South America", "Remote"], None, False),
    (["Cambridge, UK", "Amsterdam, NL"], None, False),
    (["United Kingdom / Europe", "Ireland "], None, False),
    (["Remote in UK"], None, False),
    (["San Jose, Costa Rica"], None, False),
    (["Toronto, CA"], None, False),
    (["Remote - Remote", "Sydney - Australia - Sydney, 2000 Australia"], None, False),
]


@pytest.mark.parametrize("locs,tier,us", CASES)
def test_tier_and_us(locs, tier, us):
    assert L.classify(locs) == tier
    assert L.is_us(locs) == us


def test_high_pay_rule(profile):
    desc = "The pay range for this role is $140,000 - $180,000 per year."
    assert L.high_pay_ok("Acme", ["Seattle, WA"], "", desc, profile)
    assert not L.high_pay_ok("Acme", ["Seattle, WA"], "", "The pay range is $60,000 - $80,000.", profile)
    assert not L.high_pay_ok("Acme", ["London, UK"], "", desc, profile)       # never outside the US
    assert L.high_pay_ok("NVIDIA", ["Seattle, WA"], "", "", profile)        # FAANG+ anywhere in the US


def test_new_grad_rule_keeps_us_roles_outside_california(profile):
    from longspur.models import Job

    def job(title, locs, desc="", salary="", **kw):
        return Job(source="t", company="Acme", title=title, url="u", native_id="1", locations=locs,
                   description=desc, salary=salary, **kw)

    # the title or the posting says new grad -> kept anywhere in the US, under 🗽
    assert L.us_tier(job("Software Engineer, New Grad 2027", ["Boise, ID"]), profile) == L.US_GRAD
    assert L.us_tier(job("Software Engineer", ["Chicago, IL"], "We are hiring recent college graduates."), profile) == L.US_GRAD
    assert L.us_tier(job("Data Scientist", ["Denver, CO"], "", via_simplify=True), profile) == L.US_GRAD   # Simplify New-Grad board
    # $100k+ still wins the 💵 tag
    assert L.us_tier(job("Software Engineer, New Grad", ["Seattle, WA"], "Pay: $120,000 - $150,000"), profile) == L.US_PAY
    # "junior" / "entry level" alone, no pay -> dropped as before
    assert L.us_tier(job("Junior Software Engineer", ["Columbus, OH"], "Entry level role."), profile) is None
    # never outside the US
    assert L.us_tier(job("Software Engineer, New Grad", ["London, UK"]), profile) is None
    # switched off -> dropped
    off = {**profile, "locations": {**profile["locations"], "us_new_grad": {"enabled": False}}}
    assert L.us_tier(job("Software Engineer, New Grad", ["Boise, ID"]), off) is None


@pytest.mark.parametrize("locs,la", [
    (["Santa Monica, CA"], True), (["Long Beach, California"], True), (["El Segundo, CA", "Seattle, WA"], True),
    (["Los Angeles, USA"], True), (["Glendale, AZ"], False), (["Pasadena, TX"], False), (["San Francisco, CA"], False),
    (["Irvine, CA"], False), (["Remote"], False),
])
def test_los_angeles_area(locs, la):
    assert L.is_la(locs) == la


def test_new_grad_titles_pass_the_crawl_prefilter_anywhere_in_the_us(ctx):
    """🗽 A new-grad / early-career title outside CA / TX must reach the 🗽 rule at every crawler (Workday,
    Eightfold, iCIMS ...), not only Greenhouse / Lever / Ashby (2026-12-14)."""
    for title, locs in (("Software Engineer Asc - Early Career", ["King of Prussia, PA"]),
                        ("Software Engineer - New Grad", ["New York, New York"]),
                        ("Software Engineer, University Grad 2027", ["Seattle, WA"])):
        assert ctx.prefilter(title, locs, "Some Company"), title
    assert not ctx.prefilter("Software Engineer", ["Seattle, WA"], "Some Company")          # no new-grad wording
    assert not ctx.prefilter("Software Engineer - New Grad", ["London, UK"], "Some Company")  # outside the US
