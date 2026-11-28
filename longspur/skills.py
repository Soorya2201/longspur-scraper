"""Skill-demand ledger: what every new-grad posting asks for, kept permanently for the weekly report.

Every scan appends one row per posting it hasn't recorded yet to data/skills/postings.csv:

  pool = kept    roles that reach the README (CA / TX entry-level)
         market  entry-level roles anywhere else in the US. Only Greenhouse, Lever and Ashby boards,
                 because those return every posting's full description for free.

Skills come from the rule dictionary in config/skills.yaml (no AI, same result every run). Each
skill a posting mentions is filed under the part of the description it appeared in:
required (minimum / basic qualifications), preferred (nice to have, bonus) or mentioned (the
responsibilities and the rest). Benefits, EEO, pay and legal sections are skipped.

Every description is stored in the repo under data/skills/descriptions/<YYYY-MM>/ (one gzip file per
scan, never rewritten, so git history stays small). When config/skills.yaml changes, the next scan
re-extracts every stored posting and trends stay comparable.

    python -m longspur.skills --check "AI agents"   # sample matches for one skill, to tune its regex
    python -m longspur.skills --rebuild             # re-extract every row from the archive now
"""
from __future__ import annotations

import argparse
import csv
import glob
import gzip
import hashlib
import json
import logging
import random
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from zoneinfo import ZoneInfo

import yaml

ROOT = Path(__file__).resolve().parent.parent
SKILLS_YAML = ROOT / "config" / "skills.yaml"
LEDGER_DIR = ROOT / "data" / "skills"
ARCHIVE = ROOT / "data" / "skills" / "descriptions"   # in git: one file per scan, written once
OLD_ARCHIVE = ROOT / "data" / "cache" / "jd"           # earlier Actions-cache location, read for migration
PT = ZoneInfo("America/Los_Angeles")
log = logging.getLogger("longspur.skills")

FIELDS = ["key", "pool", "source", "company", "title", "family", "bucket", "loc_tier", "state", "company_tier",
          "company_size", "salary_min", "salary_max", "posted", "first_seen", "week", "words",
          "required", "preferred", "mentioned"]

# ---------------------------------------------------------------- dictionary


def load_dictionary(path: Path = SKILLS_YAML):
    """[(category, skill, compiled regex)] and a hash of the file, so dictionary edits trigger a recount."""
    raw = path.read_text(encoding="utf-8")
    out = []
    for cat, skills in yaml.safe_load(raw).items():
        for name, rx in (skills or {}).items():
            out.append((cat, str(name), re.compile(rx, re.I | re.M)))
    return out, hashlib.sha1(raw.encode()).hexdigest()[:12]


def categories(path: Path = SKILLS_YAML) -> Dict[str, str]:
    return {skill: cat for cat, skill, _ in load_dictionary(path)[0]}


# ---------------------------------------------------------------- sections

_LEAD = r"^[\s#*•\-–—>|]*(?:[^\w\s]{1,3}\s*)?"
SKIP_H = re.compile(_LEAD + r"(benefits|perks|what we offer|total rewards|compensation|pay (range|transparency)|"
                    r"(annual |us |base )?salary|equal (employment )?opportunit|eeo\b|accommodation|requesting an accommodation|"
                    r"data privacy|privacy|protecting yourself|recruitment scams|e-verify|fair chance|disclaimer|"
                    r"other employment statements|additional information|legal|logistics|applying|how to apply|"
                    r"interested in this role|similar open roles|learn more|our values|what we believe|life at|"
                    r"why (join|work)|come work with us|perks and benefits)", re.I)
PREF_H = re.compile(_LEAD + r"(preferred|nice[- ]to[- ]haves?|bonus( points)?|pluses|extra credit|desired|ideally|"
                    r"it'?s a plus|we'?d love|even better|ways to stand out|stand out|you might also have|"
                    r"additional qualifications|good to have|plus(es)?:?$)", re.I)
REQ_H = re.compile(_LEAD + r"(minimum|basic|required|requirements|must[- ]haves?|(key |required |your )?qualifications|"
                   r"what you('ll| will)? (need|bring)|what we need to see|who you are|about you|you have|you are|"
                   r"you bring|you might thrive|you may be a fit|what we('re| are) looking for|skills|"
                   r"the ideal candidate|education|experience|itar requirements|additional requirements)", re.I)
RESP_H = re.compile(_LEAD + r"(responsibilities|key (job )?responsibilities|what you('ll| will) do|the role|about the role|"
                    r"role overview|in this role|your impact|day[- ]to[- ]day|a day in the life|the work|the opportunity|"
                    r"job (description|summary|details)|description|overview|general summary|about the (team|job)|"
                    r"you will|at [\w .]+, you will)", re.I)
PREF_INLINE = re.compile(r"\b(preferred|a plus|is a plus|nice to have|bonus|ideally|desirable|advantageous)\b", re.I)


def _is_header(line: str) -> bool:
    s = line.strip()
    return 2 < len(s) <= 70 and not s.endswith(".") and (s.endswith(":") or len(s.split()) <= 8)


def sections(text: str):
    """Yield (section, line); section is req | pref | resp | other. Skipped sections yield nothing."""
    sec = "other"
    for line in (text or "").splitlines():
        if _is_header(line):
            for name, rx in (("skip", SKIP_H), ("pref", PREF_H), ("req", REQ_H), ("resp", RESP_H)):
                if rx.match(line.strip()):
                    sec = name
                    break
            else:
                if line.strip().lower().startswith("about "):  # "About Acme": company blurb
                    sec = "other"
        if sec == "skip":
            continue
        yield sec, line


RANK = {"R": 3, "P": 2, "M": 1}


def extract(text: str, dictionary) -> Dict[str, str]:
    """{skill: 'R' | 'P' | 'M'}: required, preferred or only mentioned."""
    found: Dict[str, str] = {}
    blocks: Dict[str, List[str]] = {"R": [], "P": [], "M": []}
    for sec, line in sections(text):
        if sec == "pref" or (sec in ("req", "resp", "other") and PREF_INLINE.search(line)):
            blocks["P"].append(line)
        elif sec == "req":
            blocks["R"].append(line)
        else:
            blocks["M"].append(line)
    for status in ("R", "P", "M"):
        chunk = "\n".join(blocks[status])
        if not chunk:
            continue
        for _cat, skill, rx in dictionary:
            if skill not in found and rx.search(chunk):
                found[skill] = status
    return found


# ---------------------------------------------------------------- role family, pay, place, week

FAMILIES = [
    ("Robotics / autonomy", r"robot|autonom|perception|\bcontrols?\b|\bslam\b|motion planning|\buav\b|drone|self[- ]driving"),
    ("ML / AI", r"machine learning|\bml\b|\bai\b|a\.i\.|\bllm|deep learning|\bnlp\b|computer vision|applied scientist|"
                r"research (engineer|scientist)|inference|genai|generative|foundation model|multimodal|speech|"
                r"recommend|ranking|\bsearch\b|model"),
    ("Embedded / hardware", r"embedded|firmware|hardware|\basic\b|\bfpga\b|silicon|\brtl\b|verification|validation|"
                            r"wireless|\brf\b|electrical|board|\bsoc\b|chip|gpu (architect|kernel)|camera|sensor"),
    ("Infra / cloud / SRE", r"infrastructure|\binfra\b|platform|devops|site reliability|\bsre\b|cloud|reliability|"
                            r"production engineer|kubernetes|build|release|developer productivity|tools"),
    ("Data", r"\bdata\b|analytics"),
    ("Security", r"security|cyber|trust (and|&) safety|privacy"),
    ("Frontend / mobile", r"front[- ]?end|\bios\b|android|mobile|\bweb\b|\bui\b|design engineer"),
    ("Systems / networking", r"systems? software|kernel|operating system|network|compiler|distributed|performance|"
                             r"storage|database|runtime|low[- ]level|systems engineer"),
    ("Quant / trading", r"quant|trading|trader"),
    ("Scientific / HPC", r"\bhpc\b|scientific|computational|imaging|seismic|geophys|research software"),
    ("Forward-deployed / solutions", r"forward[- ]deployed|deployment|implementation|customer|solutions"),
]
_FAMILIES = [(n, re.compile(rx, re.I)) for n, rx in FAMILIES]


def family(title: str) -> str:
    for name, rx in _FAMILIES:
        if rx.search(title or ""):
            return name
    return "Software (general / backend / full-stack)"


_MONEY = r"\$\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?\s?[kK]?)"
SALARY_RE = re.compile(_MONEY + r"\s*(?:USD|usd)?\s*(?:-|–|—|to)\s*(?:USD\s*)?" + _MONEY + r"(?:\s*(?:USD|usd))?"
                       r"(\s*(?:/|per|an|a)\s*(?:hour|hr))?", re.I)


def _amount(tok: str) -> float:
    t = tok.replace(",", "").replace(" ", "")
    return float(t[:-1]) * 1000 if t[-1:] in "kK" else float(t)


def parse_salary(salary: str, text: str) -> Tuple[Optional[int], Optional[int]]:
    """Annual base range in USD from the source's salary field, else the first range in the description."""
    for blob in (salary or "", text or ""):
        for m in SALARY_RE.finditer(blob):
            lo, hi = _amount(m.group(1)), _amount(m.group(2))
            if m.group(3) or hi < 400:  # hourly
                lo, hi = lo * 2080, hi * 2080
            if 40_000 <= lo <= hi <= 900_000:
                return int(lo), int(hi)
    return None, None


STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA", "colorado": "CO",
    "connecticut": "CT", "delaware": "DE", "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA", "washington dc": "DC",
    "district of columbia": "DC", "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
CITY_STATE = {
    "new york": "NY", "nyc": "NY", "brooklyn": "NY", "seattle": "WA", "bellevue": "WA", "redmond": "WA",
    "kirkland": "WA", "boston": "MA", "cambridge, ma": "MA", "chicago": "IL", "denver": "CO", "boulder": "CO",
    "atlanta": "GA", "pittsburgh": "PA", "philadelphia": "PA", "miami": "FL", "portland": "OR", "salt lake": "UT",
    "phoenix": "AZ", "raleigh": "NC", "durham": "NC", "ann arbor": "MI", "detroit": "MI", "minneapolis": "MN",
    "columbus": "OH", "washington, dc": "DC", "washington d.c": "DC", "arlington, va": "VA", "reston": "VA",
    "mclean": "VA", "baltimore": "MD", "nashville": "TN", "las vegas": "NV", "san diego": "CA", "los angeles": "CA",
}
_ABBR = re.compile(r"(?:,|\s-|\()\s*(" + "|".join(sorted(set(STATE_NAMES.values()))) + r")\b")


def us_state(locations: Iterable[str]) -> str:
    """Two-letter state of the first recognisable US location, 'Remote' for remote-US, '' if unknown."""
    from . import locations as loc
    remote = False
    for raw in locations or []:
        t = raw or ""
        low = t.lower()
        if loc.NON_US.search(low) and "united states" not in low:
            continue
        m = _ABBR.search(t)
        if m:
            return m.group(1)
        for name, ab in sorted(STATE_NAMES.items(), key=lambda kv: -len(kv[0])):
            if re.search(r"\b" + name + r"\b", low):
                return ab
        for city, ab in CITY_STATE.items():
            if city in low:
                return ab
        if loc.US_REMOTE.search(low):
            remote = True
    return "Remote" if remote else ""


def week_of(ts: Optional[float]) -> str:
    """Monday (Pacific) of the week a timestamp falls in, as YYYY-MM-DD."""
    if not ts:
        return ""
    d = datetime.fromtimestamp(ts, PT).date()
    return (d - timedelta(days=d.weekday())).isoformat()


def opened_at(posted: Optional[float], first_seen: Optional[float]) -> Optional[float]:
    """When a posting opened: the site's posting date, unless it is missing or after we first saw it."""
    if posted and (not first_seen or posted <= first_seen + 86400):
        return posted
    return first_seen or posted


# ---------------------------------------------------------------- ledger


class Ledger:
    def __init__(self, folder: Path = LEDGER_DIR):
        self.folder = folder
        self.path = folder / "postings.csv"
        self.meta_path = folder / "meta.json"
        self.rows: Dict[str, dict] = {}
        if self.path.exists():
            with open(self.path, newline="", encoding="utf-8") as fh:
                self.rows = {r["key"]: r for r in csv.DictReader(fh)}
        self.meta = json.loads(self.meta_path.read_text()) if self.meta_path.exists() else {}
        self.dirty = False

    def __contains__(self, key):
        return key in self.rows

    def add(self, row: dict):
        self.rows[row["key"]] = {f: row.get(f, "") for f in FIELDS}
        self.dirty = True

    def save(self):
        if not self.dirty:
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        rows = sorted(self.rows.values(), key=lambda r: (r["first_seen"], r["key"]))
        with open(self.path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, FIELDS)
            w.writeheader()
            w.writerows(rows)
        self.meta_path.write_text(json.dumps(self.meta, indent=1, sort_keys=True))


def _join(found: Dict[str, str], status: str) -> str:
    return ";".join(sorted(s for s, st in found.items() if st == status))


def _fmt_ts(ts) -> str:
    return datetime.fromtimestamp(ts, PT).strftime("%Y-%m-%d %H:%M") if ts else ""


def make_row(dictionary, *, key, pool, source, company, title, description, bucket, loc_tier, locations,
             company_tier, company_size, salary, posted, first_seen) -> dict:
    found = extract(description, dictionary)
    lo, hi = parse_salary(salary, description)
    return {
        "key": key, "pool": pool, "source": source, "company": company, "title": title, "family": family(title),
        "bucket": bucket or "", "loc_tier": loc_tier or "", "state": us_state(locations),
        "company_tier": company_tier, "company_size": company_size, "salary_min": lo or "", "salary_max": hi or "",
        "posted": _fmt_ts(posted), "first_seen": _fmt_ts(first_seen), "week": week_of(opened_at(posted, first_seen)),
        "words": len((description or "").split()),
        "required": _join(found, "R"), "preferred": _join(found, "P"), "mentioned": _join(found, "M"),
    }


def archive(items: List[Tuple[str, str]], name: Optional[str] = None):
    """Write (key, description) pairs to a new file: descriptions/<YYYY-MM>/<YYYY-MM-DD_HHMM>.jsonl.gz."""
    if not items:
        return
    now = datetime.now(PT)
    folder = ARCHIVE / f"{now:%Y-%m}"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name or now.strftime('%Y-%m-%d_%H%M%S')}.jsonl.gz"
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz:
        for key, text in items:
            gz.write((json.dumps({"k": key, "d": text}) + "\n").encode("utf-8"))


def archived() -> Dict[str, str]:
    out = {}
    files = sorted(glob.glob(str(OLD_ARCHIVE / "*.jsonl.gz"))) + sorted(glob.glob(str(ARCHIVE / "**" / "*.jsonl.gz"), recursive=True))
    for f in files:
        try:
            with gzip.open(f, "rt", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    out[rec["k"]] = rec["d"]
        except (OSError, EOFError) as exc:  # a scan killed mid-write leaves a truncated last member
            log.warning("archive %s: %s", f, exc)
    return out


def recount(ledger: Ledger, dictionary, texts: Dict[str, str]) -> int:
    """Re-extract skills for every row whose description is available (after a dictionary edit)."""
    n = 0
    for key, row in ledger.rows.items():
        text = texts.get(key)
        if not text:
            continue
        found = extract(text, dictionary)
        for status, col in (("R", "required"), ("P", "preferred"), ("M", "mentioned")):
            row[col] = _join(found, status)
        n += 1
    ledger.dirty = True
    return n


def _builder_texts() -> Dict[str, dict]:
    """Job files under builder/ (kept roles of the last 30+ days, full descriptions): the history seed."""
    out = {}
    for f in glob.glob(str(ROOT / "builder" / "**" / "jobs" / "*.json"), recursive=True):
        try:
            j = json.loads(Path(f).read_text())
        except (OSError, ValueError):
            continue
        if j.get("key") and j.get("job_description"):
            out[j["key"]] = j
    return out


def _cache_texts() -> Dict[str, str]:
    path = ROOT / "data" / "cache" / "descriptions.json.gz"
    if not path.exists():
        return {}
    with gzip.open(path, "rt") as fh:
        return {k: v.get("d", "") for k, v in json.load(fh).items() if isinstance(v, dict) and v.get("d")}


def _iso_ts(s) -> Optional[float]:
    if not s or s == "None":
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def bootstrap(ledger: Ledger, dictionary, db: dict, tier_of) -> int:
    """First run: seed the kept pool from the builder job files (they hold full descriptions back to
    early September) and archive those descriptions so later dictionary edits can recount them."""
    seeds = _builder_texts()
    cache = _cache_texts()
    added, arch = 0, []
    for key, j in seeds.items():
        rec = db.get(key, {})
        text = j["job_description"] or cache.get(key, "")
        ledger.add(make_row(
            dictionary, key=key, pool="kept", source=rec.get("origin") or "", company=j["company"], title=j["title"],
            description=text, bucket=j.get("section"), loc_tier=j.get("location_tier"),
            locations=rec.get("locations") or [], company_tier=tier_of(j["company"], rec.get("priority"), j.get("company_size")),
            company_size=j.get("company_size", ""), salary=j.get("salary", ""),
            posted=_iso_ts(j.get("posted_at")), first_seen=_iso_ts(j.get("first_seen"))))
        arch.append((key, text))
        added += 1
    archive(arch, name="seed")
    # History = the builder's dated folders (~30 days); a few stale postings carry much older dates.
    floor = week_of(time.time() - 45 * 86400)
    ledger.meta["kept_since"] = min((r["week"] for r in ledger.rows.values() if r["week"] >= floor), default="")
    ledger.meta["bootstrapped_at"] = _fmt_ts(time.time())
    return added


def record(kept_jobs: list, market_jobs: list, db: dict, tier_of, size_of, folder: Path = LEDGER_DIR) -> dict:
    """Called by every scan. kept_jobs / market_jobs: [(key, Job, origin, verdict, loc_tier)]."""
    dictionary, digest = load_dictionary()
    ledger = Ledger(folder)
    stats = {"new_kept": 0, "new_market": 0, "recounted": 0, "bootstrapped": 0}
    if not ledger.rows:
        stats["bootstrapped"] = bootstrap(ledger, dictionary, db, tier_of)
        ledger.meta["dictionary"] = digest
    elif not any(ARCHIVE.glob("**/*.jsonl.gz")):  # one-time move of the stored descriptions into the repo
        texts = _cache_texts()
        texts.update({k: j["job_description"] for k, j in _builder_texts().items()})
        texts.update(archived())
        archive([(k, texts[k]) for k in sorted(ledger.rows) if texts.get(k)], name="seed")
        stats["archived_seed"] = sum(1 for k in ledger.rows if texts.get(k))
    now = time.time()
    arch = []
    for pool, items in (("kept", kept_jobs), ("market", market_jobs)):
        for key, job, origin, verdict, tier_loc in items:
            if key in ledger:
                continue
            rec = db.get(key, {})
            size = size_of(origin, job.company)
            ledger.add(make_row(
                dictionary, key=key, pool=pool, source=job.source, company=job.company, title=job.title,
                description=job.description, bucket=verdict.bucket, loc_tier=tier_loc or "us",
                locations=job.locations, company_tier=tier_of(job.company, rec.get("priority"), size), company_size=size,
                salary=job.salary, posted=job.posted_at, first_seen=rec.get("first_seen") or now))
            if job.description:
                arch.append((key, job.description))
            stats["new_" + pool] += 1
    archive(arch)
    if ledger.meta.get("dictionary") != digest:
        texts = archived()
        texts.update({k: j["job_description"] for k, j in _builder_texts().items() if k not in texts})
        stats["recounted"] = recount(ledger, dictionary, texts)
        ledger.meta["dictionary"] = digest
        ledger.meta["dictionary_changed_at"] = _fmt_ts(now)
    if market_jobs and not ledger.meta.get("market_since"):
        ledger.meta["market_since"] = week_of(now)
    ledger.save()
    stats["rows"] = len(ledger.rows)
    return stats


# ---------------------------------------------------------------- CLI


def _texts_for_cli() -> Dict[str, str]:
    texts = _cache_texts()
    texts.update({k: j["job_description"] for k, j in _builder_texts().items()})
    texts.update(archived())
    return texts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", metavar="SKILL", help="show sample matches for one skill")
    ap.add_argument("--rebuild", action="store_true", help="re-extract every ledger row from stored descriptions")
    ap.add_argument("-n", type=int, default=12)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    dictionary, digest = load_dictionary()
    if args.check:
        rx = next((r for _c, s, r in dictionary if s.lower() == args.check.lower()), None)
        if not rx:
            raise SystemExit(f"no skill named {args.check!r} in config/skills.yaml")
        texts = _texts_for_cli()
        hits = []
        for key, text in texts.items():
            kept_text = "\n".join(line for _s, line in sections(text))
            m = rx.search(kept_text)
            if m:
                hits.append((key, kept_text[max(0, m.start() - 60): m.end() + 60].replace("\n", " ")))
        print(f"{args.check}: {len(hits)} of {len(texts)} descriptions\n")
        for key, snip in random.Random(0).sample(hits, min(args.n, len(hits))):
            print(f"- {snip}\n    [{key}]")
        return 0
    if args.rebuild:
        ledger = Ledger()
        n = recount(ledger, dictionary, _texts_for_cli())
        ledger.meta["dictionary"] = digest
        ledger.save()
        print(f"re-extracted {n} of {len(ledger.rows)} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
