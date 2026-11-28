"""🎓 USC student / research-lab postings that never reach a careers site.

  * CS@USC newsletter, "Job/Research Opportunities" category (RSS): paid research assistant, student worker and
    developer roles posted by labs (ISI, ICT, Keck, Marshall, CARC, ...) and by companies recruiting at USC.
  * ISI's position board for USC MS students (studentjobs.isi.edu/ms-students/): directed-research and paid
    student-worker positions, listed in the application form's drop-down.

USC staff roles (CARC, ISI, ICT, ITS, Keck, labs) are on USC's Workday and come through the "University of Southern
California" entry with its own title rules (companies.yaml). These postings are student / research roles, so they
are marked as grad roles (grad_hint) and skip the full-time-only filters through the company rules
(allow_part_time). Announcements that aren't positions (programs, trainings, degrees, ambassador calls) are dropped.

config: {name: "USC CS newsletter", ats: usc, feed: newsletter}  or  {name: "USC ISI student positions", ats: usc, feed: isi}
"""
from __future__ import annotations

import html
import re
import time
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

import requests

from ..models import Job
from ..text import html_to_text

NEWSLETTER = "https://www.cs.usc.edu/newsletter-category/job-research-opportunities/feed/"
ISI_BOARD = "https://studentjobs.isi.edu/ms-students/"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
                         "Chrome/126.0 Safari/537.36",
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"

# A newsletter item is a position when it says so; programs, trainings, degree ads and calls for ambassadors are not.
POSITION = re.compile(r"\b(position|positions|opening|openings|research assistant|\bra\b|student worker|developer|"
                      r"engineer|interns?|internships?|job|hiring|paid|research opportunit\w*|researchers?)\b", re.I)
NOT_A_JOB = re.compile(r"\b(master of|degree program|webinar|info(rmation)? session|workshop|training program\w*|"
                       r"bootcamp|ambassador|scholarship|fellowship application|conference|hackathon|competition|"
                       r"residency|course|class|seminar|survey|study participants?)\b", re.I)
LEVEL = re.compile(r"^\s*\[([^\]]+)\]\s*")


def _newsletter(company: dict) -> list:
    r = requests.get(company.get("url", NEWSLETTER), headers=HEADERS, timeout=30)
    r.raise_for_status()
    jobs = []
    for it in ET.fromstring(r.content).iter("item"):
        raw = html.unescape(it.findtext("title") or "").strip()
        level = (LEVEL.match(raw).group(1) if LEVEL.match(raw) else "").upper()
        title = LEVEL.sub("", raw).strip()
        if not POSITION.search(title) or NOT_A_JOB.search(title):
            continue
        if level and "UG" in level and not re.search(r"MS|PHD|GRAD|ALL", level):
            continue                                  # undergraduate-only postings
        try:
            posted = parsedate_to_datetime(it.findtext("pubDate")).timestamp()
        except Exception:
            posted = None
        desc = html_to_text(it.findtext(CONTENT) or it.findtext("description") or "")
        link = it.findtext("link") or ""
        jobs.append(Job(source="usc", company=company["name"],
                        title=f"{title} [{level}]" if level else title, url=link,
                        native_id=link.rstrip("/").split("/")[-1], locations=["Los Angeles, CA"],
                        description=desc, posted_at=posted, grad_hint=True))
    return jobs


_BUNDLE: list = []


def _ca_bundle() -> str:
    """certifi's roots plus SSL.com's "TLS Issuing RSA CA R1" intermediate (longspur/certs/), which
    studentjobs.isi.edu leaves out of the chain it serves. Verification stays on."""
    if not _BUNDLE:
        import tempfile
        from pathlib import Path
        import certifi
        extra = Path(__file__).resolve().parent.parent / "certs" / "sslcom-tls-issuing-rsa-r1.pem"
        f = tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False)
        f.write(Path(certifi.where()).read_text() + "\n" + extra.read_text())
        f.close()
        _BUNDLE.append(f.name)
    return _BUNDLE[0]


def _get_isi(url: str):
    try:
        return requests.get(url, headers=HEADERS, timeout=30)
    except requests.exceptions.SSLError:
        return requests.get(url, headers=HEADERS, timeout=30, verify=_ca_bundle())


def _isi(company: dict) -> list:
    r = _get_isi(company.get("url", ISI_BOARD))
    r.raise_for_status()
    jobs = []
    for value, label in re.findall(r'<option[^>]*value="([^"]*)"[^>]*>([^<]+)</option>', r.text):
        label = html.unescape(label).strip()
        m = re.match(r"^(\d{3,6})\s*[-–]\s*(.+)$", label)
        if not m:                                      # form fields (semesters, years) aren't positions
            continue
        jobs.append(Job(source="usc", company=company["name"], title=m.group(2).strip(), url=ISI_BOARD,
                        native_id=m.group(1), locations=["Marina del Rey, CA"],
                        description=f"USC Information Sciences Institute position {m.group(1)} for USC MS students "
                                    f"(directed research or paid student worker): {m.group(2).strip()}. "
                                    "Apply through the ISI MS-student application form.",
                        posted_at=None, grad_hint=True))
    return jobs


def fetch(company: dict, ctx) -> list:
    return _isi(company) if company.get("feed") == "isi" else _newsletter(company)
