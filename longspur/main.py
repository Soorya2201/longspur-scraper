"""One scan: crawl every source, classify, score, update data/jobs.json and README.md.

    python -m longspur                 # full scan
    python -m longspur --only Stripe   # just the named companies (handy when adding one)
    python -m longspur --no-write      # dry run, print a summary
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import os
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

from . import locations as loc
from .classify import TitleGate, auth_blocked, classify, sweep_gate
from . import discover
from .models import alias_key, ats_identity, norm_company
from .notify import notify_discord
from .export import write_all_jobs, write_companies
from .audit import write as write_audit
from .builder import export as export_builder
from .questions import collect as collect_applications
from .render import is_blocked, is_faang, render, sort_key, tier
from .resume import load_resume
from .text import readable_description
from .score import Scorer
from . import skills as skill_ledger
from .sources import Ctx, DescCache, registry

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "cache"
log = logging.getLogger("longspur")

# Fields that make up a job record in data/jobs.json. Volatile per-run bookkeeping
# (last_seen, misses) lives in the cache so the committed file only changes when jobs do.
STABLE_FIELDS = ["company", "title", "url", "locations", "loc_tier", "bucket", "score", "matched_skills",
                 "missing_skills", "yoe_min", "yoe_preferred", "yoe_snippet", "masters", "phd", "warnings", "auth",
                 "via_simplify", "sponsorship", "salary", "posted_at", "first_seen", "status", "closed_at", "origin",
                 "priority", "score_unknown"]   # score_unknown was missing here, so every ❓ was stripped on save


def load_yaml(name):
    with open(ROOT / "config" / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def calibrate_tiers(db, profile):
    """Turn 🟢/🟡 into relative tiers (top N% of open roles), so a skill-rich resume that lifts
    every score doesn't make everything green. The configured thresholds act as floors."""
    sc = profile.setdefault("scoring", {})
    scores = sorted((r["score"] for r in db.values() if r.get("status") == "open"), reverse=True)
    if not scores:
        return

    def cut(pct):
        return scores[max(0, min(len(scores) - 1, int(len(scores) * pct / 100) - 1))]

    sc["top_threshold"] = max(sc.get("top_threshold", 70), cut(sc.get("top_percent", 10)))
    sc["good_threshold"] = max(sc.get("good_threshold", 55), cut(sc.get("good_percent", 30)))
    if sc["good_threshold"] >= sc["top_threshold"]:
        sc["good_threshold"] = sc["top_threshold"] - 1


ENTERPRISE_ATS = {"workday", "oracle", "pcsx", "microsoft", "eightfold", "jibe", "google", "apple", "amazon",
                  "tiktok", "smartrecruiters", "firecrawl"}


def company_size_map(companies, stats, profile):
    """{company name and normalized name: (size, basis)}. size: large | mid | small | unknown.
    Large: FAANG+ or a company on an enterprise hiring system, or 200+ open roles on its own board.
    Mid: 50+ open roles. Board counts come from the Greenhouse / Lever / Ashby crawls."""
    cfg = profile.get("cover_letter", {})
    mid_n, large_n = int(cfg.get("mid_min_open_roles", 50)), int(cfg.get("large_min_open_roles", 200))
    by_company = {}
    for c in companies:
        n = (stats.get(c["name"]) or {}).get("board_total")
        if is_faang(c["name"], profile):
            size = ("large", "FAANG+")
        elif c["ats"] in ENTERPRISE_ATS:
            size = ("large", f"enterprise hiring system ({c['ats']})")
        elif n is None:
            size = ("unknown", "board size not available")
        elif n >= large_n:
            size = ("large", f"{n} open roles on its careers board")
        elif n >= mid_n:
            size = ("mid", f"{n} open roles on its careers board")
        else:
            size = ("small", f"{n} open roles on its careers board")
        by_company[c["name"]] = size
        by_company.setdefault(norm_company(c["name"]), size)
    return by_company


def company_sizes(db, companies, stats, profile):
    """{job key: (size, basis)} for every job in the database (see company_size_map)."""
    by_company = company_size_map(companies, stats, profile)
    out = {}
    for key, j in db.items():
        size = by_company.get(j.get("origin")) if j.get("origin") in by_company and \
            by_company[j["origin"]][0] != "unknown" else None
        size = size or by_company.get(norm_company(j["company"]))
        if not size or size[0] == "unknown":
            size = ("large", "FAANG+") if is_faang(j["company"], profile) else \
                ("unknown", "not one of the crawled companies (found via a job feed)")
        out[key] = size
    return out


def interest_names():
    """Company names from data/companies_of_interest.txt ("NN. Name ★ | link | how")."""
    path = DATA / "companies_of_interest.txt"
    if not path.exists():
        return set()
    names = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*\d+\.\s+(.+?)\s*[★◆\s]*\|", line)
        if m:
            names.add(re.sub(r"\s*\(.*?\)", "", m.group(1)).strip())
    return names


def run_source(entry, fetchers, ctx):
    t0 = time.time()
    try:
        jobs = fetchers[entry["ats"]](entry, ctx)
        return entry, jobs, None, time.time() - t0
    except Exception as exc:
        return entry, [], f"{type(exc).__name__}: {exc}", time.time() - t0


def merge(raw_by_entry):
    """Dedupe across sources. Direct crawls win over the feeds, and Simplify (which links the real ATS posting)
    wins over the 🔭 board sweep, which wins over speedrun; Simplify still marks them 🔁."""
    merged, fuzzy, alias = {}, {}, {}
    rank = {"simplify": 1, "sweep": 1.5, "yc": 1.8, "speedrun": 2}
    ordered = sorted(raw_by_entry, key=lambda pair: rank.get(pair[0]["ats"], 0))
    for entry, jobs in ordered:
        for j in jobs:
            k, fk, ak = j.key, j.fuzzy_key, alias_key(j.url)
            hit = merged.get(k)
            if not hit:
                # Same company + same title (brackets stripped) or the same alias usually means the same role
                # found by two routes. But two postings with different job IDs on an ATS are different roles:
                # SpaceX's "New Graduate Engineer, Software (Starfall)" / "(Starship)" / "(Starlink)" all
                # normalise to one title, and this merge used to keep one and drop the rest.
                # The alias counts as an identity too: Amazon / Apple / Google links carry no ATS id, so two
                # Amazon roles both titled "Software Development Engineer, Early Career 2027" were merged into
                # one and the second dropped (its Simplify copy then showed as "missed by our crawler").
                me = ats_identity(j.url) or alias_key(j.url)
                for cand in ((merged.get(fuzzy[fk]) if fk in fuzzy else None),
                             (merged.get(alias[ak]) if ak in alias else None)):
                    if cand:
                        other = ats_identity(cand[0].url) or alias_key(cand[0].url)
                        if me and other and me != other:
                            continue
                        hit = cand
                        break
            if hit:
                base = hit[0]
                if entry["ats"] in ("simplify", "speedrun"):
                    base.listed_elsewhere = True
                if j.via_simplify:
                    base.via_simplify = True
                    base.sponsorship = base.sponsorship or j.sponsorship
                if j.description and not readable_description(base.description) and \
                        (readable_description(j.description) or not base.description):
                    base.description = j.description
                continue
            merged[k] = (j, j.origin or entry["name"])
            fuzzy.setdefault(fk, k)
            if ak:
                alias.setdefault(ak, k)
    return merged


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="company names to scan")
    ap.add_argument("--no-write", action="store_true")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(message)s")

    profile = load_yaml("profile.yaml")
    companies = [c for c in load_yaml("companies.yaml") if c.get("enabled", True)]
    if args.only:
        wanted = {n.lower() for n in args.only}
        companies = [c for c in companies if c["name"].lower() in wanted]

    # 🔭 Board sweep: every Greenhouse / Ashby board we know of that isn't in companies.yaml.
    sweep_cfg = profile.get("sweep", {}) or {}
    sweep_origins = set()
    if sweep_cfg.get("enabled") and (not args.only or "board sweep" in {n.lower() for n in args.only}):
        try:
            discover.refresh(profile, load_yaml("companies.yaml"))
        except Exception as exc:
            log.warning("board discovery failed (%s); sweeping the existing registry", exc)
        boards = discover.load().get("boards", {})
        if boards:
            companies.append({"name": "Board sweep", "ats": "sweep", "id": "registry"})
            sweep_origins = {f"sweep:{b['ats']}:{b['slug']}" for b in boards.values()}

    gate = TitleGate(profile)
    gate.add_company_rules(companies)     # per-company title rules (🎓 USC research / tech roles)
    cache = DescCache(CACHE / "descriptions.json.gz")
    ctx = Ctx(profile=profile, gate=gate, cache=cache)
    fetchers = registry()
    # Workday: one shared, rate-limited lane; each tenant refreshed once a day, biggest companies first.
    from .sources import workday as wd
    wd.configure(profile)
    log.info("Workday plan: %s", wd.plan(companies, cache, profile,
                                         lambda c: is_faang(c["name"], profile) or bool(c.get("priority"))))

    # 🎯 priority companies are submitted first so they get workers (and detail budget) before the rest.
    companies.sort(key=lambda c: (c["ats"] not in ("sweep", "yc"), not c.get("priority", False)))  # the longest two: start them first
    priority_names = {c["name"] for c in companies if c.get("priority")}
    priority_norm = {norm_company(n) for n in priority_names | interest_names()} - {""}

    results, source_meta = [], []
    # Workday refreshes get their own few workers (they wait on the shared Workday lane), biggest first,
    # so they never hold up the other sources' workers.
    wd_live = sorted((c for c in companies if c.get("ats") == "workday" and c.get("_wd_refresh")),
                     key=lambda c: c.get("_wd_rank", 0))
    wd_ids = {id(c) for c in wd_live}
    with ThreadPoolExecutor(int(os.environ.get("LONGSPUR_WORKERS", 10))) as ex, \
            ThreadPoolExecutor(int(profile.get("limits", {}).get("workday_workers", 3))) as wex:
        futs = [ex.submit(run_source, c, fetchers, ctx) for c in companies if id(c) not in wd_ids] + \
               [wex.submit(run_source, c, fetchers, ctx) for c in wd_live]
        for f in as_completed(futs):
            entry, jobs, err, secs = f.result()
            results.append((entry, jobs))
            source_meta.append({"name": entry["name"], "ats": entry["ats"], "ok": err is None,
                                "priority": bool(entry.get("priority")),
                                "error": err or "", "count": len(jobs), "seconds": round(secs, 1)})
            log.info("%-28s %-15s %4d jobs %5.1fs %s", entry["name"], entry["ats"], len(jobs), secs, err or "")

    merged = merge(results)

    # Classify.
    kept = {}
    drops = {}
    for key, (job, origin) in merged.items():
        if is_blocked(job.company, profile):
            drops["excluded company"] = drops.get("excluded company", 0) + 1
            continue
        tier_loc = loc.classify(job.locations)
        if not loc.wanted(tier_loc, profile):
            tier_loc = loc.us_tier(job, profile)          # 💵 $100k+ / FAANG+, or 🗽 says new grad
            if not tier_loc:
                drops["location"] = drops.get("location", 0) + 1
                continue
        v = classify(job, gate)
        if not v.keep:
            reason = "requires 2+ yrs" if v.reason.endswith(" yrs") and v.reason.startswith("requires") else v.reason
            drops[reason] = drops.get(reason, 0) + 1
            continue
        if origin.startswith("sweep:") and not (job.via_simplify or job.listed_elsewhere):
            ok, reason = sweep_gate(job.title, v, tier_loc)
            if not ok:
                drops[reason] = drops.get(reason, 0) + 1
                continue
        kept[key] = (job, origin, v, tier_loc)

    # 💵 Entry-level roles elsewhere in the US that pay $100k+ (or are FAANG+), and 🗽 ones whose posting says
    # it is for new grads, join the README.
    # They arrive in the nationwide pool (Greenhouse / Lever / Ashby and the Ashby board sweep).
    pool = [(j, j.company) for j in ctx.market] + list(ctx.sweep.get("us_pay", []))
    feed_origins = {c["name"] for c in companies if c["ats"] in ("simplify", "speedrun", "yc")}
    # a feed's copy is filed under its own key: find it by the posting's alias too (Oracle's careers.oracle.com
    # link vs the oraclecloud.com link Simplify uses)
    kept_alias = {alias_key(j.url): k for k, (j, o, _v, _t) in kept.items() if o in feed_origins and alias_key(j.url)}
    for job, origin in pool:
        key = job.key
        ak = alias_key(job.url)
        if key not in kept and ak in kept_alias:
            key = kept_alias[ak]
        # a feed's copy of the same role (Simplify, often without pay) may already have failed the 💵 check:
        # this crawl's copy carries the posted pay, so it still gets its turn. If the feed's copy was kept, our
        # own crawl's copy replaces it (posted pay, full description, our link) and is marked 🔁, exactly as a
        # direct crawl wins over the feeds in merge(). Without this, out-of-state roles such as Anduril's
        # Colorado / Massachusetts ones showed as "missed by our crawler" although we had fetched them.
        prev = kept.get(key)
        if (prev and prev[1] not in feed_origins) or is_blocked(job.company, profile):
            continue
        us_loc = loc.us_tier(job, profile)
        if not us_loc:
            continue
        v = classify(job, gate)
        if not v.keep:
            # our crawl read the full posting and it fails (e.g. "no visa sponsorship"): the feed's copy, which
            # often has no description, passed only for lack of it, so it goes too
            if prev and job.description and not origin.startswith("sweep:"):
                del kept[key]
                drops[v.reason] = drops.get(v.reason, 0) + 1
            continue
        if origin.startswith("sweep:") and not sweep_gate(job.title, v)[0]:
            continue
        if prev:
            fed = prev[0]
            job.via_simplify = job.via_simplify or fed.via_simplify
            job.listed_elsewhere = True
            job.sponsorship = job.sponsorship or fed.sponsorship
            if not readable_description(job.description) and readable_description(fed.description):
                job.description = fed.description
            job.description = job.description or fed.description
        kept[key] = (job, origin, v, us_loc)

    # Entry-level roles elsewhere in the US (Greenhouse / Lever / Ashby only): counted in the weekly
    # skills report as the nationwide comparison pool, never shown in the README.
    market = {}
    for job in ctx.market:
        key = job.key
        if key in merged or key in market or key in kept or is_blocked(job.company, profile):
            continue
        v = classify(job, gate)
        if v.keep:
            market[key] = (job, job.company, v, "us")

    resume_text, resume_name = load_resume(ROOT / "resume")
    scorer = Scorer(resume_text, profile["scoring"].get("fallback_skills", []), profile,
                    corpus=[j.description for j, _, _, _ in kept.values() if readable_description(j.description)])

    # Merge into persistent state.
    jobs_path = DATA / "jobs.json"
    state_path = CACHE / "state.json.gz"
    prev = json.loads(jobs_path.read_text()) if jobs_path.exists() else {"jobs": {}, "data_changed_at": time.time()}
    volatile = {}
    if state_path.exists():
        with gzip.open(state_path, "rt") as fh:
            volatile = json.load(fh)
    now = time.time()
    ok_sources = {m["name"] for m in source_meta if m["ok"]} | set(ctx.sweep.get("ok", ()))
    scanned_sources = {c["name"] for c in companies} | sweep_origins
    prev_snapshot = json.dumps(prev.get("jobs", {}), sort_keys=True)
    db = prev.get("jobs", {})
    new_keys = []

    for key, (job, origin, v, tier_loc) in kept.items():
        readable = readable_description(job.description)
        # junk text ("Oracle", "BambooHR", menu bullets) would only add noise: score the title alone, flagged ❓
        s = scorer.score(job.title, job.description if readable else "", v.bucket, tier_loc, v.yoe_min)
        old = db.get(key, {})
        rec = {
            "company": job.company, "title": job.title, "url": job.url,
            "locations": sorted(job.locations, key=lambda l: -loc.RANK[loc.classify([l])])[:8],
            "loc_tier": tier_loc, "bucket": v.bucket, "score": s["score"], "matched_skills": s["matched_skills"],
            "missing_skills": s["missing_skills"], "yoe_min": v.yoe_min, "yoe_preferred": v.yoe_preferred,
            "yoe_snippet": v.yoe_snippet[:200], "masters": v.masters, "phd": v.phd, "warnings": v.warnings,
            "auth": list(v.auth) if v.auth else None,
            "via_simplify": job.via_simplify, "sponsorship": job.sponsorship, "salary": job.salary,
            "posted_at": job.posted_at, "first_seen": old.get("first_seen", now), "status": "open",
            "closed_at": None, "origin": origin,
            # no readable description to score against (nothing, a page title, a feed teaser, a browser shell):
            # shown as ❓ and ranked with the top matches, never as a low title-only score
            # (a title outside the field is not lifted to the top this way)
            "score_unknown": not readable and scorer.caps.limit(job.title) == 99,
            "priority": origin in priority_names or norm_company(job.company) in priority_norm,
        }
        if key not in db or old.get("status") != "open":
            new_keys.append(key)
        db[key] = rec
        volatile[key] = {"last_seen": now, "misses": 0}

    # Close postings that vanished from a source that scanned cleanly; forget ones now filtered out.
    close_after = int(profile.get("limits", {}).get("close_after_misses", 2))
    for key, rec in list(db.items()):
        if key in kept or rec.get("status") != "open":
            continue
        if key in merged or is_blocked(rec["company"], profile) or auth_blocked(rec, gate) \
                or not gate.check(rec["title"], rec["company"])[0] \
                or not (loc.wanted(loc.classify(rec.get("locations") or []), profile)
                        or rec.get("loc_tier") in (loc.US_PAY, loc.US_GRAD)):  # no longer passes the filters
            # (💵 / 🗽 roles are outside the home locations by design: they close by misses like the rest)
            del db[key]
            continue
        if rec.get("origin") in ok_sources:
            vol = volatile.setdefault(key, {"misses": 0})
            vol["misses"] = vol.get("misses", 0) + 1
            if vol["misses"] >= close_after:
                rec["status"], rec["closed_at"] = "closed", now
        elif rec.get("origin") not in scanned_sources and not args.only:
            del db[key]  # company removed from config
    for key, rec in list(db.items()):
        if rec.get("status") == "closed" and now - (rec.get("closed_at") or now) > 30 * 86400:
            del db[key]

    # records whose source didn't answer this scan keep their old score: apply the title caps to them too
    for rec in db.values():
        cap = scorer.caps.limit(rec["title"])
        if cap < 99:
            rec["score"], rec["score_unknown"] = min(rec.get("score") or 0, cap), False
    db = {k: {f: db[k].get(f) for f in STABLE_FIELDS} for k in sorted(db)}
    calibrate_tiers(db, profile)
    changed = json.dumps(db, sort_keys=True) != prev_snapshot
    meta = {
        "data_changed_at": now if changed else prev.get("data_changed_at", now),
        "resume": resume_name,
        "sources": source_meta,
        # 📊 README "What Longspur scans" section: this scan's funnel and the sweep's size.
        "stats": {
            "in_scope": len(merged), "kept": len(kept), "drops": dict(sorted(drops.items(), key=lambda x: -x[1])),
            "sweep_ok": len(ctx.sweep.get("ok", ())), "sweep_boards": ctx.sweep.get("boards", 0),
            "sweep_waiting": ctx.sweep.get("waiting", 0),
            "sweep_ats": dict(Counter(b["ats"] for b in discover.load().get("boards", {}).values())),
            "sweep_kept": sum(1 for _j, o, _v, _t in kept.values() if o.startswith("sweep:")),
        },
    }

    open_n = sum(1 for r in db.values() if r["status"] == "open")
    top_n = sum(1 for r in db.values() if r["status"] == "open" and tier(r["score"], profile) == "top")
    summary = (f"sources ok {sum(1 for m in source_meta if m['ok'])}/{len(companies)} · in-scope {len(merged)} · kept {len(kept)} · "
               f"open {open_n} · new {len(new_keys)} · top matches {top_n} · US-wide pool {len(market)} · "
               f"swept boards {len(ctx.sweep.get('ok', ()))}/{ctx.sweep.get('boards', 0)} "
               f"(kept {sum(1 for _j, o, _v, _t in kept.values() if o.startswith('sweep:'))}) · dropped {dict(sorted(drops.items()))}")
    log.info(summary)

    if args.no_write:
        return 0
    if args.only:
        log.info("--only run: not writing README / jobs.json (partial scans would close other companies' jobs)")
        cache.save()
        return 0

    DATA.mkdir(exist_ok=True)
    jobs_path.write_text(json.dumps({"data_changed_at": meta["data_changed_at"], "jobs": db}, indent=1, sort_keys=True))
    readme, overflow = render(db, profile, meta)
    (ROOT / "README.md").write_text(readme, encoding="utf-8")
    lists = ROOT / "lists"
    lists.mkdir(exist_ok=True)
    for name, text in overflow.items():
        (lists / name).write_text(text, encoding="utf-8")
    write_all_jobs(DATA / "all_jobs.csv", db, lambda name: is_faang(name, profile))
    apps = collect_applications(db, cache, companies,
                                budget=int(profile.get("limits", {}).get("application_question_budget", 300)))
    sizes = company_sizes(db, companies, ctx.stats, profile)
    built = export_builder(ROOT, db, {k: v[0].description for k, v in kept.items()},
                           lambda j: sort_key(j, profile), apps, sizes,
                           tz=ZoneInfo(profile.get("timezone", "America/Los_Angeles")))
    log.info("builder: %s", built)
    size_map = company_size_map(companies, ctx.stats, profile)

    def size_of(origin, company):
        return (size_map.get(origin) or size_map.get(norm_company(company)) or ("unknown", ""))[0]

    def company_tier(company, priority, size):
        if is_faang(company, profile):
            return "FAANG+"
        if priority or norm_company(company) in priority_norm:
            return "Priority"
        return {"large": "Large company", "mid": "Startup / mid-size", "small": "Startup / mid-size"}.get(size, "Other")

    skills_log = skill_ledger.record(
        [(k, j, o, v, t) for k, (j, o, v, t) in kept.items()],
        [(k, j, o, v, t) for k, (j, o, v, t) in market.items()],
        db, company_tier, size_of)
    log.info("skills ledger: %s", skills_log)
    write_companies(DATA / "companies.csv", companies, source_meta)
    audit = write_audit(ROOT / "docs" / "COVERAGE.md", companies, source_meta, merged, kept, drops, profile,
                        sweep={**{k: v for k, v in ctx.sweep.items() if k != "us_pay"}, "origins": sweep_origins})
    log.info("audit: %s", audit)
    new_jobs = [dict(db[k], key=k) for k in new_keys if k in db]
    (DATA / "new_jobs.json").write_text(json.dumps(new_jobs, indent=1))
    # First-ever scan (no previous jobs.json) would announce every open job; skip notifying then.
    if prev.get("jobs"):
        notify_discord(new_jobs, profile)
    CACHE.mkdir(parents=True, exist_ok=True)
    with gzip.open(state_path, "wt") as fh:
        json.dump({k: v for k, v in volatile.items() if k in db}, fh)
    with open(CACHE / "last_run.json", "w") as fh:
        json.dump({"at": now, "summary": summary, "sources": source_meta, "drops": drops, "audit": audit}, fh, indent=1)
    cache.save()

    step_summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if step_summary:
        with open(step_summary, "a") as fh:
            fh.write(f"### Longspur scan\n\n{summary}\n\naudit: {audit}\n\n")
            for k in new_keys[:50]:
                r = db.get(k)
                if r:
                    fh.write(f"- **{r['company']}** — [{r['title']}]({r['url']}) · {r['bucket']} · score {r['score']}\n")
    return 0
