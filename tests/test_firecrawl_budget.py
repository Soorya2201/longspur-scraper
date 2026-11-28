"""Firecrawl credit pacing (longspur/sources/firecrawl.py): basic proxy only, real cost charged, an even daily share
of the balance left until renewal with nothing left over, early refreshes that use spare room, and a source that
runs out re-serves its last result instead of failing."""
import datetime as dt

import pytest

from longspur.sources import firecrawl as F


class Resp:
    def __init__(self, data, status=200):
        self._data, self.status_code, self.ok, self.headers = data, status, status == 200, {}

    def json(self):
        return self._data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)


@pytest.fixture(autouse=True)
def fresh_budget(monkeypatch):
    F._BUDGET.clear()
    monkeypatch.setenv("FIRECRAWL_API_KEY", "test")
    yield
    F._BUDGET.clear()


def test_days_left_to_renewal():
    assert F._days_left(dt.date(2026, 11, 9), 3) == 24       # renews Dec 3
    assert F._days_left(dt.date(2026, 11, 2), 3) == 1
    assert F._days_left(dt.date(2026, 12, 20), 3) == 14      # across the year end


def test_daily_allowance_is_an_even_share():
    assert F.RESERVE == 0                                     # every credit gets used
    assert F.daily_allowance(1000, 25, 0) == pytest.approx(40)
    assert F.daily_allowance(1000, 25, 30) == pytest.approx(1030 / 25 - 30)
    assert F.daily_allowance(295, 24, 50) == 0                # today already over its share
    assert F.daily_allowance(37, 0.6, 0) == 37                # last day of the period: spend what's left


def test_whole_period_spends_everything_and_never_early():
    """Simulate a 30-day period where every day spends its full allowance: all 1,000 used, none before the end."""
    remaining = 1000.0
    for day in range(30):
        spend = F.daily_allowance(remaining, 30 - day, 0)
        assert spend <= remaining
        remaining -= spend
        assert day == 29 or remaining > 0
    assert remaining == pytest.approx(0)


def test_scan_share_spreads_over_the_day():
    assert F.scan_share(40, 0) == pytest.approx(5)            # 8 scans left today
    assert F.scan_share(40, 22) == pytest.approx(40)          # the last scan of the day gets the rest


def test_scrape_uses_basic_proxy_charges_real_cost_and_stops(ctx, monkeypatch):
    sent = []
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: Resp({"data": {"remainingCredits": 24 * 3}}))

    def post(url, json=None, **k):
        sent.append(json)
        return Resp({"data": {"markdown": "# x", "metadata": {"creditsUsed": 1}}})
    monkeypatch.setattr(F.requests, "post", post)
    monkeypatch.setattr(F, "_days_left", lambda today, reset_day: 24)
    F.configure(ctx)                                          # 72 over 24 days -> 3 today
    for _ in range(3):
        F._scrape("https://example.com", ["markdown"])
    assert all(p["proxy"] == "basic" for p in sent)
    with pytest.raises(F.CreditBudget):
        F._scrape("https://example.com", ["markdown"])
    assert len(sent) == 3
    day = ctx.cache.get(f"firecrawl-spent:{dt.datetime.now(dt.timezone.utc).date().isoformat()}")
    assert day["n"] == 3                                      # remembered for the next scan today


def test_source_reuses_last_result_when_budget_is_spent(ctx, monkeypatch):
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: Resp({"data": {"remainingCredits": 0}}))
    monkeypatch.setattr(F.requests, "post", lambda *a, **k: pytest.fail("no credits may be spent"))
    old = {"source": "firecrawl", "company": "Tesla", "title": "Software Engineer", "url": "u", "native_id": "u",
           "locations": ["Bay Area, CA"], "description": "d"}
    ctx.cache.put("firecrawl-state:Tesla", at=0, jobs=[old])  # stale: would normally refresh
    jobs = F.fetch({"name": "Tesla", "list_urls": ["https://t"], "link_pattern": "x", "every_hours": 24}, ctx)
    assert [j.title for j in jobs] == ["Software Engineer"]


def test_period_end_from_api_is_used(ctx, monkeypatch):
    end = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=10)).isoformat().replace("+00:00", "Z")
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: Resp({"data": {"remainingCredits": 500, "billingPeriodEnd": end}}))
    F.configure(ctx)
    assert F._BUDGET["days"] == pytest.approx(10, abs=0.1)
    assert F._BUDGET["allowed"] == pytest.approx(50, abs=1)


def test_early_refresh_only_with_room(ctx, monkeypatch):
    import time
    monkeypatch.setattr(F.requests, "get", lambda *a, **k: Resp({"data": {"remainingCredits": 1000}}))
    monkeypatch.setattr(F, "_days_left", lambda today, reset_day: 25)
    F.configure(ctx)
    F._BUDGET.update(share=10, promised=0, allowed=40)
    src = {"every_hours": 24, "min_hours": 6}
    assert not F.due({"at": time.time() - 3 * 3600, "jobs": []}, src, 5)      # too soon, even with room
    assert F.due({"at": time.time() - 7 * 3600, "jobs": []}, src, 5)          # spare room: refresh early
    assert F.due({"at": time.time() - 7 * 3600, "jobs": []}, src, 5)          # the slice holds two of these
    assert not F.due({"at": time.time() - 7 * 3600, "jobs": []}, src, 5)      # slice used up
    assert F.due({"at": time.time() - 25 * 3600, "jobs": []}, src, 5)         # scheduled refresh always
    assert F.due({}, src, 5)                                                  # never scraped yet
