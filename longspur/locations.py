"""Decide whether a posting's location is Bay Area, elsewhere in California, Texas, remote-US, or out of scope."""
from __future__ import annotations

import re
from typing import Iterable, Optional

BAY = "bay"
CA = "ca"
TX = "tx"
REMOTE_US = "remote_us"
US_PAY = "us_pay"            # elsewhere in the US, kept by the 💵 $100k+ rule (never returned by classify())
US_GRAD = "us_grad"          # elsewhere in the US, kept by the 🗽 new-grad rule (never returned by classify())
RANK = {BAY: 4, CA: 3, TX: 2, REMOTE_US: 1, US_PAY: 0.5, US_GRAD: 0.4, None: 0}

BAY_AREA_CITIES = [
    "san francisco", "south san francisco", "oakland", "berkeley", "emeryville", "san jose",
    "palo alto", "east palo alto", "mountain view", "sunnyvale", "santa clara", "menlo park", "redwood city",
    "redwood shores", "cupertino", "milpitas", "los gatos", "los altos", "san mateo", "foster city",
    "burlingame", "san bruno", "millbrae", "daly city", "pleasanton", "walnut creek", "hayward",
    "livermore", "san ramon", "san leandro", "san carlos", "half moon bay", "morgan hill",
    "gilroy", "scotts valley", "petaluma", "san rafael", "novato", "sausalito", "mill valley",
    "napa", "santa rosa", "vallejo", "moffett field", "silicon valley", "bay area", "sf bay", "stanford",
]
# City names that also exist outside California: only count them with an explicit CA marker.
AMBIGUOUS_BAY = ["brisbane", "saratoga", "danville", "santa cruz", "alameda", "fremont", "dublin", "newark", "union city", "belmont", "campbell", "concord", "richmond", "albany"]

OTHER_CA_CITIES = [
    "los angeles", "santa monica", "culver city", "playa vista", "venice, ca", "marina del rey", "el segundo",
    "hawthorne", "torrance", "long beach", "pasadena", "glendale", "burbank", "irvine", "costa mesa",
    "newport beach", "santa ana", "anaheim", "orange county", "san diego", "carlsbad", "la jolla", "sorrento valley",
    "sacramento", "davis", "fresno", "santa barbara", "goleta", "san luis obispo", "riverside", "thousand oaks",
    "westlake village", "calabasas", "woodland hills", "agoura hills", "lake forest", "aliso viejo", "san clemente",
    "redondo beach", "manhattan beach", "inglewood", "camarillo", "oxnard", "ventura", "bakersfield", "rancho cucamonga",
    "palmdale", "lancaster, ca", "mojave", "vandenberg", "chula vista", "oceanside", "escondido", "temecula", "rocklin",
    "roseville", "folsom", "el dorado hills", "monterey", "salinas", "merced", "stockton", "modesto", "chico",
]

TX_CITIES = [
    "austin", "round rock", "cedar park", "georgetown, tx", "pflugerville", "san marcos", "dallas", "fort worth",
    "plano", "frisco", "irving", "richardson", "addison", "arlington, tx", "garland", "mckinney", "allen, tx",
    "carrollton", "lewisville", "denton", "las colinas", "southlake", "westlake, tx", "grapevine", "coppell",
    "houston", "the woodlands", "sugar land", "katy", "spring, tx", "pasadena, tx", "pearland", "league city",
    "webster, tx", "clear lake", "galveston", "san antonio", "new braunfels", "el paso", "college station",
    "bryan, tx", "waco", "lubbock", "corpus christi", "mcallen", "brownsville", "midland, tx", "odessa, tx",
    "starbase", "boca chica", "tyler, tx", "killeen", "temple, tx", "amarillo", "beaumont", "dfw",
]
TX_MARKER = re.compile(r"(\btexas\b|,\s*tx\b|\btx\s*,|\bus-tx\b|\btx-\w|^tx$|\(tx\))", re.I)
# Texas city names that also exist in other states: count them only next to a TX marker.
AMBIGUOUS_TX = ["arlington", "plano", "irving", "richardson", "frisco", "allen", "spring", "temple", "tyler", "midland",
                "odessa", "katy", "georgetown", "webster", "bryan", "pasadena", "westlake"]

CA_MARKER = re.compile(r"(california|\bcalif\b|(?:^|[\s,\-/(|])ca(?:$|[\s,\-/)|0-9])|\bus-ca\b|\bca-\w)", re.I)
NON_US = re.compile(
    r"\b(canada|ontario|toronto|vancouver|montreal|quebec|british columbia|alberta|calgary|ottawa|waterloo|"
    r"costa rica|mexico|ireland|united kingdom|\buk\b|india|germany|france|spain|portugal|poland|"
    r"netherlands|singapore|japan|china|korea|taiwan|australia|brazil|argentina|israel|philippines|vietnam|"
    r"london|england|scotland|europe|emea|apac|latam|south america|latin america|amsterdam|berlin|munich|zurich|"
    r"switzerland|sweden|stockholm|denmark|copenhagen|norway|finland|belgium|austria|italy|milan|czech|prague|"
    r"romania|hungary|ukraine|greece|turkey|uae|dubai|saudi|egypt|nigeria|lagos|kenya|south africa|pakistan|"
    r"bangladesh|sri lanka|indonesia|malaysia|thailand|hong kong|new zealand|chile|colombia|bogota|peru|"
    r"sao paulo|buenos aires|bangalore|bengaluru|hyderabad|pune|chennai|tel aviv|seoul|tokyo|beijing|shanghai|"
    r"shenzhen|sydney|melbourne|uruguay|estonia|lithuania|latvia|serbia|croatia|bulgaria|cyprus|luxembourg)\b",
    re.I,
)
US_REMOTE = re.compile(r"\bremote\b", re.I)
US_MARK = re.compile(r"\b(us|u\.s\.|usa|united states|north america|americas|anywhere)\b", re.I)
OTHER_STATE = re.compile(
    r",\s*(al|ak|az|ar|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|"
    r"oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy|dc)\b",
    re.I,
)


def _has(text: str, needle: str) -> bool:
    return re.search(r"(?<![a-z])" + re.escape(needle), text) is not None


def classify_one(loc: str) -> Optional[str]:
    t = (loc or "").lower().strip()
    if not t:
        return None
    has_ca_marker = bool(CA_MARKER.search(t))
    foreign = bool(NON_US.search(t))
    # "San Jose, Costa Rica", "Toronto, CA" and friends; "Pittsburgh, San Mateo, Bengaluru" still names a CA office.
    ca_city = any(_has(t, c) for c in BAY_AREA_CITIES + OTHER_CA_CITIES if c not in ("san jose", "davis", "riverside"))
    if foreign and not ("california" in t or "bay area" in t or ca_city):
        return None
    if (any(_has(t, c) for c in BAY_AREA_CITIES) or re.search(r"\bsf\b", t)) and not OTHER_STATE.search(t):
        return BAY
    if any(_has(t, c) for c in AMBIGUOUS_BAY) and has_ca_marker and not OTHER_STATE.search(t):
        return BAY
    if any(_has(t, c) for c in OTHER_CA_CITIES) and not OTHER_STATE.search(t):
        return CA
    if has_ca_marker and not OTHER_STATE.search(t):
        return CA
    if _texas(t):
        return TX
    if US_REMOTE.search(t) and (US_MARK.search(t) or t.strip() in ("remote", "remote - remote", "fully remote")):
        return REMOTE_US
    return None


def _texas(t: str) -> bool:
    if TX_MARKER.search(t):
        return True
    unambiguous = [c for c in TX_CITIES if c.split(",")[0] not in AMBIGUOUS_TX]
    return any(_has(t, c) for c in unambiguous) and not OTHER_STATE.search(t.replace(", tx", ""))


def classify(locations: Iterable[str]) -> Optional[str]:
    best, bare_remote, foreign = None, False, False
    for loc in locations:
        # Several sources pack multiple sites into one string.
        for part in [*re.split(r";|\||\n| / | or |•", loc or ""), loc]:
            c = classify_one(part)
            t = (part or "").lower()
            foreign = foreign or (bool(NON_US.search(t)) and c is None)
            if c == REMOTE_US and not US_MARK.search(t):
                bare_remote = True
                continue
            if RANK[c] > RANK[best]:
                best = c
    # A bare "Remote" is the US only when no other site is abroad ("London" + "Remote" is a UK role).
    if best is None and bare_remote and not foreign:
        best = REMOTE_US
    return best


def wanted(tier: Optional[str], profile: dict) -> bool:
    cfg = profile.get("locations", {})
    if tier == BAY:
        return True
    if tier == CA:
        return bool(cfg.get("include_rest_of_california", True))
    if tier == TX:
        return bool(cfg.get("include_texas", False))
    if tier == REMOTE_US:
        return bool(cfg.get("include_remote_us", False))
    return False


US_STATE_NAME = re.compile(
    r"\b(alabama|alaska|arizona|arkansas|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|illinois|"
    r"indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|mississippi|missouri|"
    r"montana|nebraska|nevada|new hampshire|new jersey|new mexico|new york|north carolina|north dakota|ohio|"
    r"oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|utah|vermont|virginia|"
    r"washington|west virginia|wisconsin|wyoming|district of columbia)\b|\b(nyc|seattle|boston|chicago|denver|"
    r"atlanta|pittsburgh|philadelphia|miami|salt lake city|phoenix|raleigh|ann arbor|detroit|minneapolis)\b",
    re.I,
)


def high_pay_cfg(profile: dict) -> dict:
    cfg = (profile.get("locations", {}) or {}).get("us_high_pay") or {}
    return cfg if cfg.get("enabled") else {}


def us_wide(company: str, profile: dict) -> bool:
    """FAANG+ under the 💵 rule: crawl and keep their roles anywhere in the US."""
    from .render import is_faang
    cfg = high_pay_cfg(profile)
    return bool(cfg.get("assume_faang", True) and cfg and company and is_faang(company, profile))


def high_pay_ok(company: str, locations, salary: str, description: str, profile: dict) -> bool:
    """A US role outside CA / TX / remote-US that the 💵 rule keeps: FAANG+, or posted pay reaching min_salary."""
    cfg = high_pay_cfg(profile)
    if not cfg or not is_us(locations):
        return False
    if us_wide(company, profile):
        return True
    from .skills import parse_salary
    _, hi = parse_salary(salary, description)
    return bool(hi and hi >= int(cfg.get("min_salary", 100000)))


def is_us(locations: Iterable[str]) -> bool:
    """Any US location at all (used for the nationwide comparison pool in the skills report)."""
    locations = list(locations or [])
    if classify(locations):                              # CA / TX / remote-US (a bare "Remote" only without sites abroad)
        return True
    for raw in locations:
        t = (raw or "").lower()
        if not t or (NON_US.search(t) and "united states" not in t):
            continue
        if OTHER_STATE.search(t) or US_STATE_NAME.search(t) or US_MARK.search(t):
            return True
    return False


# 🗽 Explicit new-grad wording. Narrower than classify.GRAD_TITLE on purpose: "junior", "Engineer I" or "entry level"
# alone don't count, the posting has to say it is hiring new / recent / university graduates.
NEW_GRAD_TITLE = re.compile(
    r"\b(new grad\w*|new college grad\w*|ncg|university grad\w*|college grad\w*|recent grad\w*|early[- ]career|"
    r"class of 20\d\d|20\d\d (start|grad\w*)|university (hire|program|recruit\w*))\b", re.I)
NEW_GRAD_DESC = re.compile(
    r"\b(new grad(uate)?s?|new college grad(uate)?s?|recent (college |university )?grad(uate)?s?|"
    r"university grad(uate)?s?|college grad(uate)?s?|class of 20\d\d)\b", re.I)


# 🗽 Searches run US-wide at career sites crawled only for CA / TX (jibe, Eightfold PCSX), so their new-grad roles
# in other states are found too; the prefilter keeps only titles that say new grad / early career.
NEW_GRAD_QUERIES = ("new grad", "early career", "university graduate", "college graduate")


def new_grad_cfg(profile: dict) -> dict:
    cfg = (profile.get("locations", {}) or {}).get("us_new_grad") or {}
    return cfg if cfg.get("enabled") else {}


def us_pool_on(profile: dict) -> bool:
    """Collect US roles outside CA / TX / remote at all: either the 💵 or the 🗽 rule can keep them."""
    return bool(high_pay_cfg(profile) or new_grad_cfg(profile))


def new_grad_says(title: str, description: str = "", listed: bool = False) -> bool:
    """The title or posting explicitly targets new grads, or a new-grad board (Simplify New-Grad) lists it."""
    return bool(listed or NEW_GRAD_TITLE.search(title or "") or NEW_GRAD_DESC.search(description or ""))


def new_grad_ok(job, profile: dict) -> bool:
    """A US role outside CA / TX / remote-US that the 🗽 rule keeps: the posting says it is for new grads."""
    if not new_grad_cfg(profile) or not is_us(job.locations):
        return False
    return new_grad_says(job.title, job.description, bool(job.via_simplify or job.grad_hint))


def us_tier(job, profile: dict):
    """US_PAY (💵 $100k+ / FAANG+), else US_GRAD (🗽 new grad), else None (drop)."""
    if high_pay_ok(job.company, job.locations, job.salary, job.description, profile):
        return US_PAY
    if new_grad_ok(job, profile):
        return US_GRAD
    return None


# 🌇 Los Angeles area: LA County plus Ventura County's Conejo Valley. Still the "ca" tier (same filters and ranking);
# only the README icon and the 🌇 section / lists/LA.md use it.
LA_AREA = [
    "los angeles", "santa monica", "long beach", "culver city", "playa vista", "venice", "marina del rey", "el segundo",
    "hawthorne", "torrance", "pasadena", "glendale", "burbank", "manhattan beach", "redondo beach", "hermosa beach",
    "inglewood", "carson", "gardena", "lawndale", "west hollywood", "hollywood", "beverly hills", "century city",
    "woodland hills", "calabasas", "sherman oaks", "studio city", "north hollywood", "van nuys", "chatsworth",
    "canoga park", "westlake village", "thousand oaks", "agoura hills", "downey", "cerritos", "san pedro", "wilmington",
    "el monte", "alhambra", "monrovia", "arcadia", "irwindale", "santa clarita", "valencia", "palmdale", "lancaster, ca",
    "westwood", "playa del rey", "silver lake", "echo park", "dtla", "commerce, ca", "vernon, ca", "camarillo",
]


def is_la(locations: Iterable[str]) -> bool:
    """Any listed site is in the LA area (and in California, so Glendale AZ or Pasadena TX don't count)."""
    for raw in locations or []:
        for part in [*re.split(r";|\||\n| / | or |•", raw or ""), raw]:
            t = (part or "").lower()
            if classify_one(part) in (CA, BAY) and any(_has(t, c) for c in LA_AREA):
                return True
            if re.search(r"\bla\b", t) and CA_MARKER.search(t) and not OTHER_STATE.search(t):
                return True
    return False
