"""Work-authorization screen: roles an F-1 / OPT candidate cannot take.

A posting is dropped when it requires U.S. citizenship (or "U.S. person" status under ITAR/EAR, or a green card),
a security clearance (only U.S. citizens can hold one), or says it will not sponsor a visa now or in the future.
Postings that say nothing about it stay in. Read sentence by sentence; EEO boilerplate ("without regard to
... citizenship status") never counts. config: profile.yaml -> work_authorization.
"""
import re
_US = r"(?:u\.?\s?s\.?(?:a\.?)?|united states|american)"
CITIZEN = re.compile(
    rf"(?:must|shall|need to|required to|requires? (?:that )?(?:you|candidates?|applicants?) (?:to )?)\s+(?:be|hold|have|possess)\s+(?:an?\s+)?(?:active\s+)?{_US}\s+(?:citizen(?:ship)?|person)"
    rf"|{_US}\s+citizenship\s+(?:is\s+)?(?:required|mandatory|a must|needed|is a requirement)"
    rf"|(?:requires?|requiring)\s+{_US}\s+citizenship"
    rf"|{_US}\s+citizens?\s+only(?!\s+requirements)|only\s+{_US}\s+citizens"
    rf"|open (?:only )?to {_US} citizens"
    rf"|(?:citizenship|be a citizen)[^.\n]{{0,25}}\b(?:is )?(?:required|mandatory)\b"
    rf"|{_US}\s+person\s+(?:status\s+)?(?:is\s+)?(?:required|as defined)"
    rf"|(?:must|required to) (?:qualify as|be) an? {_US} person"
    rf"|(?:citizens?|permanent residents?|green card holders?)\s+(?:only|are eligible)\b(?!\s+requirements)",
    re.I)
CLEARANCE = re.compile(
    r"(?:must|required to|requires?|requirement|need to|ability to|able to|eligib\w+ to|willing(?:ness)? to)[^.\n]{0,40}"
    r"(?:obtain|hold|have|possess|maintain|acquire)[^.\n]{0,30}"
    r"(?:security clearance|secret clearance|top secret|ts/sci|ts\s*/\s*sci|dod clearance|government clearance|public trust clearance|clearance)"
    r"|(?:active|current|existing)\s+(?:dod\s+|government\s+|u\.?s\.?\s+)?(?:secret|top secret|ts/sci|ts|security)\s+clearance\b"
    r"|(?:security |secret |top secret |ts/sci )?clearance\s+(?:is\s+)?(?:required|mandatory)\b(?![^.\n]{0,25}:\s*(?:none|no\b|n/?a|not applicable|naci))"
    r"|\b(?:ts/sci|top secret/sci)\b(?![^.\n]{0,40}\b(?:preferred|a plus|desired|bonus|nice)\b)",
    re.I)
NO_SPONSOR = re.compile(
    r"(?:unable|not able|will not|won't|cannot|can't|do not|does not|don't|doesn't|are not able|is not able|not)\s+(?:to\s+)?(?:currently\s+)?"
    r"(?:offer|provide|support|sponsor|consider)\w*\s*(?:any\s+|employment\s+|work\s+|h-?1b\s+|immigration\s+|visa\s+)*(?:visa\s+)?(?:sponsorship|sponsor|visas?)"
    r"|(?:visa|immigration|employment|h-?1b)\s+sponsorship\s+(?:is\s+)?(?:not\s+(?:available|offered|provided|possible)|unavailable)"
    r"|sponsorship\s+(?:is\s+)?(?:not\s+(?:available|offered|provided|possible)|unavailable)"
    r"|\bno\s+(?:visa\s+|h-?1b\s+|immigration\s+)?sponsorship\b"
    r"|(?:will not|won't|cannot|can't|is not|are not|not)\s+be\s+(?:providing|offering|able to (?:provide|offer|support|sponsor))\s+(?:any\s+)?(?:visa\s+|immigration\s+|employment\s+|h-?1b\s+)*(?:sponsorship|sponsor|visas?)"
    r"|(?:not|un)(?:\s+)?(?:eligible|available)\s+for\s+(?:[\w-]+\s+){0,3}sponsorship"
    r"|(?:will not|won't|cannot|can't|unable to|do not|does not|not able to|are not able to)\s+sponsor\b"
    r"|without\s+(?:the\s+)?(?:need\s+(?:for|of)\s+)?(?:current\s+or\s+future\s+|now\s+or\s+in\s+the\s+future\s+)?(?:employer\s+|company\s+|visa\s+|employment\s+|h-?1b\s+)*sponsorship"
    r"|(?:not|never)\s+(?:require|need)\s+(?:current\s+or\s+future\s+|now\s+or\s+in\s+the\s+future\s+)?(?:visa\s+|employer\s+|employment\s+)?sponsorship"
    r"|sponsorship\s+(?:now\s+or\s+in\s+the\s+future|currently\s+or\s+in\s+the\s+future)[^.\n]{0,40}(?:not|unable|will not)",
    re.I)
# lines that only say the company does NOT discriminate by citizenship (EEO boilerplate)
EEO = re.compile(r"without regard to|regardless of|discriminat|equal opportunity|protected (?:veteran|characteristic)|e-verify", re.I)
NEG_CLEAR = re.compile(r"\b(?:no|not|does not|doesn't)\s+(?:require|need)\w*\s+(?:a\s+)?(?:security\s+)?clearance|clearance\s+(?:is\s+)?not\s+required|preferred|a plus|nice to have|desired|bonus", re.I)
TITLE = re.compile(r"\b(?:ts/sci|ts\s*/\s*sci|top secret|secret clearance|clearance required|cleared|w/\s*clearance|with clearance|polygraph|ci poly|fs poly|u\.?s\.? citizen)\b", re.I)

def _sentences(text):
    text = re.sub(r":[ \t]*\n+[ \t]*", ": ", text or "")      # "Clearance required for start:\nNone" is one line
    # don't split inside "U.S." / "U.S.A." / "e.g." ("Must be a U.S. citizen" is one sentence)
    for s in re.split(r"(?<!\bu\.s\.)(?<!\.s\.a\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s+|\n+", text or "", flags=re.I):
        if s.strip():
            yield s.strip()

def block(title: str, desc: str, sponsorship: str = ""):
    """(reason, evidence) when the role is closed to an F-1/OPT candidate, else None."""
    if sponsorship == "U.S. Citizenship is Required":
        return "requires US citizenship", "Simplify: U.S. Citizenship is Required"
    if sponsorship == "Does Not Offer Sponsorship":
        return "no visa sponsorship", "Simplify: Does Not Offer Sponsorship"
    if TITLE.search(title or ""):
        return "requires US citizenship", "title: " + TITLE.search(title).group(0)
    for s in _sentences(desc):
        if EEO.search(s) and not re.search(r"\bmust\b|\brequired\b", s, re.I):
            continue
        if CITIZEN.search(s):
            return "requires US citizenship", s[:200]
        m = CLEARANCE.search(s)
        if m and not NEG_CLEAR.search(s):
            return "requires security clearance (US citizens only)", s[:200]
        if NO_SPONSOR.search(s) and not re.search(r"export licen[cs]e", s, re.I) and not re.search(r"\b(?:we|will|do|can|happy to|able to)\s+(?:offer|provide|sponsor)\w*\s+(?:visa\s+)?sponsorship\b(?![^.]{0,20}\bnot\b)", s, re.I) \
                and not re.search(r"sponsorship (?:is )?(?:available|offered|provided)\b", s, re.I):
            return "no visa sponsorship", s[:200]
    return None


# ❗ softer mentions: the posting talks about sponsorship / citizenship / export control without a clear "no".
MENTION = re.compile(
    r"\bsponsorships?\b|(?:visa|immigration|h-?1b|work|employment)\s+sponsor\w*|sponsor\w*\s+(?:a\s+|your\s+)?(?:visas?|h-?1b|immigration|work)|"
    r"\bvisas?\b|h-?1b|green card|permanent resident|citizen(?:ship)?s?\b|"
    r"{_US}\s+persons?\b|\bitar\b|\bear\b|export[- ]control\w*|security clearance|\bclearance\b".replace("{_US}", _US),
    re.I)
POSITIVE = re.compile(r"\b(?:we|will|can|happy to|able to|do)\s+(?:offer|provide|support|sponsor)\w*\b(?![^.]{0,25}\bnot\b)"
                      r"|sponsorship (?:is )?(?:available|offered|provided)\b|support (?:opt|h-?1b)", re.I)


def mention(title: str, desc: str):
    """The first sentence that talks about sponsorship / citizenship / clearance / export control but isn't a clear
    block (block() decides those) and isn't EEO boilerplate or an offer to sponsor. None when the posting is silent."""
    for s in _sentences(desc):
        if EEO.search(s) and not re.search(r"\bmust\b|\brequired\b", s, re.I):
            continue
        if len(s.split()) <= 5 and re.search(r"visa|sponsor", s, re.I) and not re.search(r"\bno\b|not|n't", s, re.I):
            continue                                # "- Visa sponsorships" in a list of perks
        if re.search(r"(?:company|employer)[- ]sponsored|sponsor(?:ed|s)? (?:benefits|events?|plans?|insurance)", s, re.I) \
                and not re.search(r"visa|immigration|h-?1b", s, re.I):
            continue
        if MENTION.search(s) and not POSITIVE.search(s) and not NEG_CLEAR.search(s):
            return s[:200]
    return None


def screen(title: str, desc: str, sponsorship: str = "", company_policy: str = "", policy_quote: str = ""):
    """('block' | 'mention', reason, evidence) or None.
    company_policy is companies.yaml -> sponsorship: none, for companies whose feeds cut the description short
    (IBM's API sends a 256-character teaser) but whose postings are known to say they won't sponsor."""
    b = block(title, desc, sponsorship)
    if b:
        return "block", b[0], b[1]
    if company_policy == "none":
        return "block", "no visa sponsorship", policy_quote or "company policy (companies.yaml): its postings say no sponsorship"
    m = mention(title, desc)
    return ("mention", "mentions sponsorship / citizenship", m) if m else None
