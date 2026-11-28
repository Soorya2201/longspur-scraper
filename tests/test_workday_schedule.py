"""Workday daily schedule (longspur/sources/workday.py): which tenants refresh in a scan, and what a skipped,
failed or deferred tenant returns."""
import time

import pytest

from longspur.models import Job
from longspur.sources import Ctx
from longspur.sources import workday as wd


class Cache:
    def __init__(self):
        self.data = {}

    def get(self, k):
        return self.data.get(k)

    def put(self, k, **v):
        self.data.setdefault(k, {}).update(v)


def co(name, priority=False):
    return {"name": name, "ats": "workday", "host": f"{name.lower()}.wd5.myworkdayjobs.com", "tenant": name.lower(),
            "site": "External", "priority": priority}


def job(company, title="Software Engineer, New Grad"):
    return Job(source="workday", company=company, title=title, url="u", native_id=title, locations=["Santa Clara, CA"])


PROFILE = {"limits": {"workday_every_hours": 24, "workday_per_scan": 2}}


@pytest.fixture(autouse=True)
def _not_on_github(monkeypatch):
    """These tests describe the Mac / local behaviour; GitHub Actions sets GITHUB_ACTIONS=true for the test job
    too, which switches workday.configure() to its CI mode (no 429 waits). The CI-mode test sets it itself."""
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


def test_plan_refreshes_big_and_failed_first_and_respects_the_cap():
    cache, now = Cache(), time.time()
    a, b, c, d = co("Small"), co("NVIDIA"), co("Adobe", priority=True), co("Stale")
    for x in (a, b, c, d):
        cache.put(wd._state_key(x), at=now - 3600, jobs=[])           # all fresh...
    cache.put(wd._state_key(d), at=now - 30 * 3600)                    # ...except Stale (30h old)
    cache.put(wd._state_key(a), failed="RateLimited: 429")             # ...and Small failed last time
    big = lambda e: e["name"] in ("NVIDIA",) or e.get("priority")
    out = wd.plan([a, b, c, d], cache, PROFILE, big)
    assert out == {"workday": 4, "from_mac": 0, "left_to_mac": 0, "due": 2, "refreshing": 2}
    assert a["_wd_refresh"] and d["_wd_refresh"] and not b["_wd_refresh"] and not c["_wd_refresh"]

    # nothing cached yet: big companies take the first slots
    cache2 = Cache()
    e, f, g = co("Small"), co("NVIDIA"), co("Adobe", priority=True)
    wd.plan([e, f, g], cache2, PROFILE, big)
    assert f["_wd_refresh"] and g["_wd_refresh"] and not e["_wd_refresh"]


def test_skipped_failed_and_deferred_tenants(monkeypatch):
    cache = Cache()
    ctx = Ctx(profile={}, gate=None, cache=cache)
    n = co("NVIDIA")

    # refreshed: live result is returned and saved
    monkeypatch.setattr(wd, "_fetch_live", lambda c, ctx, market: [job("NVIDIA")])
    n["_wd_refresh"] = True
    assert [j.title for j in wd.fetch(n, ctx)] == ["Software Engineer, New Grad"]
    assert cache.get(wd._state_key(n))["jobs"]

    # not its turn: the saved result is re-served without a request
    monkeypatch.setattr(wd, "_fetch_live", lambda *a: pytest.fail("should not fetch"))
    n["_wd_refresh"] = False
    assert [j.company for j in wd.fetch(n, ctx)] == ["NVIDIA"]

    # refresh refused (429): the last good result is kept, and the tenant is marked to go first next scan
    def limited(*a):
        raise wd.RateLimited("429")
    monkeypatch.setattr(wd, "_fetch_live", limited)
    n["_wd_refresh"] = True
    assert [j.company for j in wd.fetch(n, ctx)] == ["NVIDIA"]
    assert cache.get(wd._state_key(n))["failed"]

    # never fetched and not its turn: Deferred, so the scan counts it as not scanned (its roles stay open)
    new = co("Adobe")
    new["_wd_refresh"] = False
    with pytest.raises(wd.Deferred):
        wd.fetch(new, ctx)


def test_shard_from_host():
    assert wd._shard("https://nxp.wd3.myworkdayjobs.com/wday/cxs/nxp/careers/jobs") == "wd3"
    assert wd._shard("https://wd5.myworkdaysite.com/wday/cxs/chewy/x/jobs") == "wd5"
    assert wd._shard("https://accenture.wd103.myworkdayjobs.com/wday/cxs/a/b/jobs") == "wd103"


def test_a_refusing_tenant_is_skipped_but_its_shard_is_not(monkeypatch):
    wd.configure({"limits": {"workday_min_gap": 0, "workday_slow_shards": {}, "workday_429_waits": [0]}})
    calls = []

    class R:
        status_code, headers = 429, {"Retry-After": "0"}

    class Sess:
        def request(self, *a, **k):
            calls.append(a[1])
            return R()
    monkeypatch.setattr(wd, "_session", lambda: Sess())
    with pytest.raises(wd.RateLimited):
        wd.post_json("https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/x/jobs", {})
    n = len(calls)
    with pytest.raises(wd.RateLimited):          # the same tenant again: no request at all
        wd.post_json("https://pwc.wd3.myworkdayjobs.com/wday/cxs/pwc/z/jobs", {})
    assert len(calls) == n
    with pytest.raises(wd.RateLimited):          # another tenant on the same shard still gets asked
        wd.post_json("https://sec.wd3.myworkdayjobs.com/wday/cxs/sec/y/jobs", {})
    assert len(calls) > n
    wd.configure({})                              # a new scan starts with every shard open


def test_newer_results_from_the_mac_are_adopted(tmp_path):
    import gzip, json
    cache, now = Cache(), time.time()
    n, a = co("NVIDIA"), co("Adobe")
    cache.put(wd._state_key(n), at=now - 50 * 3600, jobs=[])          # ours: 50h old
    cache.put(wd._state_key(a), at=now - 1 * 3600, jobs=[])           # ours: newer than the Mac's
    p = tmp_path / "state.json.gz"
    with gzip.open(p, "wt") as fh:
        json.dump({wd._state_key(n): {"at": now - 2 * 3600, "jobs": [{"source": "workday", "company": "NVIDIA",
                    "title": "SWE, New Grad", "url": "u", "native_id": "1"}], "market": []},
                   wd._state_key(a): {"at": now - 9 * 3600, "jobs": [], "market": []}}, fh)
    assert wd.adopt_shared([n, a], cache, p) == 1
    assert cache.get(wd._state_key(n))["jobs"][0]["title"] == "SWE, New Grad"
    assert cache.get(wd._state_key(a))["at"] == pytest.approx(now - 3600)


def test_repeat_refusers_are_left_to_the_mac(monkeypatch):
    """A tenant GitHub's IPs refused 3 scans in a row is not retried there for 3 days (the Mac refreshes it);
    with nothing cached it is deferred, not reported as a failure. The Mac's own plan (skip_refusers=False)
    still refreshes it."""
    cache, now = Cache(), time.time()
    a, b = co("Samsung"), co("Adobe")
    cache.put(wd._state_key(a), refusals=3, tried=now - 3600)
    out = wd.plan([a, b], cache, PROFILE, lambda c: False)
    assert out["left_to_mac"] == 1 and not a["_wd_refresh"] and b["_wd_refresh"]
    wd.configure(PROFILE)
    ctx = Ctx(profile=PROFILE, gate=None, cache=cache)
    with pytest.raises(wd.Deferred, match="Mac"):
        wd.fetch(a, ctx)
    cache.put(wd._state_key(a), tried=now - 4 * 86400)              # 3 days later GitHub tries once more
    wd.plan([a, b], cache, PROFILE, lambda c: False)
    assert a["_wd_refresh"]
    a2 = co("Samsung")
    cache.put(wd._state_key(a2), tried=now)
    wd.plan([a2], cache, PROFILE, lambda c: False, skip_refusers=False)
    assert a2["_wd_refresh"]


def test_refusal_count_rises_on_429_and_resets_on_success(monkeypatch):
    cache = Cache()
    a = co("Nissan")
    wd.configure(PROFILE)
    ctx = Ctx(profile=PROFILE, gate=None, cache=cache)
    a["_wd_refresh"] = True

    def refuse(*_a, **_k):
        raise wd.RateLimited("429")
    monkeypatch.setattr(wd, "_fetch_live", refuse)
    for _ in range(2):
        with pytest.raises(wd.RateLimited):
            wd.fetch(a, ctx)
    assert cache.get(wd._state_key(a))["refusals"] == 2
    monkeypatch.setattr(wd, "_fetch_live", lambda c, ctx, m: [job("Nissan")])
    assert len(wd.fetch(a, ctx)) == 1 and cache.get(wd._state_key(a))["refusals"] == 0


def test_dropped_connection_is_retried(monkeypatch):
    import requests
    wd.configure({"limits": {"workday_429_waits": [0, 0], "workday_min_gap": 0}})
    calls = []

    class R:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"ok": 1}

    def request(*_a, **_k):
        calls.append(1)
        if len(calls) < 3:
            raise requests.ConnectionError("no route")
        return R()
    monkeypatch.setattr(wd._session(), "request", request)
    assert wd.post_json("https://x.wd7.myworkdayjobs.com/wday/cxs/x/y/jobs", {}) == {"ok": 1} and len(calls) == 3


def test_on_github_a_429_is_not_waited_out_and_a_refusing_shard_rests(monkeypatch):
    """GitHub Actions: no 429 waits; after 3 refusals in a row a shard rests for the scan (cached results kept);
    a success in between resets the count, so a tenant that answers keeps refreshing."""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    wd.configure({"limits": {"workday_min_gap": 0, "workday_slow_shards": {}, "workday_429_waits": [99, 99],
                             "workday_429_waits_ci": [], "workday_shard_rest_after_ci": 3}})
    assert wd._CFG["waits"] == ()
    ok_hosts = {"nvidia"}
    calls = []

    class R:
        def __init__(self, code):
            self.status_code, self.headers = code, {}

        def raise_for_status(self):
            pass

        def json(self):
            return {"jobPostings": []}

    class Sess:
        def request(self, method, url, **k):
            calls.append(url)
            return R(200 if url.split("//")[1].split(".")[0] in ok_hosts else 429)
    monkeypatch.setattr(wd, "_session", lambda: Sess())
    monkeypatch.setattr(time, "sleep", lambda s: pytest.fail("must not sleep on GitHub"))
    url = lambda t: f"https://{t}.wd1.myworkdayjobs.com/wday/cxs/{t}/x/jobs"
    for t in ("a", "b"):
        with pytest.raises(wd.RateLimited):
            wd.post_json(url(t), {})
    wd.post_json(url("nvidia"), {})                      # success resets the count
    for t in ("c", "d", "e"):
        with pytest.raises(wd.RateLimited):
            wd.post_json(url(t), {})
    n = len(calls)
    with pytest.raises(wd.ShardResting):                 # 3 in a row: the shard rests, no request sent
        wd.post_json(url("f"), {})
    assert len(calls) == n
    ok_hosts.add("g")
    wd.post_json("https://g.wd5.myworkdayjobs.com/wday/cxs/g/x/jobs", {})   # other shards are unaffected
    monkeypatch.delenv("GITHUB_ACTIONS")
    wd.configure({})
    assert wd._CFG["shard_rest_after"] == 0 and wd._CFG["waits"] == (15, 40)   # Mac / local: unchanged


def test_a_resting_shard_keeps_the_cached_result_and_does_not_count_as_a_refusal(monkeypatch):
    wd.configure(PROFILE)
    cache = Cache()
    c = co("Adient")
    key = wd._state_key(c)
    cache.put(key, at=time.time() - 3600, jobs=wd._dump([job("Adient")]), market=wd._dump([]), refusals=0)
    ctx = Ctx(profile={}, cache=cache, gate=None)

    def resting(*a):
        raise wd.ShardResting("wd3 refused 3 tenants in a row this scan")
    monkeypatch.setattr(wd, "_fetch_live", resting)
    c["_wd_refresh"] = True
    assert [j.company for j in wd.fetch(c, ctx)] == ["Adient"]
    assert cache.get(key)["refusals"] == 0
    c2 = co("Nocache")
    c2["_wd_refresh"] = True
    with pytest.raises(wd.Deferred):
        wd.fetch(c2, ctx)


def test_mac_backs_off_tenants_that_keep_refusing():
    import time as _t
    from longspur.sources import workday as wd

    class Cache(dict):
        def get(self, k):
            return dict.get(self, k)

    never = {"name": "Never", "ats": "workday", "host": "never.wd3.myworkdayjobs.com", "site": "x"}
    seen = {"name": "Seen", "ats": "workday", "host": "seen.wd3.myworkdayjobs.com", "site": "x"}
    fresh = {"name": "Fresh", "ats": "workday", "host": "fresh.wd3.myworkdayjobs.com", "site": "x"}
    now = _t.time()
    cache = Cache({
        wd._state_key(never): {"refusals": 12, "tried": now - 3 * 86400},                 # tried 3 days ago
        wd._state_key(seen): {"refusals": 6, "tried": now - 3 * 86400, "at": now - 9 * 86400, "jobs": [],
                              "failed": "429"},                                            # answered before
        wd._state_key(fresh): {"refusals": 1, "tried": now - 3600},
    })
    prof = {"limits": {"workday_every_hours": 20}}
    out = wd.plan([never, seen, fresh], cache, prof, lambda c: False, skip_refusers=False, mac_backoff=True)
    assert out["backed_off"] == 1
    assert not never["_wd_refresh"] and seen["_wd_refresh"] and fresh["_wd_refresh"]
    wd.plan([never, seen, fresh], cache, prof, lambda c: False, skip_refusers=False, mac_backoff=False)
    assert never["_wd_refresh"]
