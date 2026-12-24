"""A host that can't be reached fails fast and is skipped for the rest of the run (dead iCIMS hosts once took
~93 s each and pushed every scan past its 30-minute limit)."""
from __future__ import annotations

import pytest
import requests

from longspur import http


def test_unreachable_host_is_skipped_after_the_first_failure(monkeypatch):
    calls = []

    class FakeSession:
        def request(self, method, url, **kw):
            calls.append(url)
            raise requests.ConnectionError("NameResolutionError: Failed to resolve 'careers-x.icims.com'")
    monkeypatch.setattr(http, "session", lambda: FakeSession())
    monkeypatch.setattr(http, "_dead_hosts", {})
    with pytest.raises(requests.ConnectionError):
        http.get_text("https://careers-x.icims.com/jobs/search")
    with pytest.raises(http.HostUnreachable):
        http.get_text("https://careers-x.icims.com/jobs/1/job")
    assert calls == ["https://careers-x.icims.com/jobs/search"]      # the second request never went out


def test_a_slow_answer_is_not_a_dead_host(monkeypatch):
    class FakeSession:
        def request(self, method, url, **kw):
            raise requests.ReadTimeout("read timed out")
    monkeypatch.setattr(http, "session", lambda: FakeSession())
    monkeypatch.setattr(http, "_dead_hosts", {})
    with pytest.raises(requests.ReadTimeout):
        http.get_text("https://slow.example.com/x")
    assert http._dead_hosts == {}


def test_connection_failures_retry_once_but_429s_keep_their_backoff():
    retry = http.session().get_adapter("https://x").max_retries
    assert retry.connect == 1 and retry.total == 6 and 429 in retry.status_forcelist
