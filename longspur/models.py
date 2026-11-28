from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import List, Optional
from urllib.parse import parse_qs, urlparse


@dataclass
class Job:
    source: str                      # crawler that produced it: greenhouse, workday, simplify, ...
    company: str
    title: str
    url: str
    native_id: str                   # id inside the source system
    locations: List[str] = field(default_factory=list)
    description: str = ""            # plain text; may be filled in later
    posted_at: Optional[float] = None  # epoch seconds, when the source exposes it
    remote: bool = False
    via_simplify: bool = False       # also listed on SimplifyJobs/New-Grad-Positions
    sponsorship: str = ""            # Simplify's sponsorship field, when known
    salary: str = ""
    grad_hint: bool = False          # the source itself flags this as a university / new grad role
    origin: str = ""                 # set by the 🔭 board sweep: the board it came from ("sweep:ashby:pylon-labs")
    listed_elsewhere: bool = False   # a swept role that a feed (Simplify / speedrun) also lists
    auth_note: str = ""              # ❗ the source couldn't read the full posting, so sponsorship is unverified

    @property
    def key(self) -> str:
        ident = ats_identity(self.url)
        if ident:
            return f"{ident[0]}:{ident[1]}"
        return f"{self.source}:{self.native_id}"

    @property
    def fuzzy_key(self) -> str:
        return f"{norm_company(self.company)}|{norm_title(self.title)}"

    def to_dict(self) -> dict:
        return asdict(self)


_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def ats_identity(url: str):
    """Map a job URL to (ats, native id) so the same posting found via two routes dedupes."""
    if not url:
        return None
    try:
        u = urlparse(url)
    except ValueError:
        return None
    host = (u.netloc or "").lower()
    path = u.path or ""
    qs = parse_qs(u.query)
    if "gh_jid" in qs:
        return ("greenhouse", qs["gh_jid"][0])
    if "greenhouse.io" in host:
        m = re.search(r"/jobs/(\d+)", path)
        if m:
            return ("greenhouse", m.group(1))
    if "lever.co" in host:
        m = re.search(_UUID, path, re.I)
        if m:
            return ("lever", m.group(0).lower())
    if "ashbyhq.com" in host:
        m = re.search(_UUID, path, re.I)
        if m:
            return ("ashby", m.group(0).lower())
    if "myworkdayjobs.com" in host or "myworkdaysite.com" in host:
        tenant = host.split(".")[0]
        m = re.search(r"_([A-Za-z0-9-]+?)(?:-\d+)?/?$", path)
        if m:
            return ("workday", f"{tenant}:{m.group(1).upper()}")
    if "smartrecruiters.com" in host:
        m = re.search(r"/(\d{6,})", path)
        if m:
            return ("smartrecruiters", m.group(1))
    return None


def alias_key(url: str):
    """A second identity for sites reachable under two URLs, e.g. Qualcomm's careers.qualcomm.com/careers/job/N
    vs qualcomm.eightfold.ai/careers/job/N, or Apple /details/N with and without the title slug."""
    try:
        u = urlparse(url or "")
    except ValueError:
        return None
    host, path = u.netloc.lower(), u.path or ""
    m = re.search(r"/careers/job/(\d{6,})", path)
    if m:
        return f"position:{m.group(1)}"
    m = re.search(r"jobs\.apple\.com$", host) and re.search(r"/details/(\d+)", path)
    if m:
        return f"apple:{m.group(1)}"
    m = "amazon.jobs" in host and re.search(r"/jobs/(\d+)", path)
    if m:
        return f"amazon:{m.group(1)}"
    # Oracle Recruiting Cloud: <tenant>.fa.<dc>.oraclecloud.com/.../job/N; Oracle's own careers.oracle.com is
    # its eeho tenant. The id is per tenant, so the tenant is part of the alias.
    m = (host.endswith(".oraclecloud.com") or host == "careers.oracle.com") and re.search(r"/job/(\d+)", path)
    if m:
        tenant = "eeho" if host == "careers.oracle.com" else host.split(".")[0]
        return f"oraclecx:{tenant}:{m.group(1)}"
    m = "google.com" in host and re.search(r"/jobs/results/(\d+)", path)
    if m:
        return f"google:{m.group(1)}"
    # The speedrun talent network ends each job URL with the first 8 hex digits of the company's Ashby
    # posting id (".../member-of-technical-staff-...-44642065" = jobs.ashbyhq.com/<org>/44642065-e592-...).
    m = "ashbyhq.com" in host and re.search(r"/([0-9a-f]{8})-[0-9a-f]{4}-", path)
    if m:
        return f"ashby8:{m.group(1)}"
    m = "speedrun-talent-network.com" in host and re.search(r"-([0-9a-f]{8})/?$", path)
    if m:
        return f"ashby8:{m.group(1)}"
    return None


_CO_SUFFIX = re.compile(r"\b(inc|llc|ltd|corp|corporation|co|company|technologies|technology|labs|ai|systems|usa|us)\b\.?", re.I)


def norm_company(name: str) -> str:
    s = _CO_SUFFIX.sub(" ", (name or "").lower())
    return re.sub(r"[^a-z0-9]+", "", s)


def norm_title(title: str) -> str:
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", s).strip()
