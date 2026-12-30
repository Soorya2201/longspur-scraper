"""README.md renderer: Simplify-style HTML tables, split into priority sections."""
from __future__ import annotations

import html
import re
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from typing import Dict, List

from . import locations as _loc

SECTIONS = [
    ("masters", "🎓 Master's / Graduate Entry-Level", "New-grad, university or entry-level roles whose posting mentions a Master's degree. These come first."),
    ("grad", "🌱 New Grad & Entry-Level", "Roles labelled new grad / university / early career / entry level / Engineer I, or listed on Simplify's new-grad board."),
    ("no_yoe", "🆓 No Experience Required (0–1 YOE)", "Not labelled new grad, but the posting asks for no years of experience, or at most 1."),
    ("intern", "💼 Internships", "Internships that don't require going back to school afterwards: a summer 2027 internship after the May 2027 graduation can turn into a full-time offer."),
]
TIER_COLOR = {"top": "brightgreen", "good": "yellow"}
DEFAULT_FAANG = ["Meta", "Apple", "Amazon", "Netflix", "Google", "Microsoft", "NVIDIA", "OpenAI", "Anthropic"]


# A quote copied out of a posting can hold a pasted image ("data:image/png;base64,...") or a long URL: one
# unbreakable word that GitHub can't wrap, so it stretched that whole day's table to twice the width of the rest.
_DATA_URI = re.compile(r"\[?data:[\w/+.-]*;base64,[A-Za-z0-9+/=]*\]?(?:\([^)]*\))?")
_LONG_WORD = re.compile(r"\S{%d,}" % 36)


def _quote(text: str, limit: int = 140) -> str:
    """A short, wrappable quote for a table cell: images dropped, any word over 35 characters cut."""
    text = _DATA_URI.sub("[image]", text or "")
    text = _LONG_WORD.sub(lambda m: m.group(0)[:34] + "…", text)
    return html.escape(" ".join(text.split())[:limit])


def _norm(name: str) -> str:
    return "".join(ch for ch in (name or "").lower() if ch.isalnum())


PIN = {"bay": "📍 ", "ca": "🌴 ", "tx": "🤠 ", "us_pay": "💵 ", "us_grad": "🗽 "}


def is_faang(company: str, profile: dict) -> bool:
    """FAANG+ check by name prefix, so "Amazon Web Services" and "Google DeepMind" count."""
    c = _norm(company)
    return any(c.startswith(_norm(f)) for f in profile.get("faang", DEFAULT_FAANG))


def is_blocked(company: str, profile: dict) -> bool:
    """Companies you never want to see (profile.yaml `exclude_companies`), matched by name prefix."""
    c = _norm(company)
    return any(c.startswith(_norm(b)) for b in profile.get("exclude_companies", []))


def posted_ts(j) -> float:
    return j.get("posted_at") or j["first_seen"]


def age_days(j) -> int:
    return max(0, int((time.time() - posted_ts(j)) // 86400))


def sort_key(j, profile):
    """Newest first (by whole days); within the same day: 🔥 FAANG+, then 🎯 priority, then match score, with
    🛑 roles (won't sponsor / US citizens only) after every role you can apply to."""
    blocked = (auth_flag(j) or ("",))[0] == "block"
    return (age_days(j), blocked, not is_faang(j["company"], profile), not j.get("priority"), -rank_score(j, profile), -posted_ts(j))


def rank_score(j, profile) -> int:
    """The score used for ordering and tiers. A ❓ job (no description, so its real match is unknown) ranks as
    a top match so it is seen, not buried under a title-only score."""
    if j.get("score_unknown"):
        return int(profile.get("scoring", {}).get("top_threshold", 70))
    return j["score"]


def tier(score: int, profile: dict) -> str:
    sc = profile.get("scoring", {})
    if score >= sc.get("top_threshold", 70):
        return "top"
    if score >= sc.get("good_threshold", 55):
        return "good"
    return "ok"


def _age(ts) -> str:
    if not ts:
        return "—"
    secs = max(0, time.time() - ts)
    if secs < 86400:
        hours = int(secs // 3600)
        return "<1h" if hours == 0 else f"{hours}h"
    days = int(secs // 86400)
    return f"{days // 30}mo" if days >= 30 else f"{days}d"





def _score_badge(j, profile) -> str:
    if j.get("score_unknown"):
        return ('❓ <img src="https://img.shields.io/badge/match-unknown-lightgrey?style=flat-square" '
                'alt="match unknown (no description)" height="16">')
    t = tier(j["score"], profile)
    if t in TIER_COLOR:
        dot = "🟢" if t == "top" else "🟡"
        return (f'{dot} <img src="https://img.shields.io/badge/match-{j["score"]}-{TIER_COLOR[t]}?style=flat-square" '
                f'alt="match {j["score"]}" height="16">')
    return f'⚪ match {j["score"]}'


def _yoe_cell(j) -> str:
    y = j.get("yoe_min")
    if y is None:
        return "not stated"
    if y == 0:
        return "0 ✅"
    return f"{y:g}+" if y >= 2 else f"{y:g}"


BUCKET_TAG = {"masters": "🎓 Master's/grad", "grad": "🌱 New grad", "no_yoe": "🆓 No YOE", "intern": "💼 Internship"}


AUTH_LABEL = {"no visa sponsorship": "no visa sponsorship", "requires US citizenship": "US citizenship required",
              "requires security clearance (US citizens only)": "security clearance required (US citizens only)"}


def auth_flag(j):
    """🛑 ("block", reason, evidence) / ❗ ("mention", ...) from the scan (workauth.screen); older records fall back
    to Simplify's sponsorship field."""
    a = j.get("auth")
    if a:
        return tuple(a)
    if j.get("sponsorship") == "Does Not Offer Sponsorship":
        return ("block", "no visa sponsorship", "Simplify: Does Not Offer Sponsorship")
    if j.get("sponsorship") == "U.S. Citizenship is Required":
        return ("block", "requires US citizenship", "Simplify: U.S. Citizenship is Required")
    return None


def _row(j, profile, show_bucket=False) -> str:
    esc = html.escape
    title = esc(j["title"])
    if tier(rank_score(j, profile), profile) == "top":
        title = f"<b>{title}</b>"
    if show_bucket:
        title = f"<sub>{BUCKET_TAG.get(j['bucket'], '')}</sub><br>{title}"
    marks = []
    if time.time() - j["first_seen"] < 86400:
        marks.append("🆕")
    if j.get("priority"):
        marks.append("🎯")
    if j.get("masters"):
        marks.append("🎓")
    if j.get("via_simplify"):
        marks.append("🔁")
    if (j.get("origin") or "").startswith("sweep:"):
        marks.append("🔭")
    auth = auth_flag(j)
    if auth:
        marks.append("🛑" if auth[0] == "block" else "❗")
    notes = "".join(f"<br><sub>⚠️ {_quote(w)}</sub>" for w in j.get("warnings", []))
    if auth:
        label = AUTH_LABEL.get(auth[1], auth[1]).upper() if auth[0] == "block" else "mentions sponsorship / citizenship"
        notes = (f"<br><sub>{'🛑' if auth[0] == 'block' else '❗'} <b>{esc(label)}</b>: "
                 f"“{_quote(auth[2])}”</sub>") + notes
    # Matched skills stay in data/jobs.json (and the builder job files); they're not shown in the tables.
    locs = j.get("locations") or ["—"]
    pin = "🌇 " if j.get("loc_tier") == "ca" and _loc.is_la(locs) else PIN.get(j.get("loc_tier"), "🌐 ")
    loc_txt = esc(locs[0][:60]) + (f" <sub>+{len(locs) - 1}</sub>" if len(locs) > 1 else "")
    company = ("🔥 " if is_faang(j["company"], profile) else "") + f"<b>{esc(j['company'])}</b>"
    # <small> is the closest GitHub allows to "one point smaller" (inline font sizes are stripped).
    return (
        "<tr>"
        f"<td><small>{company}</small></td>"
        f"<td><small>{_score_badge(j, profile)}<br>{title} {' '.join(marks)}{notes}</small></td>"
        f"<td><small>{pin}{loc_txt}</small></td>"
        f"<td align=\"center\"><small>{_yoe_cell(j)}</small></td>"
        f"<td align=\"center\"><small>{_age(posted_ts(j))}</small></td>"
        f"<td align=\"center\"><small><a href=\"{esc(j['url'])}\"><b>Apply</b></a></small></td>"
        "</tr>"
    )


def _table(rows: List[dict], profile, show_bucket=False) -> str:
    head = ("<table>\n<thead><tr><th><small>Company</small></th><th><small>Role · match</small></th>"
            "<th><small>Location</small></th><th><small>YOE</small></th><th><small>Age</small></th>"
            "<th><small>Link</small></th></tr></thead>\n<tbody>\n")
    return head + "\n".join(_row(j, profile, show_bucket) for j in rows) + "\n</tbody>\n</table>\n"


ATS_NAME = {"workday": "Workday", "greenhouse": "Greenhouse", "ashby": "Ashby", "lever": "Lever", "oracle": "Oracle Cloud",
            "smartrecruiters": "SmartRecruiters", "icims": "iCIMS", "phenom": "Phenom", "eightfold": "Eightfold",
            "successfactors": "SuccessFactors", "jsonld": "Company site (schema.org)", "jibe": "Jibe", "taleo": "Taleo",
            "avature": "Avature", "workable": "Workable", "rippling": "Rippling", "bamboohr": "BambooHR", "jobvite": "Jobvite",
            "teamtailor": "Teamtailor", "gem": "Gem", "firecrawl": "Company site (Firecrawl)", "google": "Google (own site)",
            "apple": "Apple (own site)", "amazon": "Amazon (own site)", "microsoft": "Microsoft (own site)",
            "tiktok": "TikTok (own site)", "ibm": "IBM (own site)", "pcsx": "Eightfold PCS (Qualcomm, Lam)", "atlassian": "Atlassian (own site)"}
FEEDS = {"simplify", "speedrun", "sweep", "yc"}


def _is_usc(company: str) -> bool:
    c = (company or "").lower()
    return c.startswith("university of southern california") or c.startswith("usc ") or c == "usc"


def stats_section(profile: dict, meta: dict) -> str:
    """📊 What Longspur scans, how, and what it keeps. Rebuilt from config + this scan's numbers on every run."""
    src = [s for s in meta.get("sources", []) if s.get("ats") not in FEEDS]
    st = meta.get("stats", {}) or {}
    by_ats = {}
    for s in src:
        a = by_ats.setdefault(s["ats"], [0, 0, 0])
        a[0] += 1; a[1] += bool(s.get("ok")); a[2] += int(s.get("count") or 0)
    loc = profile.get("locations", {}) or {}
    hp, ng = loc.get("us_high_pay") or {}, loc.get("us_new_grad") or {}
    lim = profile.get("limits", {}) or {}
    fams = ", ".join(k.replace("ai_ml", "AI/ML").replace("_", " ").title() if k != "ai_ml" else "AI/ML"
                     for k in (profile.get("roles", {}).get("families") or {}))
    sweep_ats = st.get("sweep_ats") or {}
    out = ["## 📊 What Longspur scans and what it looks for\n\n",
           "_Rebuilt by every scan from `config/companies.yaml`, `config/profile.yaml` and the scan's own numbers._\n\n",
           "### How many companies, and how\n\n",
           f"**{len(src)} companies** are crawled directly on their own careers site every 2 hours "
           f"(**{sum(1 for s in src if s.get('ok'))}** responded on the last scan, "
           f"{sum(1 for s in src if s.get('priority'))} of them 🎯 priority). On top of that:\n\n",
           f"- 🔭 **Board sweep:** {st.get('sweep_boards', 0)} more job boards of companies not in the list "
           f"({', '.join(f'{v} {k.title()}' for k, v in sorted(sweep_ats.items()))}); {st.get('sweep_ok', 0)} answered this scan, {st.get('sweep_waiting', 0)} were read in the last few hours, "
           f"{st.get('sweep_kept', 0)} roles kept that no other source had.\n",
           "- 🔁 **SimplifyJobs New-Grad feed:** catches new-grad roles at companies we don't crawl.\n",
           "- **a16z speedrun talent network:** startup roles, refreshed daily.\n",
           "- **Y Combinator startups:** US / remote YC companies marked as hiring; those with their own Ashby / Greenhouse board are in the sweep, the rest are read on YC every 2-3 days.\n\n",
           "| How we read it | Companies | Responded | Roles in scope (last scan) |\n|---|---:|---:|---:|\n"]
    for ats, (n, ok, cnt) in sorted(by_ats.items(), key=lambda x: -x[1][0]):
        out.append(f"| {ATS_NAME.get(ats, ats)} | {n} | {ok} | {cnt} |\n")
    out.append(f"| **Total** | **{len(src)}** | **{sum(v[1] for v in by_ats.values())}** | "
               f"**{sum(v[2] for v in by_ats.values())}** |\n\n")
    out += ["### What counts as a target\n\n",
            f"- **Role:** title matches one of {fams}; sales, solutions, support, recruiting, PM, design, "
            "hardware-ops and similar titles are excluded.\n",
            "- **Level:** 🎓 new-grad / university roles that mention a Master's, 🌱 any new-grad / early-career / "
            "entry-level / Engineer I role, or 🆓 a posting that asks for 0–1 years. Anything requiring 2+ years "
            "(and not labelled new grad) is dropped, and so are senior-leaning descriptions.\n",
            "- **Where:** 📍 Bay Area and 🌇 Los Angeles area always"
            + (", 🌴 the rest of California" if loc.get("include_rest_of_california", True) else "")
            + (", 🤠 Texas" if loc.get("include_texas") else "")
            + (", 🌐 remote (US)" if loc.get("include_remote_us") else "")
            + (f"; 💵 anywhere in the US if it pays ${int(hp.get('min_salary', 100000)) // 1000}k+ (or is FAANG+)"
               if hp.get("enabled") else "")
            + ("; 🗽 anywhere in the US if the posting says it is for new grads" if ng.get("enabled") else "")
            + ". Nothing outside the US.\n",
            ("- **Work authorization (F-1 / OPT):** roles that say they won't sponsor a visa, or require US "
             "citizenship, a green card, US-person status (ITAR / EAR) or a security clearance, are hidden, for new "
             "and already-listed jobs. Every posting is judged on its own text: IBM's feed only sends a teaser, so "
             "each IBM role's full posting is read and checked individually. ❗ marks a posting that mentions "
             "sponsorship or citizenship without a clear no, or whose full text hasn't been read yet: read it "
             "before applying.\n" if (profile.get("work_authorization") or {}).get(
                "exclude_restricted", True) else
             "- **Work authorization (F-1 / OPT):** 🛑 marks a role whose posting says it won't sponsor a visa, needs US "
             "citizenship / a green card / US-person status, or a security clearance, with the sentence quoted under the "
             "title (or, for IBM, whose feed only sends a teaser, the company's known policy). ❗ marks a posting that "
             "mentions sponsorship, citizenship or export control without a clear no: read it before applying. "
             "🛑 roles are not sent to the resume builder.\n"),
            f"- **Not shown:** {', '.join(profile.get('exclude_companies') or []) or 'none'} (excluded companies); "
            f"postings older than {lim.get('max_age_days', 120)} days. The README tables show the last "
            f"{lim.get('readme_max_age_days', 10)} days; [lists/](lists/) has every open role.\n",
            "- **Match score:** every kept role is scored against your resume (skills, title, location, level).\n\n"]
    if st:
        top = list((st.get("drops") or {}).items())[:6]
        out += ["### Last scan\n\n",
                f"**{st.get('in_scope', 0)}** postings had a matching title and location → **{st.get('kept', 0)}** kept. "
                "Most common reasons a role was dropped: "
                + " · ".join(f"{k} ({v})" for k, v in top) + ".\n\n"]
    return "".join(out)


def render(jobs: Dict[str, dict], profile: dict, meta: dict) -> str:
    hide = (profile.get("work_authorization") or {}).get("exclude_restricted", True)
    # last guard: with exclude_restricted, a 🛑 role never reaches the README or lists/
    open_jobs = [j for j in jobs.values() if j.get("status") == "open"
                 and not (hide and (auth_flag(j) or ("",))[0] == "block")]
    max_age = int(profile.get("limits", {}).get("readme_max_age_days", 10))
    fresh = [j for j in open_jobs if age_days(j) <= max_age]
    by_bucket = {k: [] for k, _, _ in SECTIONS}
    all_bucket = {k: [] for k, _, _ in SECTIONS}
    for j in open_jobs:
        all_bucket.setdefault(j["bucket"], []).append(j)
        if age_days(j) <= max_age:
            by_bucket.setdefault(j["bucket"], []).append(j)
    for rows in list(by_bucket.values()) + list(all_bucket.values()):
        rows.sort(key=lambda j: sort_key(j, profile))

    sc = profile.get("scoring", {})
    picks = sorted([j for j in fresh if tier(rank_score(j, profile), profile) != "ok"],
                   key=lambda j: (-(rank_score(j, profile) + (5 if j.get("priority") else 0)), age_days(j)))[: sc.get("priority_picks", 25)]
    new24 = sum(1 for j in open_jobs if time.time() - j["first_seen"] < 86400)
    cap = profile.get("limits", {}).get("readme_rows_per_section", 400)
    updated = datetime.fromtimestamp(meta["data_changed_at"], tz=timezone.utc).strftime("%b %d, %Y %H:%M UTC")

    overflow = {}
    out = []
    out.append("# 🐦 Soorya's Longspur\n")
    out.append("Personal job radar for **new-grad, Master's-graduate and no-experience** roles in **California "
               "(especially the Bay Area) and Texas**, plus any US role paying $100k+ (all FAANG+ US roles) and any US role whose posting says it is for new grads. The crawlers check company career sites directly, plus the "
               "[SimplifyJobs](https://github.com/SimplifyJobs/New-Grad-Positions) feed, every 2 hours.\n")
    out.append("[![scan](../../actions/workflows/scan.yml/badge.svg)](../../actions/workflows/scan.yml)\n")
    out.append(f"**{len(fresh)} roles posted in the last {max_age} days** · 🎓 {len(by_bucket['masters'])} Master's/grad · "
               f"🌱 {len(by_bucket['grad'])} new grad · 🆓 {len(by_bucket['no_yoe'])} no-YOE · "
               f"💼 {len(by_bucket['intern'])} internships · "
               f"🆕 {new24} first seen in the last 24h · last change {updated}\n")
    out.append(f"Sorted newest first; on the same day 🔥 FAANG+ come first, then 🎯 priority companies. "
               f"Older roles ({len(open_jobs) - len(fresh)} still open) are kept out of this page: see "
               f"[lists/](lists/) for every open role and [data/all_jobs.csv](data/all_jobs.csv) for everything "
               f"ever found, plus [data/companies.csv](data/companies.csv) for every company sourced.\n")
    if meta.get("resume"):
        out.append(f"> Match scores are computed against **`resume/{meta['resume']}`**.\n")
    else:
        out.append("> ⚠️ **No resume found yet.** Scores use the fallback skill list in `config/profile.yaml`. "
                   "Put your master CV in `resume/` (PDF, DOCX, MD or TXT) to get real match scores.\n")
    out.append("**Legend:** 🔥 FAANG+ · 🎯 priority company · 🟢 top match · 🟡 good match · ⚪ other · ❓ match unknown: the posting couldn't be read, so it isn't scored low; it ranks with the top matches, open it and judge · 🆕 first seen in the last 24h · 🎓 Master's degree mentioned · "
               "📍 Bay Area · 🌇 Los Angeles area · 🌴 rest of California · 🤠 Texas · 🌐 remote (US) · 💵 elsewhere in the US, pays $100k+ · 🗽 elsewhere in the US, posting says new grad · 🔁 also on Simplify · 🔭 found by the board sweep (company not in your list) · ❗ mentions sponsorship or citizenship, check it (the sentence is under the title) · "
               "⚠️ check the posting\n")
    out.append("🎓 **USC roles** (research labs, CARC, ISI, CS newsletter): [jump to the USC section]"
               "(#-usc-research-labs-carc-isi--student-roles).\n")
    out.append("📊 **How many companies we scan, how, and what counts as a target:** "
               "[see the stats section](#-what-longspur-scans-and-what-it-looks-for).\n")

    # One table per posting day (your local time zone), today first; newest posting first within a day.
    tz = ZoneInfo(profile.get("timezone", "America/Los_Angeles"))
    today = datetime.now(tz).date()
    by_date = {}
    for j in fresh:
        by_date.setdefault(datetime.fromtimestamp(posted_ts(j), tz).date(), []).append(j)
    out.append(f"## 🗂️ New Openings by Day ({len(fresh)})\n\nEvery role from every section posted in the last {max_age} days, "
               f"one table per day ({tz.key.replace('_', ' ')} time), today first. Today's table puts the most recently posted "
               "role on top (same time: 🔥 FAANG+, then 🎯 priority, then match). Yesterday and earlier are sorted by "
               "best match to your resume first. The section is shown above each title.\n")
    if not by_date:
        out.append(f"_Nothing new in the last {max_age} days._\n")
    day_cap = int(profile.get("limits", {}).get("readme_rows_per_day", 150))
    for day in sorted(by_date, reverse=True):
        if day == today:  # newest first
            rows = sorted(by_date[day], key=lambda j: (-posted_ts(j), not is_faang(j["company"], profile),
                                                        not j.get("priority"), -rank_score(j, profile)))
        else:  # best match first
            rows = sorted(by_date[day], key=lambda j: (-rank_score(j, profile), not is_faang(j["company"], profile),
                                                        not j.get("priority"), -posted_ts(j)))
        label = "Today" if day == today else ("Yesterday" if day == today - timedelta(days=1) else day.strftime("%A"))
        out.append(f"### 📅 {label} · {day.strftime('%d-%m-%Y')} ({len(rows)})\n")
        out.append(_table(rows[:day_cap], profile, show_bucket=True))
        if len(rows) > day_cap:
            out.append(f"\n_Showing the top {day_cap} of {len(rows)}; the rest are in [lists/](lists/)._\n")

    out.append(f"## ⭐ Priority Picks\n\nThe {len(picks)} highest-scoring roles from the last {max_age} days.\n")
    out.append(_table(picks, profile) if picks else "_No green or yellow matches yet._\n")

    # 🌇 Los Angeles area: every open LA role, in one place (lists/LA.md keeps all of them, any age).
    la_every = sorted((j for j in open_jobs if j.get("loc_tier") == "ca" and _loc.is_la(j.get("locations"))),
                      key=lambda j: -posted_ts(j))
    fresh_ids = {id(j) for j in fresh}
    la_fresh = [j for j in la_every if id(j) in fresh_ids]
    overflow["LA.md"] = (f"# 🌇 Los Angeles area: all {len(la_every)} open roles\n\nLA, Long Beach, Santa Monica, El Segundo, "
                         f"Culver City, Pasadena, Burbank and the rest of LA County. Newest first. "
                         f"[← back to README](../README.md)\n\n" + _table(la_every, profile, show_bucket=True))
    out.append(f"## 🌇 Los Angeles Area ({len(la_fresh)})\n\nRoles in LA, Long Beach, Santa Monica, El Segundo, Culver City, "
               f"Pasadena, Burbank and the rest of LA County from the last {max_age} days, newest first.\n")
    out.append(_table(la_fresh[:cap], profile, show_bucket=True) if la_fresh else f"_Nothing new in the last {max_age} days._\n")
    out.append(f"\n[All {len(la_every)} open LA-area roles, any age →](lists/LA.md) · "
               f"[every LA-area company we check →](data/la_companies.csv)\n")

    # 🎓 USC: staff roles in research labs / CARC / ISI / ICT / ITS, CS-newsletter lab positions, ISI student roles.
    usc_every = sorted((j for j in open_jobs if _is_usc(j.get("company", ""))), key=lambda j: -posted_ts(j))
    overflow["USC.md"] = (f"# 🎓 USC: all {len(usc_every)} open roles\n\nUSC staff software / research roles (CARC, ISI, ICT, "
                          "ITS, Keck, labs) from USC's careers site, lab positions from the CS@USC newsletter, and ISI's "
                          "MS-student positions. Newest first. [← back to README](../README.md)\n\n"
                          + _table(usc_every, profile, show_bucket=True))
    out.append(f"## 🎓 USC: research labs, CARC, ISI & student roles ({len(usc_every)})\n\nEvery open USC role we track, "
               "any age: USC staff software / research positions (USC careers site), lab and research-assistant "
               "positions from the [CS@USC newsletter](https://www.cs.usc.edu/newsletter-category/job-research-opportunities/), "
               "and [ISI's MS-student positions](https://studentjobs.isi.edu/ms-students/). Newest first.\n")
    out.append(_table(usc_every[:cap], profile, show_bucket=True) if usc_every else "_No open USC roles right now._\n")
    out.append("\n[All USC roles →](lists/USC.md)\n")

    for key, heading, blurb in SECTIONS:
        rows = by_bucket.get(key, [])
        every = all_bucket.get(key, [])
        fname = f"{key.upper()}.md"
        overflow[fname] = (f"# {heading}: all {len(every)} open roles\n\n{blurb}\n\nEvery open role of any age, newest first. "
                           f"[← back to README](../README.md)\n\n" + _table(every, profile))
        out.append(f"## {heading} ({len(rows)})\n\n{blurb}\n")
        if not rows:
            out.append(f"_Nothing new in the last {max_age} days._ [All {len(every)} open →](lists/{fname})\n")
            continue
        out.append(_table(rows[:cap], profile))
        out.append(f"\n[All {len(every)} open roles in this section, any age →](lists/{fname})\n")

    out.append(stats_section(profile, meta))
    out.append("## 🛰️ Coverage\n")
    out.append("Scraper self-check (recall vs Simplify, companies we don't crawl yet, failing sources): "
               "[docs/COVERAGE.md](docs/COVERAGE.md).\n")
    pri = [s for s in meta["sources"] if s.get("priority")]
    pri_ok = sum(1 for s in pri if s["ok"])
    out.append(f"🎯 **{pri_ok}/{len(pri)} priority sources** and **{sum(1 for s in meta['sources'] if s['ok'])}/"
               f"{len(meta['sources'])} sources overall** scanned cleanly. Full list: "
               "[data/companies_of_interest.txt](data/companies_of_interest.txt).\n")
    out.append("<details><summary>Sources checked on the last scan</summary>\n\n| Source | Type | In scope | Status |\n|---|---|---:|---|\n")
    for s in sorted(meta["sources"], key=lambda s: (not s.get("priority"), s["name"].lower())):
        status = "✅" if s["ok"] else f"❌ {html.escape(s.get('error', ''))[:80]}"
        name = ("🎯 " if s.get("priority") else "") + html.escape(s["name"])
        out.append(f"| {name} | {s['ats']} | {s['count']} | {status} |\n")
    out.append("\n</details>\n\n")
    out.append("_How it works: [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) · Add companies in `config/companies.yaml` · "
               "Tune filters in `config/profile.yaml` · Tailored resumes: [builder/](builder/)_\n")
    return "\n".join(out), overflow
