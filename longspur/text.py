"""HTML -> readable plain text, keeping line structure so section headers survive."""
from __future__ import annotations

import html
import re

from bs4 import BeautifulSoup

_BLOCK = ["p", "div", "li", "ul", "ol", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section"]


def html_to_text(raw: str) -> str:
    if not raw:
        return ""
    if "&lt;" in raw and "<" not in raw:
        raw = html.unescape(raw)
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCK):
        if tag.name == "li":
            tag.insert_before("\n• ")
        else:
            tag.insert_before("\n")
        tag.insert_after("\n")
    text = soup.get_text()
    text = html.unescape(text).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    out, blank = [], False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
            continue
        out.append(ln)
        blank = False
    return "\n".join(out).strip()


# Text that is page chrome, not a posting: a JavaScript shell, a browser warning, a sign-in wall or a redirect page.
_SHELL = re.compile(
    r"unsupported browser|enable javascript|javascript (?:is )?(?:required|disabled)|federation redirector|"
    r"please (?:sign|log) in to (?:view|continue)|page (?:not found|you requested)|this job (?:is no longer|has been) "
    r"(?:available|filled|closed)|no longer accepting applications", re.I)
# Words almost every real posting uses at least a few of.
_JOB_WORDS = re.compile(
    r"\b(?:experience|responsibilit\w*|qualifications?|requirements?|skills?|degree|bachelor\w*|master\w*|"
    r"you will|you'll|we are|we're|team|role|position|candidates?|preferred|required|benefits|salary|"
    r"develop\w*|design\w*|build\w*|work with|collaborat\w*|knowledge of|ability to)\b", re.I)
MIN_DESCRIPTION = 300


def readable_description(text: str) -> bool:
    """True when `text` is a real job description we can score against.

    False for nothing at all, a page title ("Oracle", "BambooHR", "Verisk Careers | Verisk"), a 256-character feed
    teaser, a browser warning or sign-in shell, or a list of menu bullets ("•  • on  • :  •"). A job whose text
    fails this is shown as ❓ (match unknown) instead of getting a low, title-only score.
    """
    t = (text or "").strip()
    if len(t) < MIN_DESCRIPTION:
        return False
    words = re.findall(r"[A-Za-z][A-Za-z'’-]+", t)
    if len(words) < 60:                           # bullets, punctuation and numbers with hardly any words
        return False
    if _SHELL.search(t[:600]) and len(t) < 3000:   # a warning page, not a posting that mentions one
        return False
    return len(set(m.lower() for m in _JOB_WORDS.findall(t))) >= 3
