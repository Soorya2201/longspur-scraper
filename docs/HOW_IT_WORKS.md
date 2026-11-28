# How Longspur works

```
 every 2 hours (GitHub Actions cron, :17 past)
        │
        ▼
 ┌─────────────────────────────── crawl (parallel) ───────────────────────────────┐
 │ Greenhouse · Lever · Ashby · SmartRecruiters   public board APIs, full JD inline   │
 │ Workday (NVIDIA, Salesforce, Adobe, Cisco…)    CA location facets → detail calls   │
 │ Google · Apple · Microsoft · Amazon · TikTok   custom crawlers for each site        │
 │ jsonld                                          any site: links → JobPosting JSON-LD │
 │ SimplifyJobs New-Grad feed                      listings.json → resolve JD via ATS   │
 └──────────────────────────────────────────────────────────────────────────────────┘
        │  title prefilter + California/Texas filter BEFORE any per-job detail request
        ▼
 dedupe (ATS id from URL, then company+title)  ─ direct crawl wins, Simplify marks 🔁
        ▼
 classify  ─ title gate → YOE extraction → bucket
        ▼
 score vs resume/  ─ skills 50% · TF-IDF 30% · title 20% · bonuses
        ▼
 data/jobs.json (state)  →  README.md + lists/*.md  →  git commit (only when something changed)
```

## 1. Sources

| `ats` | How | Notes |
|---|---|---|
| `greenhouse` | `boards-api.greenhouse.io/v1/boards/{id}/jobs?content=true` | one call per company, descriptions included |
| `lever` | `api.lever.co/v0/postings/{id}` (paged) | interns skipped via `commitment` |
| `ashby` | `api.ashbyhq.com/posting-api/job-board/{id}` | includes compensation summary |
| `smartrecruiters` | `api.smartrecruiters.com/v1/companies/{id}/postings` + detail | |
| `workday` | `https://{host}/wday/cxs/{tenant}/{site}/jobs` | selects the tenant's California (and Texas) location facets, so we page only those jobs; detail call per surviving title |
| `google` | careers results page, `ds:1` data blob | `levels: [EARLY, MID]` |
| `apple` | jobs.apple.com hydration JSON (search + details) | location slugs in config |
| `microsoft` | Eightfold PCSX `api/pcsx/search` + `position_details` | rate-limited, so it's throttled |
| `amazon` | `amazon.jobs/en/search.json` (state = California, plus Texas when enabled) | uses Amazon's own `university_job` flag |
| `tiktok` | `api.lifeattiktok.com` job search with city codes | |
| `pcsx` / `microsoft` | Eightfold PCSX `api/pcsx/search` + `position_details` | Microsoft, Qualcomm |
| `eightfold` | Eightfold `api/apply/v2/jobs` (descriptions inline) | Netflix |
| `oracle` | Oracle Recruiting Cloud REST (`recruitingCEJobRequisitions`), using the site's "CA, United States" location facet | JPMorgan Chase, Oracle, Nokia |
| `jibe` | iCIMS Jibe `/api/jobs?location=California` (and Texas) | AMD, Keysight |
| `rippling` · `bamboohr` · `teamtailor` | public board JSON / RSS | Positron · EdgeCortix, Cornelis · Spectro Cloud, Verda, Multiverse Computing |
| `firecrawl` | renders bot-protected sites through Firecrawl (needs `FIRECRAWL_API_KEY`); re-scrapes every `every_hours` to save credits | Tesla, Meta |
| `jsonld` | your own crawler: listing page → job links (regex) → schema.org `JobPosting` | for any company with no API |
| `simplify` | `SimplifyJobs/New-Grad-Positions` `listings.json` | adds coverage for companies not in the config; JD fetched by resolving the apply URL |

Every per-job detail request is **cached** (`data/cache/descriptions.json.gz`, kept between runs by
`actions/cache`), so a posting's description is downloaded once, not every 30 minutes. A per-run budget
(`limits.*` in `config/profile.yaml`) spreads first-time downloads across runs.

## 2. Filters (`config/profile.yaml`)

1. **Location**: Bay Area cities → 📍, other California → 🌴, Texas (Austin, DFW, Houston, San Antonio, ...) → 🤠, all kept.
   Texas is `include_texas` in `config/profile.yaml`. Remote-US is off by default.
   Ambiguous city names (Dublin, Newark, Fremont…) count only with an explicit CA marker, and foreign
   look-alikes ("San Jose, Costa Rica", "Toronto, CA") are rejected.
2. **Title gate**: must match a role family (software / AI-ML / data / quant). Dropped: interns, co-ops,
   contract and part-time roles, senior/staff/principal/lead/manager titles, levels II/III/L4+, and
   non-engineering roles (sales, solutions, recruiting, mechanical…). "Member of Technical Staff" is allowed.
3. **Work authorization (F-1 / OPT)** (`longspur/workauth.py`, `work_authorization` in `config/profile.yaml`):
   Hidden (`exclude_restricted: true`, the default): a role whose posting says it won't sponsor a visa ("will not be providing visa sponsorship", "must be
   able to work without current or future sponsorship"), requires US citizenship / a green card / US-person status
   (ITAR / EAR), or a security clearance. Every scan also clears already-listed jobs that match (company policy,
   a stored 🛑 verdict, Simplify's sponsorship field, a clearance title), even when their source didn't answer,
   and the README renderer skips them as a last guard. ❗ marks a
   posting that mentions sponsorship, citizenship or export control without a clear no ("sponsorship may be
   considered", "subject to ITAR"). EEO lines ("without regard to citizenship status"), offers to sponsor and
   plain "must be authorized to work in the US" (OPT counts) don't count. Feeds that only send a teaser can carry
   a company policy in `config/companies.yaml` (`sponsorship: none` + `sponsorship_quote`); IBM has one, checked
   against two full IBM postings on 2026-11-20. With `exclude_restricted: false` they are shown instead, marked 🛑 with the quote, sorted last in their
   day, with no tailored resume.
4. **YOE extraction**: reads the job description line by line, tracking whether it's in a
   *required* or *preferred* section, and finds statements like "3+ years", "2-4 years of experience",
   "at least three (3) years", "no prior experience required" while skipping "founded 10 years ago"-type
   phrases, company history ("for more than 25 years") and degree substitutes ("degree or equivalent
   (12 years)", "2+ years in lieu of a degree"). Alternatives on one line, or lines joined by "OR"
   ("BS + 3 yrs; OR MS + 1 yr"), count at their **minimum**, which favors the Master's path. Separate
   required lines all have to be met, so the requirement is the **highest** of them ("1+ yr Python" and
   "5+ yrs engineering" means 5), unless one of them is a 0-year path.

## 3. Buckets (README order)

| Bucket | Rule |
|---|---|
| 🎓 **Master's / Graduate Entry-Level** | new-grad signal (title, Simplify listing, Amazon `university_job`, or description wording) **and** the posting mentions a Master's / MS / graduate degree |
| 🌱 **New Grad & Entry-Level** | new-grad signal, no Master's mention |
| 🆓 **No Experience Required** | no new-grad label, but the *required* YOE is not stated, 0, or 1. Dropped when the preferred section asks 3+ years, when the posting says it's hiring a senior/staff person ("we're looking for a Senior…", "As a Senior Software Engineer…"), or with 3+ senior-sounding phrases ("proven track record", "technical leadership"…); 1–2 such phrases get a ⚠️ |
| *(dropped)* | asks 2+ years and isn't a new-grad role |

New-grad roles that still ask 2+ years are kept but flagged `⚠️ asks N+ yrs`.

## 4. Score

See [`resume/README.md`](../resume/README.md). 🟢 ≥ 70 is bold and pinned to **⭐ Priority Picks**.

## 5. State and closing

`data/jobs.json` holds every open job plus closed jobs from the last 30 days, with `first_seen`,
bucket, score, YOE evidence (`yoe_snippet`) and matched skills. A job missing from **2 consecutive
successful scans** of its source is marked closed. A failed source never closes its jobs.
`data/new_jobs.json` lists the jobs first seen in the latest scan. It's the hook for notifications.

## 6. 🎯 Priority companies

`data/companies_of_interest.txt` is the master list (your companies ★ + AI Infra Summit 2026 exhibitors ◆),
alphabetical, with each company's all-jobs link and how it's covered. Entries with `priority: true` in
`config/companies.yaml` are crawled first, and **every README section lists 🎯 jobs before the rest**.
Simplify-feed jobs whose company name matches a name in the txt file are tagged 🎯 too.

## 7. Discord alerts

`longspur/notify.py` posts each scan's *new* jobs to a Discord webhook: Master's-grad first, then new grad,
then no-YOE, 🎯 companies first within each, colored green/yellow/grey by match score. Configure under
`notify:` in `config/profile.yaml`. Secrets:

```bash
gh secret set DISCORD_WEBHOOK_URL --repo Soorya2201/longspur-scraper            # all new jobs
gh secret set DISCORD_PRIORITY_WEBHOOK_URL --repo Soorya2201/longspur-scraper   # optional: 🎯 + 🟢 only
gh secret set FIRECRAWL_API_KEY --repo Soorya2201/longspur-scraper              # optional: Tesla, Meta
```

## 8. Adding companies

```yaml
# config/companies.yaml
- name: Acme AI
  ats: ashby          # or greenhouse / lever / workday / smartrecruiters / jsonld
  id: acme            # from jobs.ashbyhq.com/acme
```

Test the new entry without touching the README: `python -m longspur --only "Acme AI" --no-write -v`.

**Finding the ATS:** open the company's careers page and click a job. The apply URL tells you:
`job-boards.greenhouse.io/<id>`, `jobs.lever.co/<id>`, `jobs.ashbyhq.com/<id>`,
`<tenant>.wdN.myworkdayjobs.com/<site>`, `jobs.smartrecruiters.com/<id>`. Anything else → `jsonld`.

## 9. Run locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m longspur            # full scan, rewrites README.md
.venv/bin/python -m longspur --no-write # dry run
```

## 10. Resume builder hand-off (`builder/`)

Every scan sorts jobs into one folder per posting day, `builder/<YYYY-MM-DD>/` for the last 30 days and
`builder/older/` for the rest. Each folder holds one JSON file per job (with the full job description) in
`jobs/` and a ranked `jd_list_pending.json`. An external resume-builder agent (Gemini in Antigravity) pulls the
repo, processes one day folder per run: it writes tailored resumes to `<day>/resumes/<job_id>.docx` and records
each outcome in `<day>/status/<job_id>.json` and `<day>/summary.csv`, and pushes. Longspur then lists those jobs in that
day's `jd_list_completed.json`. `builder/index.json` gives the per-day counts. File ownership and the agent's instructions are in
[builder/README.md](../builder/README.md) and [builder/AGENT_PROMPT.md](../builder/AGENT_PROMPT.md).

Each job JSON also carries an `application` block: the real application-form questions (label, required,
type, options, and whether each is custom, profile or EEO) and whether a cover letter is required,
optional or not asked. Greenhouse, Lever and Ashby are fetched today; other sites are marked
`unavailable` with the reason. Add more fetchers in `longspur/questions.py`. The builder drafts answers
into `<day>/answers/` and cover letters into `<day>/cover_letters/`.


## Is the scraper doing a good job? (`docs/COVERAGE.md`)

Every scan rewrites [COVERAGE.md](COVERAGE.md), built by `longspur/audit.py`:

- **Recall vs Simplify.** Simplify's New-Grad list is curated independently. For each in-scope Simplify
  listing at a company we crawl ourselves, did our crawler find the same posting? Low recall at one company
  means that crawler is broken or too narrow (a wrong location facet, a page cap, a stale board). Two fixes
  came out of the first report: Apple's crawler searched a regional slug that held only 221 of ~4,400 US roles,
  and Qualcomm postings appeared twice because the two sites use different URLs for the same job ID
  (`alias_key` in `models.py` now matches them).
- **Extra roles**: postings our crawlers found that Simplify doesn't list (what the direct crawl adds).
- **Companies we don't crawl yet**: in-scope roles that reached us only through a feed, with a ready-to-paste
  board hint (`greenhouse: slug`, `workday: host / site`). This is the to-add list.
- **Source health**: errors and sources that returned nothing.
- **Precision** stays manual: skim the newest day table, then add patterns to `roles.exclude` /
  `seniority_exclude` in `config/profile.yaml` when something slips through.

## Weekly market report (`reports/`)

Every scan records what each posting asks for in `data/skills/postings.csv` (one row per posting) and
stores its full description under `data/skills/descriptions/<YYYY-MM>/` (one gzip file per scan, written
once). Everything stays in the repo. Every Sunday morning `.github/workflows/weekly.yml` turns that into
`reports/weekly/<date>.md` **and** `<date>.pdf` with charts, plus `reports/data/*.csv` for your own pivots.

- **Two pools, always side by side.** *CA/TX*: the roles in the README. *US-wide*: entry-level roles
  elsewhere in the US from Greenhouse, Lever and Ashby boards (descriptions come free with the crawl).
  *Market-wide* = both together; rankings and gaps use market-wide, every table shows each pool's share.
  Trends are computed per pool, since mixing a newly started pool into old weeks would fake movement.
- **Segments**, each with its own skill ranking, gaps, movers and skill pairs: *All roles*,
  *AI/ML & inference*, *SDE / FDE*. Defined under `analysis.segments` in `config/profile.yaml`
  (role families and/or a title regex), so you can add or change them.
- **Rule-based, no AI.** Skills come from `config/skills.yaml` (~230 skills in 14 areas). Each skill is filed
  as *required* (minimum / basic qualifications), *preferred* (nice to have) or *mentioned*. Benefits, EEO
  and pay sections are skipped.
- **What's in the report:** key takeaways; openings this week vs last (per pool and segment); companies that
  opened the most and what their postings point to; per segment: most-asked skills, skills to learn,
  skills to back with a project, rising/falling, skill pairs; practices to name on the resume; CA/TX vs
  the rest of the US; skills by role family and company type; pay by skill; degree, clearance and
  sponsorship signals.
- **Your resume.** A skill used in an experience or project bullet counts as *proven* (✅); one that appears
  only in a skills line or coursework counts as *listed* (☑️).
- **Changing the dictionary.** Add or fix a regex, test it with `python -m longspur.skills --check "Skill"`,
  and push. The next scan sees the dictionary changed and recounts every stored description.
- **Run it yourself:** `python -m longspur.weekly` (week so far) or `--date YYYY-MM-DD`; needs `matplotlib`,
  `markdown` and `weasyprint`. On GitHub: Actions → weekly-report → Run workflow.
