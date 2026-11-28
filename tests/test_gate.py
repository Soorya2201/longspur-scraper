"""Scan gate (longspur/gate.py): one scheduled scan about every 3 hours, ~4 h when the month's minutes run short."""
from datetime import datetime, timedelta, timezone

from longspur.gate import MIN_GAP, SLOW_GAP, decide

NOW = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)      # half-way through a 30-day month


def ago(minutes):
    return NOW - timedelta(minutes=minutes)


def test_first_scan_runs():
    assert decide(NOW, None, 0)[0]


def test_three_hour_gap():
    assert MIN_GAP == 170
    assert not decide(NOW, ago(60), 500)[0]           # an hour after the last scan: skip
    assert not decide(NOW, ago(160), 500)[0]
    assert decide(NOW, ago(175), 500)[0]              # ~3 h later: scan


def test_budget_widens_the_gap():
    # 1,000 min used by mid-month projects ~2,000 for the month: over budget, so ~4 h between scans
    assert not decide(NOW, ago(200), 1000)[0]
    assert decide(NOW, ago(SLOW_GAP + 5), 1000)[0]
    assert decide(NOW, ago(200), 600)[0]              # on budget: the normal 3 h gap applies


def test_monthly_job_is_not_projected():
    # a 180-min startup-radar run on the 1st must not look like 180 min every few days
    assert decide(NOW, ago(175), scan_minutes=600, other_minutes=180)[0]


def test_start_of_month_does_not_overreact():
    early = datetime(2026, 11, 1, 0, 30, tzinfo=timezone.utc)
    assert decide(early, early - timedelta(minutes=180), 20)[0]
