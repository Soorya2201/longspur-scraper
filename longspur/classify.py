"""Title gating, years-of-experience extraction, and bucket assignment.

Buckets (in README priority order):
  masters  - new-grad / entry-level role whose posting mentions a Master's degree
  grad     - any other new-grad / university / entry-level role
  no_yoe   - not labelled new-grad, but the posting asks for no years of experience, or at most 1
Anything that asks for 2+ years (and isn't explicitly a new-grad role) is dropped.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

from .workauth import block as work_auth_block, screen as work_auth_screen

WORD_NUM = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}
_NUM = r"(\d{1,2}(?:\.\d)?|" + "|".join(WORD_NUM) + r")"

# "3+ years", "3-5 years", "three (3) years", "at least 2 years", "1 year", "5 or more years"
YOE_RE = re.compile(
    _NUM + r"\s*(?:\(\s*\d{1,2}\s*\)\s*)?(?:\+|plus)?\s*(?:(?:-|–|—|to)\s*" + _NUM + r"\s*\+?\s*)?"
    r"(?:or more\s+|\+\s*)?(?:full[- ]time\s+|professional\s+|relevant\s+)?(?:years?|yrs?)\b",
    re.I,
)
# Context that turns "N years" into an experience requirement.
EXP_AFTER = re.compile(
    r"^.{0,90}?\b(experience|exp\b|industry|professional|work(ing)?\b|hands[- ]on|in (a |the )?(role|position|field)|"
    r"building|developing|designing|shipping|writing|programming|coding|software|engineering|research|"
    r"post[- ]?(grad|doc)|track record)",
    re.I,
)
EXP_BEFORE = re.compile(r"(experience|minimum|at least|requires?|required|must have|need)[^.]{0,40}$", re.I)
NOT_EXPERIENCE = re.compile(
    r"(years? (old|of age|ago|in business|warranty|history)|over the (past|last|next)|in the (past|last|next)|"
    r"within (the )?(first |next )?\d|founded|anniversar|for over \d+ years|been around|vest|cliff|"
    r"per year|a year\b.{0,10}(salary|bonus)|\byear[- ]round\b|years? running|consecutive years?|"
    r"or equivalent \(?(minimum )?\d+|associate'?s degree|of employment|accrual|in lieu of|substitute)",
    re.I,
)
NO_EXP_RE = re.compile(
    r"(no (prior |previous |professional |industry |work )?experience (is )?(required|necessary|needed)|"
    r"(?<![\d.])0\s*\+?\s*(-|–|to)?\s*(1|2)?\s*years?|zero years)",
    re.I,
)

PREFERRED_HEADER = re.compile(
    r"^(•\s*)?(preferred|nice[- ]to[- ]haves?|bonus( points)?|pluses|extra credit|desired|ideally|"
    r"it'?s a plus|preferred qualifications|we'?d love|even better|what would make you stand out|you might also have)",
    re.I,
)
REQUIRED_HEADER = re.compile(
    r"^(•\s*)?(minimum|basic|required|requirements|qualifications|what you('ll)? (need|bring)|who you are|"
    r"about you|you have|you will|what we'?re looking for|responsibilities|what you'?ll do|the role)",
    re.I,
)
PREFERRED_INLINE = re.compile(r"\b(preferred|a plus|nice to have|bonus|is a plus|desirable)\b", re.I)
# "ideally" qualifies what follows it: "3+ years, ideally at startups" is still a 3-year requirement.
IDEALLY_BEFORE = re.compile(r"\bideally\b", re.I)

GRAD_TITLE = re.compile(
    r"\b(new grad\w*|new college grad\w*|ncg|university grad\w*|college grad\w*|recent grad\w*|early[- ]career|"
    r"entry[- ]level|graduate|grad\b|university|campus|class of 20\d\d|20\d\d (start|grad\w*)|"
    r"junior|jr\.?|associate (software|machine|ml|ai|data|research|applied|quant)|"
    r"(engineer|scientist|developer|swe|sde)\s*(i|1)\b|level 1|\bl3\b|residen(cy|t)|rotation(al)?|"
    r"(software|ml|ai|data) engineer,? early)",
    re.I,
)
GRAD_DESC = re.compile(
    r"(new grad(uate)?s?\b|recent (college |university )?grad(uate)?s?|university grad(uate)?s?|college grad(uate)?s?|"
    r"graduating (in|by|between)|expected graduation|graduation date|class of 20\d\d|early[- ]career|"
    r"entry[- ]level|completed (your|a) (bachelor|master|ph\.?d)|recently (completed|graduated)|"
    r"(bachelor|master|ph\.?d)'?s? (degree )?(completed|conferred) (between|by|in))",
    re.I,
)
MASTERS_RE = re.compile(
    r"(master'?s|masters\b|\bm\.s\.?(?=[\s,/)])|\bms\b(?=\s*(/|or|degree|in\b|,|\)))|\bm\.eng\b|\bmeng\b|"
    r"\bms/ph\.?d|\bms or ph\.?d|\bgraduate degree|advanced degree|\bmsc\b|\bm\.sc\b|\bmscs\b)",
    re.I,
)
PREFERRED_ASIDE = re.compile(r"\([^)]*\d[^)]*\b(?:preferred|a plus|ideal\w*|desir\w*)[^)]*\)", re.I)
GRADS_WELCOME = re.compile(r"\b(new|recent|fresh) (college |university )?grad(uate)?s? (are |is )?(also )?(very )?"
                           r"(welcome|encouraged|considered|ok(ay)?\b)|\bopen to (new|recent) grad|\bor an early[- ]career", re.I)
MASTERS_INSTEAD = re.compile(
    r"\b(bachelor\S*|b\.?s\.?|b\.?a\.?|undergraduate|degree)\b[^.;\n]{0,80}?\d\+?\s*(years?|yrs?)"
    r"(?:(?!bachelor|undergrad|\bdegree\b|\bb\.?s\b)[^;\n]){0,80}?"
    r"\bor (an? )?(master'?s|m\.?s\.?\b|advanced degree|graduate degree)(?![^;\n]*\d)", re.I)
PHD_RE = re.compile(r"\bph\.?\s?d\b|\bdoctora(l|te)\b", re.I)
SENIOR_LANGUAGE = re.compile(
    r"(extensive experience|significant (industry |professional )?experience|deep (experience|expertise)|"
    r"proven track record|track record of (leading|shipping|delivering|building)|experience leading|"
    r"led (large|multiple|cross-functional)? ?(teams|projects|initiatives)|technical leadership|tech lead|"
    r"mentor(ing)? (junior|other|less experienced) engineers|seasoned|expert[- ]level|"
    r"as a senior|senior[- ]level|staff[- ]level|years of (industry|professional|relevant) experience|"
    r"architected|owned .{0,30}end[- ]to[- ]end .{0,30}at scale)",
    re.I,
)
# The posting itself says the hire is senior ("We are seeking a Senior Triton Compiler Engineer").
SENIOR_HIRE = re.compile(
    r"\b((seeking|hiring|looking for|searching for) an?|as (an? )?)\s*(senior|staff|principal|lead)\b"
    r"(?! (or|engineers|leaders|leadership|staff|team|members)\b)", re.I)
MTS = re.compile(r"\bmember of (the )?technical staff\b", re.I)


# "3+ years preferred" is a wish, not a requirement: kept with a ⚠️ note. Above this the role is really a senior one.
MAX_PREFERRED_YOE = 5


@dataclass
class Verdict:
    keep: bool
    bucket: Optional[str] = None
    reason: str = ""
    family: List[str] = field(default_factory=list)
    yoe_min: Optional[float] = None
    yoe_preferred: Optional[float] = None
    yoe_snippet: str = ""
    masters: bool = False
    phd: bool = False
    grad_signal: str = ""
    warnings: List[str] = field(default_factory=list)
    auth: Optional[tuple] = None      # 🛑 ("block" | "mention", reason, evidence) from workauth.screen


GRAD_WINDOW = re.compile(r"[(\[]?\s*(expected\s+)?graduat\w*(\s+date)?\s*[:\-]?\s*"
                         r"[^)\]]*?(spring|summer|fall|winter|20\d\d)[^)\]]*[)\]]?", re.I)


class TitleGate:
    def __init__(self, profile: dict):
        roles = profile["roles"]
        self.families = {k: re.compile(v, re.I) for k, v in roles["families"].items()}
        self.exclude = re.compile(roles["exclude"], re.I)
        self.senior = re.compile(roles["seniority_exclude"], re.I)
        self.intern = re.compile(roles["intern_exclude"], re.I)
        ints = roles.get("internships") or {}
        self.intern_ok = bool(ints.get("include")) and bool(ints.get("titles"))
        self.intern_titles = re.compile(ints["titles"], re.I) if self.intern_ok else None
        self.return_to_school = re.compile(ints["return_to_school"], re.I) if ints.get("return_to_school") else None
        # 🛑 drop or mark roles closed to an F-1 / OPT candidate (citizenship, clearance, no visa sponsorship): workauth.py
        # exclude_restricted: true drops them; false keeps them and marks them 🛑 (block) or ❗ (mention)
        self.work_auth = bool((profile.get("work_authorization") or {}).get("exclude_restricted", True))
        self.rules: dict = {}
        self.policy: dict = {}            # companies.yaml -> sponsorship: none (known no-sponsorship employers)

    def add_company_rules(self, companies) -> None:
        """Per-company title rules from companies.yaml (used for USC: university research / tech titles such as
        "Research Programmer II", up to `max_yoe` years, student research roles), instead of the global ones:
          titles:          regex of titles that count for this company (on top of the global families)
          exclude_titles:  regex of titles to drop for this company (postdocs, clinical roles, ...)
          seniority:       regex replacing the global seniority filter (so "Programmer II" can pass)
          allow_part_time: true keeps part-time / fixed-term / student roles (the global filter drops them)
          max_yoe:         keep roles asking up to this many years (the global cut-off is 1)"""
        from .models import norm_company
        for c in companies or []:
            if c.get("sponsorship"):
                for n in [c["name"], *(c.get("aliases") or [])]:
                    self.policy[norm_company(n)] = (str(c["sponsorship"]).lower(), c.get("sponsorship_quote", ""))
            if c.get("titles"):
                rule = {"titles": re.compile(c["titles"], re.I),
                        "exclude": re.compile(c["exclude_titles"], re.I) if c.get("exclude_titles") else None,
                        "senior": re.compile(c["seniority"], re.I) if c.get("seniority") else self.senior,
                        "part_time": bool(c.get("allow_part_time")), "max_yoe": c.get("max_yoe")}
                for n in [c["name"], *(c.get("aliases") or [])]:
                    self.rules[norm_company(n)] = rule

    def rule_for(self, company: str):
        if not self.rules or not company:
            return None
        from .models import norm_company
        return self.rules.get(norm_company(company))

    def check(self, title: str, company: str = ""):
        """Return (ok, reason, families). Cheap: crawlers call it before fetching details."""
        t = title or ""
        # "(Graduation Date: Fall 2026-Summer 2027)" names the graduation window of a full-time new-grad role
        # (DoorDash), not an internship season: the intern filter must not see it.
        ti = GRAD_WINDOW.sub(" ", t)
        rule = self.rule_for(company)
        if rule:
            if rule["exclude"] and rule["exclude"].search(t):
                return False, "excluded role type", []
            if not rule["part_time"] and self.intern.search(ti):
                return False, "intern/temporary", []
            if rule["senior"].search(MTS.sub(" ", t)):
                return False, "seniority", []
            if rule["titles"].search(t):
                fams = [k for k, rx in self.families.items() if rx.search(t)] or ["research"]
                return True, "", fams
        internship = False
        if self.intern.search(ti):
            # 💼 an internship is kept (own section) when internships are on; part-time / contract / temporary /
            # seasonal / working-student titles are still dropped
            if not (self.intern_ok and self.intern_titles.search(ti) and not self.intern.search(self.intern_titles.sub(" ", ti))):
                return False, "intern/temporary", []
            internship = True
        if self.senior.search(MTS.sub(" ", t)):
            return False, "seniority", []
        if internship:
            fams = [k for k, rx in self.families.items() if rx.search(t)]
            if not fams:
                return False, "no matching role family", []
            if self.exclude.search(t):
                return False, "excluded role type", fams
            return True, "", fams + ["internship"]
        fams = [k for k, rx in self.families.items() if rx.search(t)]
        if not fams:
            return False, "off-target role", []
        if self.exclude.search(t):
            return False, "excluded role type", fams
        return True, "", fams


def _to_num(tok: str) -> float:
    tok = tok.lower()
    return float(WORD_NUM[tok]) if tok in WORD_NUM else float(tok)


def _clause(s: str, start: int, end: int) -> str:
    """The clause around a match, so 'X; nice to have Y' doesn't mark X as preferred."""
    left = max(s.rfind(ch, 0, start) for ch in ";.!?")
    rights = [i for i in (s.find(ch, end) for ch in ";.!?") if i != -1]
    return s[left + 1: min(rights) if rights else len(s)]


def extract_yoe(text: str):
    """Return (required_min, preferred_min, snippet). None means no year requirement was stated."""
    if not text:
        return None, None, ""
    required, preferred = [], []
    section = "required"
    # "BS with 3+ years; OR" / "MS with 1+ year" split over lines is still one set of alternatives.
    lines = []
    for line in text.splitlines():
        if lines and (re.search(r"\bor\s*$", lines[-1], re.I) or re.match(r"\s*(•\s*)?or\b", line, re.I)):
            lines[-1] += " " + line.strip()
        else:
            lines.append(line)
    for line in lines:
        # Several numbers on one line are usually alternatives ("2 years, or 1 year with a Master's"),
        # so a line contributes its lowest required number.
        line_req = []
        s = line.strip()
        if not s:
            continue
        if len(s) < 90 and PREFERRED_HEADER.search(s):
            section = "preferred"
        elif len(s) < 90 and REQUIRED_HEADER.search(s):
            section = "required"
        if NO_EXP_RE.search(s) and re.search(r"experience|years?", s, re.I):
            m = NO_EXP_RE.search(s)
            (preferred if section == "preferred" else required).append((0.0, s[max(0, m.start() - 40): m.end() + 60]))
        for m in YOE_RE.finditer(s):
            after = s[m.end(): m.end() + 110]
            before = s[max(0, m.start() - 60): m.start()]
            window = s[max(0, m.start() - 40): m.end() + 60]
            if NOT_EXPERIENCE.search(window):
                continue
            if not (EXP_AFTER.search(after) or EXP_BEFORE.search(before) or re.search(r"\bof\b", after[:6])):
                continue
            lo = _to_num(m.group(1))
            if lo > 15:  # "for more than 25 years" is company history, not a requirement
                continue
            # "5+ years (10+ preferred)": the preference in the brackets is about the other number, 5 is required
            tail = PREFERRED_ASIDE.sub(" ", s[m.end():])
            clause = _clause(s[:m.end()] + tail, m.start(), m.end())
            is_pref = section == "preferred" or bool(PREFERRED_INLINE.search(clause)) or \
                bool(IDEALLY_BEFORE.search(clause[:max(0, clause.find(m.group(0)))]))
            snippet = s[max(0, m.start() - 50): m.end() + 70].strip()
            (preferred if is_pref else line_req).append((lo, snippet))
        # "BS and 2+ years, or a Master's degree": the Master's alone is enough, so the line asks for no years
        # and so does "a related field (new graduates welcome), or 2+ years of applied research"
        if line_req and (MASTERS_INSTEAD.search(s) or GRADS_WELCOME.search(s)):
            line_req = []
        if line_req:
            required.append(min(line_req, key=lambda x: x[0]))
    # Every required line has to be met, so the bar is the highest one ("1+ yr Python" and "5+ yrs
    # engineering" means 5). A 0-year line means degree alternatives ("BS + 2 yrs, or MS + 0 yrs"),
    # where the lowest path counts.
    if required and any(lo == 0 for lo, _ in required):
        req = min(required, key=lambda x: x[0])
    else:
        req = max(required, key=lambda x: x[0]) if required else None
    pref = min(preferred, key=lambda x: x[0]) if preferred else None
    return (req[0] if req else None), (pref[0] if pref else None), (req[1] if req else (pref[1] if pref else ""))


def classify(job, gate: TitleGate) -> Verdict:
    v = _classify(job, gate)
    if v.keep:
        from .models import norm_company
        policy, quote = gate.policy.get(norm_company(job.company or ""), ("", ""))
        v.auth = work_auth_screen(job.title or "", job.description or "", job.sponsorship, policy, quote)
        if gate.work_auth and v.auth and v.auth[0] == "block":     # hide it (exclude_restricted: true)
            return Verdict(False, reason=v.auth[1], family=v.family, yoe_snippet=v.auth[2][:200])
        if not v.auth and getattr(job, "auth_note", ""):
            v.auth = ("mention", "sponsorship not verified", job.auth_note)
    return v


def auth_blocked(rec: dict, gate: TitleGate) -> bool:
    """A stored job record (data/jobs.json) that the F-1 / OPT screen hides: its company has a no-sponsorship
    policy, the scan marked it 🛑, Simplify says no sponsorship / citizens only, or its title says clearance.
    Used to clear existing records every scan, even ones whose source didn't answer this time."""
    if not gate.work_auth:
        return False
    from .models import norm_company
    from .workauth import TITLE
    if gate.policy.get(norm_company(rec.get("company") or ""), ("",))[0] == "none":
        return True
    if (rec.get("auth") or [""])[0] == "block":
        return True
    if rec.get("sponsorship") in ("Does Not Offer Sponsorship", "U.S. Citizenship is Required"):
        return True
    return bool(TITLE.search(rec.get("title") or ""))


def _classify(job, gate: TitleGate) -> Verdict:
    ok, reason, fams = gate.check(job.title, job.company)
    if not ok:
        return Verdict(False, reason=reason, family=fams)

    desc = job.description or ""
    title = job.title or ""
    if gate.work_auth:
        blocked = work_auth_block(title, desc, job.sponsorship)
        if blocked:
            return Verdict(False, reason=blocked[0], family=fams, yoe_snippet=blocked[1])
    if "internship" in fams:
        # 💼 kept unless the posting says the intern goes back to school afterwards
        m = gate.return_to_school.search(desc) if gate.return_to_school else None
        if m:
            s0 = max(0, m.start() - 60)
            return Verdict(False, reason="internship requires returning to school", family=fams,
                           yoe_snippet=desc[s0:m.end() + 60])
        v = Verdict(True, bucket="intern", family=fams, masters=bool(MASTERS_RE.search(title) or MASTERS_RE.search(desc)),
                    grad_signal="internship")
        if len(desc) < 250:
            v.warnings.append("return-to-school terms not checked (no description)")
        return v
    yoe_min, yoe_pref, snippet = extract_yoe(desc)
    masters = bool(MASTERS_RE.search(title) or MASTERS_RE.search(desc))
    phd = bool(PHD_RE.search(title) or PHD_RE.search(desc))

    grad_signal = ""
    if GRAD_TITLE.search(title):
        grad_signal = "title"
    elif job.via_simplify or job.grad_hint:
        grad_signal = "listed as new grad"
    elif GRAD_DESC.search(desc) and (yoe_min is None or yoe_min <= 1):
        grad_signal = "description"

    v = Verdict(True, family=fams, yoe_min=yoe_min, yoe_preferred=yoe_pref, yoe_snippet=snippet,
                masters=masters, phd=phd, grad_signal=grad_signal)

    if grad_signal:
        v.bucket = "masters" if masters else "grad"
        if yoe_min is not None and yoe_min >= 2:
            v.warnings.append(f"asks {yoe_min:g}+ yrs")
        if phd and not masters and re.search(r"ph\.?\s?d\.? (is )?required|requires? a ph\.?\s?d", desc, re.I):
            v.warnings.append("PhD required")
        return v

    if len(desc) < 250:
        return Verdict(False, reason="no description to verify YOE", family=fams)
    if (yoe_min is None or yoe_min <= 1) and yoe_pref is not None and yoe_pref > MAX_PREFERRED_YOE:
        return Verdict(False, reason=f"prefers {yoe_pref:g}+ yrs", family=fams, yoe_min=yoe_min,
                       yoe_preferred=yoe_pref, yoe_snippet=snippet)
    if yoe_min is None or yoe_min <= 1:
        senior_hits = {m.group(0).lower() for m in SENIOR_LANGUAGE.finditer(desc)}
        if len(senior_hits) >= 3 or SENIOR_HIRE.search(desc):
            return Verdict(False, reason="senior-leaning description", family=fams)
        v.bucket = "no_yoe"
        if senior_hits:
            v.warnings.append("senior-leaning wording")
        if yoe_pref is not None and yoe_pref >= 2:
            v.warnings.append(f"prefers {yoe_pref:g}+ yrs")
        return v
    rule = gate.rule_for(job.company)
    if rule and rule.get("max_yoe") is not None and yoe_min <= float(rule["max_yoe"]):
        v.bucket = "no_yoe"   # a company rule (USC) accepts a little experience: kept, with the ask shown
        v.warnings.append(f"asks {yoe_min:g}+ yrs")
        return v
    return Verdict(False, reason=f"requires {yoe_min:g}+ yrs", family=fams, yoe_min=yoe_min, yoe_snippet=snippet)


# 🔭 Board sweep roles come from companies nobody curated, so they need more than "no years stated":
# an engineering role noun, and a positive entry-level signal.
ROLE_NOUN = re.compile(r"\b(engineer\w*|developer|scientist|researcher|programmer|swe|sde|mts|"
                       r"member of (the )?technical staff|devops|sre|quant\w*|analyst|analytics|"
                       # "Software Development Intern" (Heartflow, SF) was dropped: "development" isn't "developer"
                       r"software development|machine learning|ml|ai|computer vision|data science)\b", re.I)
NOT_SOFTWARE_DEVELOPER = re.compile(r"\b(raw materials?|project|business|land|real estate|product|property|site|"
                                    r"community|fund|curriculum|talent|brand|market|residential)\s+developer", re.I)
# A title whose only engineering word is "AI", "ML", "analyst" and the like also needs to not be one of these:
# AI-training gig work, operations, sales, policy and product roles (Prolific's ~650 "AI Training" listings,
# Innodata's "Generative AI Associate", "AI Strategist" ... came in with "ai" on 2026-12-12).
STRONG_ROLE_NOUN = re.compile(r"\b(engineer\w*|developer|scientist|researcher|programmer|swe|sde|mts|"
                              r"member of (the )?technical staff|software development)\b", re.I)
NOT_ENGINEERING_ROLE = re.compile(r"\b(ai\s+train\w*|trainers?|participants?|contributor|annotat\w*|"
                                  r"generative ai associate|data entry|linguist|translator|coach|strateg\w*|"
                                  r"specialist|operations|program officer|product manag\w*|product builder|founder|"
                                  r"implementation|investment banking|privacy|storyteller|general interest|"
                                  r"biologist|reviewer|sales|marketing|recruit\w*|counsel|attorney)\b", re.I)
JUNIOR_TITLE = re.compile(r"\b(i|1|associate|junior|jr\.?|entry[- ]level|early[- ]career|new[- ]grad\w*|"
                          r"graduate|university|campus)\b", re.I)


def sweep_gate(title: str, v: Verdict, tier: Optional[str] = None):
    """(ok, reason) for a kept verdict on a role only the board sweep found. A California role (Bay Area or the
    rest of the state) needs only an engineering title, as at a listed company: classify() has already dropped
    senior and 2+ years roles, and a plain "Software Engineer" in SF with no years stated must not be lost
    (Padlet's SF Fullstack role was, 2026-12-11)."""
    if not ROLE_NOUN.search(title or "") or NOT_SOFTWARE_DEVELOPER.search(title or ""):
        return False, "sweep: not an engineering title"
    if not STRONG_ROLE_NOUN.search(title or "") and NOT_ENGINEERING_ROLE.search(title or ""):
        return False, "sweep: not an engineering title"
    if tier in ("bay", "ca"):
        return True, ""
    # Texas and US-remote: a real engineering / science title whose description asks for no 2+ years
    if tier in ("tx", "remote_us") and v.bucket == "no_yoe" and STRONG_ROLE_NOUN.search(title or ""):
        return True, ""
    if v.bucket in ("grad", "masters", "intern"):
        return True, ""
    if v.yoe_min is not None and v.yoe_min <= 1:
        return True, ""
    if JUNIOR_TITLE.search(title or ""):
        return True, ""
    return False, "sweep: no entry-level signal"
