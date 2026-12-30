"""Lever / Workable / Rippling / BambooHR boards in the sweep: paced, rotated, and never closed for not being due."""
import types

import pytest

from longspur import discover
from longspur.models import Job
from longspur.sources import Ctx, DescCache, sweep


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setattr(sweep.time, "sleep", lambda s: None)
    boards = {f"lever:{n}": {"ats": "lever", "slug": n, "name": n} for n in ("Alpha", "beta", "gone")}
    monkeypatch.setattr(discover, "load", lambda: {"boards": boards})
    return Ctx(profile={"sweep": {"workers": 1}}, gate=None, cache=DescCache(tmp_path / "c.gz"))


def job(company):
    return Job(source="lever", company=company, title="Software Engineer", url=f"https://jobs.lever.co/{company}/1",
               native_id="1", locations=["San Francisco, CA"], description="")


def crawler(calls, fail=None):
    def fetch(company, ctx):
        calls.append(company["id"])
        if company["id"] == "gone":
            raise fail or RuntimeError("404")
        return [job(company["id"])]
    return fetch


def test_boards_are_read_once_per_period_and_skipped_ones_are_not_ok(ctx, monkeypatch):
    calls = []
    monkeypatch.setitem(sweep.LANES, "lever", (crawler(calls), 0))
    jobs = sweep.fetch({"name": "Board sweep"}, ctx)
    assert {j.origin for j in jobs} == {"sweep:lever:Alpha", "sweep:lever:beta"}
    assert ctx.sweep["ok"] == {"sweep:lever:Alpha", "sweep:lever:beta"}      # a failed board can't close its roles
    calls.clear()
    assert sweep.fetch({"name": "Board sweep"}, ctx) == []
    assert calls == [] and ctx.sweep["ok"] == set()                          # not due: nothing read, nothing closed
    assert len(ctx.sweep["all"]) == 3 and ctx.sweep["waiting"] == 3          # still known, so its roles aren't deleted


def test_rate_limited_boards_are_first_next_time(ctx, monkeypatch):
    calls, refused = [], RuntimeError("429")
    refused.response = types.SimpleNamespace(status_code=429)
    monkeypatch.setitem(sweep.LANES, "lever", (crawler(calls, refused), 0))
    sweep.fetch({"name": "Board sweep"}, ctx)
    calls.clear()
    sweep.fetch({"name": "Board sweep"}, ctx)
    assert calls == ["gone"]


def test_slugs_are_found_in_job_links():
    text = ("https://jobs.lever.co/GetWingApp/1 https://apply.workable.com/bask-health-1/j/X "
            "https://ats.rippling.com/en-US/aalyria-careers/jobs/1 https://alkira.bamboohr.com/careers/3 https://www.bamboohr.com/x")
    assert set(discover._slugs(text)) == {("lever", "GetWingApp"), ("workable", "bask-health-1"),
                                          ("rippling", "aalyria-careers"), ("bamboohr", "alkira")}


def test_rippling_reads_details_from_the_api_and_merges_locations(tmp_path, monkeypatch):
    from longspur.sources import rippling
    urls = []

    def get_json(url, **kw):
        urls.append(url)
        if url.endswith("/jobs"):
            return [{"uuid": "u1", "name": "Software Engineer", "url": "https://ats.rippling.com/x/jobs/u1",
                     "workLocation": {"label": place}} for place in ("Austin, TX", "New York, NY")]
        return {"description": {"company": "<p>About us</p>", "role": "<p>New grads welcome</p>"},
                "createdOn": "2026-12-20T10:00:00Z"}

    monkeypatch.setattr(rippling, "get_json", get_json)
    ctx = types.SimpleNamespace(screen=lambda t, l: "keep", cache=DescCache(tmp_path / "c.gz"), market=[], detail_budget=9)
    [j] = rippling.fetch({"name": "X", "id": "x"}, ctx)
    assert j.locations == ["Austin, TX", "New York, NY"] and "New grads welcome" in j.description and j.posted_at
    assert all(u.startswith("https://api.rippling.com/") for u in urls)
