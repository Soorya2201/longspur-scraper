from __future__ import annotations

import threading

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/128.0 Safari/537.36"
)
TIMEOUT = 25

_local = threading.local()


def session() -> requests.Session:
    """One pooled session per thread, with backoff on 429/5xx (Retry-After honored)."""
    s = getattr(_local, "session", None)
    if s is None:
        s = requests.Session()
        retry = Retry(
            total=6,                 # 429s: waits ~1.5, 3, 6, 12, 24, 48 s (or Retry-After) before giving up
            # a host that can't be reached (DNS gone, connect timeout) is retried once, not six times: with the
            # 429 backoff each dead iCIMS host took ~93 s, and 42 of them pushed every scan past its 30-minute
            # limit from 2026-12-22, so no scan finished and nothing was saved
            connect=1,
            read=2,
            backoff_factor=1.5,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=None,
            respect_retry_after_header=True,
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=16, pool_maxsize=16)
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        s.headers.update({
            "User-Agent": BROWSER_UA,
            "Accept": "application/json, text/html;q=0.9, */*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        _local.session = s
    return s


# Requests in flight at once per host. The scan's source workers and the board sweep's workers all hit the same
# few public job-board APIs; together they tripped Greenhouse's limit (Stripe, Scale AI, Roku, ... got 429 after
# every retry in the 2026-11-24 scan). Hosts not listed here are unlimited.
HOST_LIMITS = {
    "boards-api.greenhouse.io": 6,
    "api.ashbyhq.com": 6,
    "jobs.ashbyhq.com": 6,
    "api.lever.co": 6,
    "api.smartrecruiters.com": 4,
    "apply.workable.com": 2,
    "api.rippling.com": 3,
    "ats.rippling.com": 4,
}
_host_sems: dict = {}
_host_lock = threading.Lock()


def _host_sem(url: str):
    host = url.split("//", 1)[-1].split("/", 1)[0].lower()
    limit = HOST_LIMITS.get(host)
    if not limit:
        return None
    with _host_lock:
        if host not in _host_sems:
            _host_sems[host] = threading.BoundedSemaphore(limit)
        return _host_sems[host]


# Hosts that could not be reached at all this run (no DNS answer, or the connection timed out after its retry):
# later requests to them fail at once instead of each waiting out its own timeouts.
_dead_hosts: dict = {}


class HostUnreachable(requests.ConnectionError):
    pass


def _host(url: str) -> str:
    return url.split("//", 1)[-1].split("/", 1)[0].split("?", 1)[0].lower()


def _unreachable(exc: Exception) -> bool:
    text = repr(exc)
    return isinstance(exc, (requests.ConnectTimeout, requests.ConnectionError)) and not isinstance(exc, requests.ReadTimeout) \
        and ("NameResolution" in text or "Failed to resolve" in text or "ConnectTimeout" in text
             or "Name or service not known" in text or "nodename nor servname" in text)


def _send(method: str, url: str, **kw):
    host = _host(url)
    if host in _dead_hosts:
        raise HostUnreachable(f"{host} unreachable earlier this run: {_dead_hosts[host]}")
    try:
        return session().request(method, url, timeout=kw.pop("timeout", TIMEOUT), **kw)
    except requests.RequestException as exc:
        if _unreachable(exc):
            _dead_hosts[host] = type(exc).__name__
        raise


def _request(method: str, url: str, **kw):
    sem = _host_sem(url)
    if sem is None:
        return _send(method, url, **kw)
    with sem:
        return _send(method, url, **kw)


def get_json(url: str, **kw):
    r = _request("GET", url, **kw)
    r.raise_for_status()
    return r.json()


def post_json(url: str, payload, **kw):
    r = _request("POST", url, json=payload, **kw)
    r.raise_for_status()
    return r.json()


def get_text(url: str, **kw) -> str:
    r = _request("GET", url, **kw)
    r.raise_for_status()
    return r.text
