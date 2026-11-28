"""config/companies.yaml is well-formed: every entry names a crawler that exists and carries the fields that
crawler needs, so a typo can't silently turn a company off."""
from pathlib import Path

import yaml

from longspur.sources import registry

ROOT = Path(__file__).resolve().parent.parent
NEEDS = {"workday": {"host", "tenant", "site"}, "oracle": {"host", "site"}, "greenhouse": {"id"}, "ashby": {"id"},
         "lever": {"id"}, "smartrecruiters": {"id"}, "gem": {"id"}, "workable": {"id"}, "icims": {"host"},
         "successfactors": {"base"}, "taleo": {"host", "section"}, "phenom": {"base"}, "jibe": {"host"},
         "firecrawl": {"list_urls", "link_pattern"}}


def test_companies_yaml():
    companies = yaml.safe_load((ROOT / "config" / "companies.yaml").read_text())
    known = registry()
    names = [c["name"] for c in companies]
    assert len(names) == len(set(names)), "duplicate company names"
    for c in companies:
        assert c["ats"] in known, f"{c['name']}: unknown ats {c['ats']}"
        missing = NEEDS.get(c["ats"], set()) - set(c)
        assert not missing, f"{c['name']}: missing {missing}"
        assert c.get("scope") in (None, "us"), f"{c['name']}: scope must be 'us' or absent"
