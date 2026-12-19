import asyncio
import hashlib
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse, parse_qs, urlencode, urlunparse
import httpx
from bs4 import BeautifulSoup

from ..database import db, merge_effective_preferences, unpack_preferences, utc_now
from ..services.resume_parser import COMMON_SKILLS

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}

EXPIRED_MARKERS = [
    "no longer accepting applications",
    "this job has expired",
    "position has been filled",
    "job is closed",
    "listing has expired",
]


def _extract_skills_from_text(text: str) -> List[str]:
    low = text.lower()
    found = []
    for s in COMMON_SKILLS:
        pat = r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9])"
        if re.search(pat, low):
            found.append(s)
    return found[:15]


def _extract_experience_from_text(text: str) -> str:
    m = re.search(r"\b(\d+\s*[-–to]+\s*\d+\s*\+?\s*years?|\d+\+\s*years?|entry[\s\-]level|freshers?|internships?|intern)\b", text, re.I)
    return m.group(0).strip() if m else ""


def _infer_work_mode(text: str, location: str) -> str:
    loc_low = (location or "").lower()
    txt_low = (text or "").lower()
    if "remote" in loc_low or "work from home" in f"{loc_low} {txt_low}":
        return "Remote"
    if "hybrid" in loc_low or re.search(r"\bhybrid\b", txt_low[:800]):
        return "Hybrid"
    # Only treat JD text as remote when it isn't a negative phrase ("no remote", "not remote")
    if re.search(r"(?<!no\s)(?<!not\s)\bremote(?:ly)?\b", txt_low[:800]):
        return "Remote"
    if location:
        return "Onsite"
    return "Unspecified"


TRACKING_QUERY_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "trk", "trkinfo", "ref", "referer", "referrer", "source", "gh_src",
    "currentjobid", "eflip", "originalreferer",
}


def _canonical_url(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw)
        qs = parse_qs(parsed.query, keep_blank_values=False)
        kept = {k: v for k, v in qs.items() if k.lower() not in TRACKING_QUERY_PARAMS}
        clean_q = urlencode(sorted(kept.items()), doseq=True)
        clean_path = parsed.path.rstrip("/") or "/"
        return urlunparse((
            parsed.scheme.lower() or "https",
            parsed.netloc.lower(),
            clean_path,
            "",
            clean_q,
            "",
        ))
    except Exception:
        return raw.split("?")[0].split("#")[0].rstrip("/").lower()


def _make_external_id(title: str, company: str, url: str) -> str:
    canon = _canonical_url(url)
    norm_t = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    norm_c = re.sub(r"[^a-z0-9]+", " ", (company or "").lower()).strip()
    norm = f"{norm_t}|{norm_c}|{canon}"
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


def _job_dedup_keys(title: str, company: str, location: str, url: str) -> Tuple[str, str]:
    canon = _canonical_url(url)
    norm_t = re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    norm_c = re.sub(r"[^a-z0-9]+", " ", (company or "").lower()).strip()
    norm_l = re.sub(r"[^a-z0-9]+", " ", (location or "").lower()).strip()
    return canon, f"{norm_t}|{norm_c}|{norm_l}"


def _is_within_days(posted_date: str, days: int) -> bool:
    if not days or days <= 0:
        return True
    pd = (posted_date or "").strip()
    if not pd:
        return False
    low = pd.lower()
    if any(k in low for k in ("today", "just now", "hour", "recent")):
        return True
    m_days = re.search(r"(\d+)\s*day", low)
    if m_days:
        return int(m_days.group(1)) <= days
    try:
        dt = datetime.fromisoformat(pd[:10]).replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt) <= timedelta(days=days)
    except Exception:
        return True


def _check_expired(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in EXPIRED_MARKERS)


def classify_freshness(posted_date: str) -> Tuple[str, Optional[float]]:
    """Classify posting date into exact V2 freshness buckets without conflating discovery time."""
    raw = (posted_date or "").strip()
    if not raw:
        return "Posting date unavailable", None
    low = raw.lower()
    if any(k in low for k in ("just now", "today", "0 day", "minute", "min ago", "few seconds")):
        return "Posted within the last 24 hours", 2.0
    m_hr = re.search(r"(\d+)\s*(?:hr|hour)", low)
    if m_hr:
        hrs = float(m_hr.group(1))
        if hrs <= 24:
            return "Posted within the last 24 hours", hrs
        return "Posted within the last 3 days", hrs
    if "yesterday" in low:
        return "Posted within the last 24 hours", 24.0
    m_days = re.search(r"(\d+)\s*day", low)
    if m_days:
        d = int(m_days.group(1))
        hrs = float(d * 24)
        if d <= 1:
            return "Posted within the last 24 hours", hrs
        if d <= 3:
            return "Posted within the last 3 days", hrs
        if d <= 7:
            return "Posted within the last 7 days", hrs
        if d <= 15:
            return "Posted within the last 15 days", hrs
        if d <= 30:
            return "Posted within the last 30 days", hrs
        return "Older than 30 days", hrs
    m_wk = re.search(r"(\d+)\s*week", low)
    if m_wk:
        d = int(m_wk.group(1)) * 7
        hrs = float(d * 24)
        if d <= 7:
            return "Posted within the last 7 days", hrs
        if d <= 15:
            return "Posted within the last 15 days", hrs
        if d <= 30:
            return "Posted within the last 30 days", hrs
        return "Older than 30 days", hrs
    if "recent" in low:
        return "Posted within the last 7 days", 72.0
    try:
        iso_part = raw[:19] if len(raw) >= 19 and "T" in raw else raw[:10]
        dt = datetime.fromisoformat(iso_part.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        hrs = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0)
        if hrs <= 24:
            return "Posted within the last 24 hours", round(hrs, 1)
        if hrs <= 72:
            return "Posted within the last 3 days", round(hrs, 1)
        if hrs <= 7 * 24:
            return "Posted within the last 7 days", round(hrs, 1)
        if hrs <= 15 * 24:
            return "Posted within the last 15 days", round(hrs, 1)
        if hrs <= 30 * 24:
            return "Posted within the last 30 days", round(hrs, 1)
        return "Older than 30 days", round(hrs, 1)
    except Exception:
        return "Posting date unavailable", None


def analyze_experience_eligibility(title: str, desc: str, exp_req: str = "") -> Dict[str, Any]:
    """Detects nuanced fresher eligibility vs mandatory experience without blind rejection or substring 'internal' false positives."""
    t_low = (title or "").lower().strip()
    combo = f"{title} {exp_req} {desc[:2500]}".lower()
    senior_title = any(
        re.search(r"\b" + re.escape(k) + r"\b", t_low)
        for k in (
            "senior", "sr", "staff", "principal", "distinguished", "fellow", "lead", "architect", "manager",
            "deputy manager", "assistant manager", "director", "vp", "avp", "svp", "evp", "head",
            "chief", "coo", "ceo", "cto", "partner",
            "sde ii", "sde-ii", "sde 2", "sde-2", "sde iii", "sde-iii", "sde 3", "sde-3", "sde iv", "sde 4",
            "swe ii", "swe-ii", "swe 2", "swe iii", "swe-iii", "swe 3",
            "engineer ii", "engineer iii", "engineer iv", "engineer 3", "engineer 4",
            "developer iii", "developer iv", "analyst iii", "specialist iii",
            "l5", "l6", "l7", "e5", "e6", "ic4", "ic5", "ic6",
        )
    )
    has_intern_word = bool(re.search(r"\bintern(?:ship|ships|s)?\b", combo))
    has_intern_title = bool(re.search(r"\bintern(?:ship|ships)?\b", t_low))
    has_intern_exp = bool(re.search(r"\bintern(?:ship|ships)?\b", (exp_req or "").lower()))

    freshers_can_apply = (not senior_title) and (
        any(
            k in combo
            for k in (
                "freshers can apply",
                "fresher welcome",
                "freshers are welcome",
                "freshers eligible",
                "open to freshers",
                "new grad",
                "graduate trainee",
                "entry level",
                "entry-level",
                "0-1 year",
                "0 - 1 year",
                "0-2 year",
                "0 - 2 year",
                "0 to 1 year",
                "0 to 2 year",
                "associate",
                "junior",
            )
        )
        or has_intern_word
    )
    intern_to_ft = any(k in combo for k in ("ppo", "internship to full-time", "intern-to-hire", "full-time conversion", "pre-placement offer"))
    training_provided = any(k in combo for k in ("training provided", "paid training", "mentorship program", "bootcamp"))
    immediate_joiner = any(k in combo for k in ("immediate joiner", "join immediately", "immediate start"))

    mandatory_years = 0.0
    preferred_years = ""
    mandatory_str = ""

    m_mand = re.search(
        r"(?:minimum|at least|required|mandatory|must have)\s*(?:of\s*)?(\d+)\+?\s*(?:years?|yrs?)",
        combo,
    )
    m_range = re.search(r"(\d+)\s*[-–to]+\s*(\d+)\s*(?:years?|yrs?)", combo)
    m_plus = re.search(r"(\d+)\+\s*(?:years?|yrs?)", combo)
    m_pref = re.search(r"(?:preferred|nice to have|ideally|plus)\s*:?\s*[^.]{0,40}?(\d+[-–\+\s]*\d*\s*(?:years?|yrs?))", combo)

    if m_pref:
        preferred_years = m_pref.group(1).strip()

    if m_mand:
        mandatory_years = float(m_mand.group(1))
        mandatory_str = f"{int(mandatory_years)}+ years mandatory"
    elif m_range:
        lo = float(m_range.group(1))
        hi = float(m_range.group(2))
        if freshers_can_apply or lo == 0 or (lo <= 1 and any(k in combo for k in ("fresher", "preferred", "may apply", "welcome"))):
            mandatory_years = 0.0
            preferred_years = preferred_years or f"{int(lo)}-{int(hi)} years preferred (freshers eligible)"
        else:
            mandatory_years = lo
            mandatory_str = f"{int(lo)}-{int(hi)} years"
    elif m_plus:
        val = float(m_plus.group(1))
        if freshers_can_apply and val <= 1:
            mandatory_years = 0.0
            preferred_years = preferred_years or "1 year preferred (freshers welcome)"
        else:
            mandatory_years = val
            mandatory_str = f"{int(val)}+ years"

    if senior_title and not has_intern_title:
        mandatory_years = max(mandatory_years, 3.0)
        if not mandatory_str:
            mandatory_str = "Senior / Leadership level (3+ years implied)"

    if senior_title and not has_intern_title:
        freshers_eligible = False
    elif freshers_can_apply and mandatory_years <= 1.0:
        freshers_eligible = True
    elif mandatory_years == 0.0 and any(re.search(r"\b" + k + r"\b", t_low) for k in ("intern", "internship", "trainee", "junior", "associate", "fresher", "graduate", "entry")):
        freshers_eligible = True
    else:
        freshers_eligible = mandatory_years == 0.0 and not senior_title

    zero_to_one_ok = freshers_eligible or (mandatory_years <= 1.0 and not senior_title)
    zero_to_two_ok = zero_to_one_ok or (mandatory_years <= 2.0 and not senior_title)

    # V3 9-tier Experience Eligibility Code — enforce senior_title gate BEFORE internship classification
    if senior_title and not has_intern_title:
        elig_code = "EXPERIENCE_MANDATORY"
    elif mandatory_years >= 2.5 and not freshers_eligible:
        elig_code = "EXPERIENCE_MANDATORY"
    elif has_intern_title or (has_intern_exp and not senior_title):
        elig_code = "INTERNSHIP_ELIGIBLE"
    elif mandatory_years == 0.0 and ("0 year" in combo or "freshers can apply" in combo or "no experience" in combo):
        elig_code = "ZERO_EXPERIENCE"
    elif freshers_eligible and preferred_years:
        elig_code = "EXPERIENCE_PREFERRED"
    elif freshers_eligible:
        elig_code = "FRESHER_ELIGIBLE"
    elif mandatory_years <= 1.0 and (m_mand or m_range or m_plus):
        elig_code = "UP_TO_1_YEAR"
    elif mandatory_years <= 2.0 and (m_mand or m_range or m_plus):
        elig_code = "UP_TO_2_YEARS"
    elif not mandatory_str and not preferred_years and not exp_req:
        elig_code = "REQUIREMENT_UNKNOWN"
    else:
        elig_code = "FRESHER_ELIGIBLE" if zero_to_one_ok else "NOT_ELIGIBLE"

    return {
        "eligibility_code": elig_code,
        "mandatory_experience": mandatory_str,
        "min_years_required": mandatory_years,
        "preferred_experience": preferred_years,
        "freshers_eligible": freshers_eligible,
        "zero_to_one_eligible": zero_to_one_ok,
        "zero_to_two_eligible": zero_to_two_ok,
        "internship_to_fulltime": intern_to_ft,
        "training_provided": training_provided,
        "immediate_joiner": immediate_joiner,
    }


PRIORITY1_INDIA_CITIES = (
    "bengaluru", "bangalore", "greater bengaluru", "noida", "greater noida",
    "gurugram", "gurgaon", "delhi", "new delhi", "delhi ncr", "ncr",
)
PRIORITY2_INDIA_CITIES = (
    "hyderabad", "pune", "mumbai", "navi mumbai", "thane", "chennai",
    "jaipur", "ahmedabad", "kolkata", "kochi", "chandigarh", "indore",
    "patna", "lucknow",
    "coimbatore", "trivandrum", "thiruvananthapuram", "bhubaneswar", "nagpur", "surat", "vadodara", "mohali",
)

INDUSTRY_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "information technology": ("information technology", "it ", "software", "technology", "cloud", "systems", "tech"),
    "information technology (it)": ("information technology", "it ", "software", "technology", "cloud", "systems", "tech"),
    "software & saas": ("saas", "software", "cloud", "platform", "b2b", "product", "developer tools"),
    "artificial intelligence": ("artificial intelligence", "ai", "machine learning", "ml", "llm", "generative", "nlp", "computer vision", "sarvam", "anthropic", "composio"),
    "banking": ("banking", "bank", "financial", "finance", "capital", "fintech", "payments", "upi"),
    "banking & financial services": ("banking", "financial", "finance", "capital", "wealth"),
    "finance & fintech": ("fintech", "finance", "financial", "payments", "banking", "lending", "upi", "stripe", "groww", "slice", "zeta", "fampay", "cred"),
    "accounting": ("accounting", "audit", "tax", "bookkeeping", "chartered"),
    "marketing": ("marketing", "seo", "growth", "brand", "campaign", "martech"),
    "digital marketing": ("digital marketing", "seo", "sem", "performance marketing", "social media", "growth", "campaign"),
    "marketing & digital marketing": ("marketing", "seo", "growth", "brand", "campaign"),
    "advertising": ("advertising", "adtech", "media", "creative"),
    "business operations": ("operations", "business operations", "ops", "process", "meesho", "hevo"),
    "operations & supply chain": ("supply chain", "logistics", "operations", "procurement", "warehouse"),
    "consulting": ("consulting", "advisory", "consultant", "deloitte", "accenture", "pwc"),
    "e-commerce": ("ecommerce", "e-commerce", "marketplace", "d2c", "retail", "meesho", "swiggy", "zomato"),
    "healthcare": ("healthcare", "healthtech", "medical", "clinical", "pharma", "health", "biotech"),
    "healthcare & healthtech": ("healthcare", "healthtech", "medical", "clinical", "pharma", "health"),
    "education": ("edtech", "education", "learning", "academy", "edutech", "university"),
    "education & edtech": ("edtech", "education", "learning", "academy", "edutech"),
    "telecommunications": ("telecom", "telecommunications", "5g", "network"),
    "manufacturing": ("manufacturing", "industrial", "automotive", "factory"),
    "retail": ("retail", "store", "commerce", "consumer"),
    "government & public sector": ("government", "public sector", "psu", "gov"),
    "startups": ("startup", "early stage", "seed", "series a", "fast-growing", "founder"),
}


def _match_industries(text: str, preferred_industries: List[str]) -> List[str]:
    if not preferred_industries:
        return []
    low = (text or "").lower()
    matched: List[str] = []
    for ind in preferred_industries:
        ind_low = ind.lower().strip()
        kws = INDUSTRY_KEYWORDS.get(ind_low) or (ind_low,)
        if any(k in low for k in kws):
            matched.append(ind)
    return matched


def classify_india_eligibility(location: str, title: str = "", description: str = "", source: str = "") -> Dict[str, Any]:
    """Hard Stage A country/eligibility classifier: distinguishes Indian cities, explicitly India-open Remote, and International-only."""
    loc_low = (location or "").lower().strip()
    combo = f"{location} {title} {description[:1500]}".lower()
    src_low = (source or "").lower()

    # Detect explicit US/Canada/UK/EU/International locks FIRST so "US-Remote" / "Remote in US" never leaks
    explicit_intl_tokens = (
        "us-remote", "us remote", "remote in us", "remote - us", "remote (us)", "us-based", "us only", "usa only",
        "united states", "u.s. only", "u.s.-based", "us-nyc", "us-sf", "us-chicago", "us-atlanta", "us-seattle",
        "remote in canada", "canada", "toronto", "vancouver", "north america", "americas", "latam",
        "uk only", "united kingdom", "london", "ireland", "dublin", "eu only", "europe", "emea", "homeoffice",
        "germany", "berlin", "munich", "france", "paris", "netherlands", "amsterdam", "spain", "italy", "poland", "warsaw",
        "australia", "sydney", "melbourne", "south africa", "lebanon", "singapore only", "japan", "tokyo", "brazil", "mexico",
        "indianapolis", "ohio", "new york", "san francisco", "california", "texas", "austin", "seattle", "boston", "chicago",
        "palo alto", "mountain view", "menlo park", "florida", "virginia", "colorado", "michigan", "arizona", "north carolina",
    )
    us_state_pat = bool(re.search(r"(?:,\s*|us[-/])(?:al|ak|az|ar|ca|co|ct|de|fl|ga|hi|id|il|in|ia|ks|ky|la|me|md|ma|mi|mn|ms|mo|mt|ne|nv|nh|nj|nm|ny|nc|nd|oh|ok|or|pa|ri|sc|sd|tn|tx|ut|vt|va|wa|wv|wi|wy)\b", loc_low))
    has_india_word = bool(re.search(r"(?<![a-z])india(?![a-z])", loc_low))
    if (loc_low.endswith(", in") and "indianapolis" not in loc_low and "remote in" not in loc_low) or has_india_word:
        us_state_pat = False

    has_p1 = any(re.search(r"(?<![a-z])" + re.escape(c) + r"(?![a-z])", loc_low) for c in PRIORITY1_INDIA_CITIES)
    has_p2 = any(re.search(r"(?<![a-z])" + re.escape(c) + r"(?![a-z])", loc_low) for c in PRIORITY2_INDIA_CITIES)
    has_other_india = (
        has_india_word
        or src_low in ("naukri", "naukri.com", "internshala")
        or any(k in combo for k in ("₹", "lpa", "inr ", "internshala.com", "naukri.com"))
    )

    has_intl_lock = (
        us_state_pat
        or bool(re.search(r"(?<![a-z])(?:usa|u\.s\.|u\.s\.a\.|uk)(?![a-z])", loc_low))
        or any(tok in loc_low for tok in explicit_intl_tokens)
        or any(m in combo for m in ("us only", "usa only", "authorized to work in the us", "work authorization in the united states", "must reside in the us", "must be located in the united states", "open to us-based", "uk only", "eu only", "eu citizen"))
    )

    # IMPORTANT: If location ends with a US state code (e.g. "Delhi, MI") without explicit "India", reject as US!
    if (us_state_pat or bool(re.search(r"(?<![a-z])(?:usa|u\.s\.|u\.s\.a\.|uk)(?![a-z])", loc_low))) and not has_india_word:
        has_p1 = False
        has_p2 = False
    if (has_p1 or has_p2 or has_other_india) and not (has_intl_lock and not (has_p1 or has_p2 or has_india_word)):
        prio = 0 if has_p1 else (1 if has_p2 else 2)
        return {
            "is_india_job": True,
            "is_remote_open_to_india": False,
            "is_international_only": False,
            "india_priority_rank": prio,
            "eligibility_label": "India · Priority 1 City" if prio == 0 else ("India · Priority 2 City" if prio == 1 else "India"),
        }

    # Strict rule: A bare "Remote" without Worldwide / Global / APAC / India eligibility is NOT assumed open to India!
    explicit_global_loc = any(
        g in loc_low
        for g in (
            "worldwide", "anywhere in the world", "anywhere", "global remote", "remote - global",
            "remote – global", "global", "everywhere", "all countries", "international",
            "open to india", "remote india", "remote – india", "remote - india", "remote (india)",
            "apac", "asia pacific", "asia", "work from anywhere",
        )
    ) or any(
        g in combo
        for g in (
            "worldwide", "anywhere in the world", "open to candidates in india",
            "remote (india)", "remote india", "apac", "ist timezone", "india time",
        )
    )

    if explicit_global_loc and not has_intl_lock:
        return {
            "is_india_job": False,
            "is_remote_open_to_india": True,
            "is_international_only": False,
            "india_priority_rank": 3,
            "eligibility_label": "Remote Open to India",
        }

    return {
        "is_india_job": False,
        "is_remote_open_to_india": False,
        "is_international_only": True,
        "india_priority_rank": 9,
        "eligibility_label": "International / US / Non-India",
    }


NON_TECH_ROLE_KEYWORDS = (
    "business operations", "business development", "account executive", "strategic account",
    "account manager", "sales executive", "sales development", "sales manager", "sales specialist",
    "inside sales", "enterprise sales", "go-to-market", "gtm strategist", "growth specialist",
    "growth marketer", "performance marketing", "technical writer", "content specialist",
    "community manager", "partner manager", "executive assistant", "office manager",
    "public policy", "government affairs", "loan officer", "mortgage", "patient care",
    "customer care", "customer service", "customer support", "telecaller", "people & operations",
    "operations specialist", "operations associate", "hr executive", "human resources",
    "talent acquisition", "recruiter", "internal audit", "chartered accountant", "payroll",
    "tax manager", "legal counsel", "chief operating officer", "deputy manager",
    "geospatial consultant", "marketing manager", "content writer", "field sales",
    "relationship manager", "territory account", "financial analyst", "finance systems",
    "functional sme", "real estate", "workplace services", "solutions architect",
    "forward deployed", "pre-sales", "presales",
    "accounts payable", "accounts receivable", "corporate accounting", "accounting analyst",
    "accountant", "bookkeep", "billing analyst", "treasury", "procurement",
    "statutory", "reconciliation", "tax analyst", "compensation analyst", "benefits analyst",
    "hr analyst", "people analyst", "audit analyst", "compliance analyst", "credit analyst",
    "collections", "revenue operations", "sales operations", "deal desk", "order management",
    "payroll specialist", "expense analyst", "fp&a", "gl accountant", "ap specialist", "ar specialist",
)


def check_role_eligibility(title: str, description: str = "", target_roles: Optional[List[str]] = None) -> Tuple[bool, str]:
    """Hard Stage A role/domain filter: removes Business Ops, Sales, Account, Support, and incompatible stacks unless requested."""
    t_low = (title or "").lower().strip()
    roles_low = " ".join(r.lower() for r in (target_roles or []))
    wants_business = any(k in roles_low for k in ("business", "sales", "operations", "marketing", "hr", "finance", "support", "account", "product manager"))

    if not wants_business:
        for bad in NON_TECH_ROLE_KEYWORDS:
            if bad in t_low:
                return False, f"Unrelated non-technical role excluded ('{bad}' in title)."
        # Reject mismatched core language titles (e.g. C#.Net, Dot Net, PHP/Laravel, WordPress, SAP ABAP) only when explicit target roles exist
        if roles_low and any(st in t_low for st in ("c#.net", ".net", "dot net", "dotnet", "acumatica", "sap abap", "salesforce", "ios developer", "android developer", "php", "laravel", "wordpress", "flutter", "shopify")) and not any(k in roles_low for k in ("c#", ".net", "dot net", "dotnet", "sap", "salesforce", "ios", "android", "php", "laravel", "flutter")):
            return False, f"Unrelated technology stack in title ({title})."
    return True, ""


def normalize_honest_source_status(raw_status: str, count: int = 0, message: str = "") -> str:
    """Maps raw adapter statuses to honest user-visible status strings without false positives."""
    rs = (raw_status or "").lower().strip()
    msg_l = (message or "").lower()
    if rs in ("rate_limited",) or "429" in msg_l or "999" in msg_l or "rate limit" in msg_l:
        return "Rate limited"
    if "login" in rs or "login required" in msg_l or "sign in" in msg_l:
        return "Login required"
    if rs in ("protected", "restricted", "browser_only") or "cloudflare" in msg_l or "captcha" in msg_l or "anti-bot" in msg_l or "403" in msg_l or "http 202" in msg_l:
        return "Access restricted"
    if rs == "not_configured":
        return "Not configured"
    if rs in ("unavailable", "error"):
        return "Temporarily unavailable"
    if count > 0:
        return "Successfully searched"
    if rs in ("connected", "ok", "no_results"):
        return "Successfully searched (0 matches)"
    return "Temporarily unavailable"


def clean_html_preserving_sections(html_or_text: str) -> str:
    raw = (html_or_text or "").strip()
    if not raw:
        return ""
    if "<" in raw and ">" in raw:
        soup = BeautifulSoup(raw, "lxml")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        for li in soup.find_all("li"):
            txt = li.get_text(" ", strip=True)
            if txt:
                li.replace_with(f"\n• {txt}")
        for blk in soup.find_all(["h1", "h2", "h3", "h4", "p", "div", "section", "br"]):
            if blk.name == "br":
                blk.replace_with("\n")
            else:
                blk.insert_before("\n")
                blk.insert_after("\n")
        raw = soup.get_text(" ", strip=False)
    # Deduplicate identical adjacent lines and collapse excess whitespace
    lines = []
    seen_recent = set()
    for ln in raw.splitlines():
        clean_ln = re.sub(r"\s+", " ", ln).strip()
        if not clean_ln:
            continue
        low_ln = clean_ln.lower()
        if low_ln in seen_recent and len(clean_ln) > 15:
            continue
        seen_recent.add(low_ln)
        lines.append(clean_ln)
    return "\n".join(lines)[:5500]


def extract_structured_jd(
    raw_text: str,
    title: str = "",
    company: str = "",
    location: str = "",
    work_mode: str = "",
    salary: str = "",
    exp_req: str = "",
    application_url: str = "",
    source: str = "",
) -> Dict[str, Any]:
    """Parses real source text into 8 factual sections. Never generates synthetic JD paragraphs."""
    cleaned = clean_html_preserving_sections(raw_text)
    lines = [l.strip() for l in cleaned.splitlines() if l.strip()]

    resp_lines: List[str] = []
    req_lines: List[str] = []
    pref_lines: List[str] = []
    about_lines: List[str] = []
    edu_mentions: List[str] = []

    section = "about"
    for ln in lines:
        low = ln.lower().rstrip(":")
        if len(low) < 48 and any(k in low for k in ("responsibilit", "what you will do", "what you'll do", "key duties", "role overview", "day to day")):
            section = "resp"
            continue
        if len(low) < 48 and any(k in low for k in ("preferred", "nice to have", "bonus", "good to have", "plus")):
            section = "pref"
            continue
        if len(low) < 48 and any(k in low for k in ("requirement", "qualification", "what we look for", "who you are", "skills required", "must have", "eligibility")):
            section = "req"
            continue

        if any(ek in low for ek in ("b.tech", "b.e", "mca", "bca", "bachelor", "master", "degree in", "computer science", "graduate", "cgpa")):
            edu_mentions.append(ln.lstrip("•-* ").strip())

        if section == "resp":
            resp_lines.append(ln.lstrip("•-* ").strip())
        elif section == "req":
            req_lines.append(ln.lstrip("•-* ").strip())
        elif section == "pref":
            pref_lines.append(ln.lstrip("•-* ").strip())
        else:
            about_lines.append(ln)

    # Fallback bullet extraction if no explicit headers were present
    if not resp_lines:
        for ln in lines:
            if ln.startswith("•") and any(v in ln.lower() for v in ("build", "develop", "design", "maintain", "collaborate", "implement", "write", "debug", "test", "deploy")):
                resp_lines.append(ln.lstrip("• ").strip())
    if not req_lines:
        for ln in lines:
            if ln.startswith("•") and ln.lstrip("• ").strip() not in resp_lines:
                req_lines.append(ln.lstrip("• ").strip())

    skills_found = _extract_skills_from_text(f"{title} {cleaned}")
    is_placeholder = (len(cleaned) < 95) or (cleaned.lower().startswith(f"{title.lower()} at {company.lower()}") and len(cleaned) < 200)
    full_jd_available = (not is_placeholder) and (len(cleaned) >= 180 or bool(resp_lines and req_lines))

    about_text = " ".join(about_lines[:6])[:900]
    if not about_text:
        about_text = cleaned[:700]

    return {
        "full_jd_available": full_jd_available,
        "jd_notice": "" if full_jd_available else "Full job description unavailable — showing verified available details.",
        "about_role": about_text,
        "responsibilities": resp_lines[:8],
        "required_skills": req_lines[:8] if req_lines else skills_found[:10],
        "preferred_skills": pref_lines[:6],
        "education_requirements": edu_mentions[:3],
        "experience_and_eligibility": exp_req or _extract_experience_from_text(cleaned) or "See official job link",
        "location_and_work_mode": f"{location or 'See posting'} ({work_mode or _infer_work_mode(cleaned, location)})",
        "salary": salary or "Not disclosed",
        "application_instructions": f"Apply directly via official {source or 'source'} listing: {application_url}",
    }


def classify_application_route_url(url: str, source: str = "", extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Classifies exact job application route rather than hiding behind generic career homepages."""
    raw = (url or "").strip()
    extra = extra or {}
    if not raw or not raw.startswith("http"):
        if extra.get("recruiter_email"):
            return {"route_type": "Recruiter email application", "verified": True, "is_generic_homepage": False}
        return {"route_type": "Application route unavailable", "verified": False, "is_generic_homepage": False}

    low = raw.lower()
    parsed = urlparse(raw)
    path = (parsed.path or "").strip("/")

    if extra.get("linkedin_easy_apply"):
        return {"route_type": "LinkedIn Easy Apply", "verified": True, "is_generic_homepage": False}
    if any(d in low for d in ("greenhouse.io", "lever.co", "ashbyhq.com", "workday", "smartrecruiters.com", "bamboohr.com", "workable.com", "recruitee.com")):
        return {"route_type": "ATS application page", "verified": True, "is_generic_homepage": False}
    if any(k in low for k in ("/apply", "apply=", "application", "internship/detail", "job-listings")):
        return {"route_type": "Direct application form", "verified": True, "is_generic_homepage": False}
    if not path or path in ("careers", "jobs", "career", "hiring", "work-with-us"):
        return {"route_type": "Application route unavailable", "verified": False, "is_generic_homepage": True}
    if "linkedin.com/jobs/view" in low or "remotive.com" in low or "arbeitnow.com" in low or "jobicy.com" in low or "remoteok.com" in low or "himalayas.app" in low:
        return {"route_type": "Company job-detail page", "verified": True, "is_generic_homepage": False}
    return {"route_type": "External application page", "verified": True, "is_generic_homepage": False}


_LINKEDIN_SEMS: Dict[int, asyncio.Semaphore] = {}


def _get_linkedin_sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    key = id(loop)
    sem = _LINKEDIN_SEMS.get(key)
    if sem is None:
        sem = asyncio.Semaphore(2)
        _LINKEDIN_SEMS[key] = sem
    return sem


def _normalize_linkedin_query(raw_query: str) -> str:
    q = (raw_query or "").strip()
    low = q.lower()
    if low in ("python", "py"):
        return "Python Developer"
    if low in ("ai/ml", "ai ml", "ai", "ml"):
        return "AI/ML Engineer"
    if low in ("java",):
        return "Java Developer"
    if low in ("full stack", "fullstack", "mern"):
        return "Full Stack Developer"
    if low in ("backend",):
        return "Backend Developer"
    if low in ("frontend",):
        return "Frontend Developer"
    return q or "Software Developer"


async def _fetch_linkedin_guest(query: str, location: str, limit: int = 15, fresher_filter: bool = True) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    query = _normalize_linkedin_query(query)
    f_e = "&f_E=1%2C2" if fresher_filter else ""
    loc_norm = (location or "").strip()
    if "," in loc_norm:
        first_city = next((c.strip() for c in loc_norm.split(",") if "remote" not in c.lower() and "pan india" not in c.lower() and c.strip()), "India")
        loc_norm = first_city
    if loc_norm.lower() in ("remote india", "remote – india", "remote - india", "pan india", "all", "anywhere", ""):
        loc_norm = "India"
    elif loc_norm.lower() in ("delhi", "delhi ncr", "ncr", "new delhi"):
        loc_norm = "Delhi, India"
    elif loc_norm.lower() in ("bangalore", "bengaluru"):
        loc_norm = "Bengaluru, Karnataka, India"
    elif loc_norm.lower() in ("noida", "greater noida"):
        loc_norm = "Noida, Uttar Pradesh, India"
    elif loc_norm.lower() in ("gurugram", "gurgaon"):
        loc_norm = "Gurugram, Haryana, India"
    elif "india" not in loc_norm.lower():
        loc_norm = f"{loc_norm}, India"
    search_url = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}&location={quote_plus(loc_norm)}{f_e}"
    api_url = (
        f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        f"?keywords={quote_plus(query)}&location={quote_plus(loc_norm)}{f_e}&start=0"
    )
    jobs: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=HEADERS, follow_redirects=True) as client:
            async with _get_linkedin_sem():
                resp = await client.get(api_url)
                if resp.status_code == 429:
                    await asyncio.sleep(1.1)
                    resp = await client.get(api_url)
            if resp.status_code in (403, 429, 999):
                return [], {
                    "source": "LinkedIn Jobs",
                    "status": "rate_limited",
                    "message": f"LinkedIn public feed returned HTTP {resp.status_code}. Open directly in browser.",
                    "search_url": search_url,
                    "count": 0,
                }
            if resp.status_code != 200:
                return [], {
                    "source": "LinkedIn Jobs",
                    "status": "unavailable",
                    "message": f"HTTP {resp.status_code}",
                    "search_url": search_url,
                    "count": 0,
                }
            soup = BeautifulSoup(resp.text, "lxml")
            cards = list(soup.select("li"))
            used_fe = f_e
            # Many Indian entry/junior listings omit LinkedIn's f_E metadata tag; retry once without f_E if empty
            if not cards and fresher_filter:
                unfiltered_url = (
                    f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                    f"?keywords={quote_plus(query)}&location={quote_plus(loc_norm)}&start=0"
                )
                async with _get_linkedin_sem():
                    r2 = await client.get(unfiltered_url)
                if r2.status_code == 200:
                    soup = BeautifulSoup(r2.text, "lxml")
                    cards = list(soup.select("li"))
                    used_fe = ""
                    search_url = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}&location={quote_plus(loc_norm)}"

            # Polite pagination when user requests more than 10 jobs (stop immediately on empty/rate-limit)
            pages_fetched = 1
            if limit > len(cards) and cards:
                max_pages = min(4, (limit + 9) // 10)
                for p_idx in range(1, max_pages):
                    if len(cards) >= limit:
                        break
                    start_off = p_idx * 10
                    next_url = (
                        f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
                        f"?keywords={quote_plus(query)}&location={quote_plus(loc_norm)}{used_fe}&start={start_off}"
                    )
                    try:
                        await asyncio.sleep(0.35)
                        async with _get_linkedin_sem():
                            rp = await client.get(next_url)
                        if rp.status_code != 200:
                            break
                        more = BeautifulSoup(rp.text, "lxml").select("li")
                        if not more:
                            break
                        cards.extend(more)
                        pages_fetched += 1
                    except Exception:
                        break
            for card in cards[:limit]:
                title_el = card.select_one("h3.base-search-card__title") or card.select_one("h3")
                comp_el = card.select_one("h4.base-search-card__subtitle") or card.select_one("h4")
                loc_el = card.select_one("span.job-search-card__location")
                link_el = card.select_one("a.base-card__full-link") or card.select_one("a")
                date_el = card.select_one("time")
                if not title_el or not link_el:
                    continue
                title = title_el.get_text(strip=True)
                company = comp_el.get_text(strip=True) if comp_el else "Unknown"
                loc = loc_el.get_text(strip=True) if loc_el else location
                href = (link_el.get("href") or "").split("?")[0]
                posted = date_el.get("datetime") or (date_el.get_text(strip=True) if date_el else "")
                if title and href:
                    jobs.append({
                        "title": title,
                        "company": company,
                        "location": loc,
                        "salary": "",
                        "experience_required": "",
                        "posted_date": posted,
                        "source": "LinkedIn Jobs",
                        "application_url": href,
                        "description": f"{title} at {company} ({loc}). Listed on LinkedIn Jobs.",
                        "employment_type": "Full-time",
                    })

            # Enrich up to 8 LinkedIn jobs with tight timeout so single slow detail requests never starve the search budget
            sem = asyncio.Semaphore(4)

            async def _enrich_li(j: Dict[str, Any]) -> None:
                try:
                    m = re.search(r"-(\d+)/?$", j["application_url"])
                    if not m:
                        return
                    detail_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}"
                    async with sem:
                        dr = await client.get(detail_url, timeout=4.5)
                    if dr.status_code != 200:
                        return
                    dsoup = BeautifulSoup(dr.text, "lxml")
                    desc_el = dsoup.select_one(".show-more-less-html__markup") or dsoup.select_one(".description__text")
                    if desc_el:
                        j["description"] = clean_html_preserving_sections(str(desc_el))[:4500]
                    apply_a = dsoup.select_one("a.apply-button") or dsoup.select_one("a[href*='apply']")
                    if apply_a and apply_a.get("href") and "linkedin.com" not in apply_a["href"].lower():
                        ext_u = apply_a["href"].strip()
                        if ext_u.startswith("http"):
                            j["application_url"] = ext_u
                    elif dsoup.select_one("button.apply-button") or "easy apply" in dr.text.lower():
                        j["linkedin_easy_apply"] = True
                    rec_link = dsoup.select_one("a[href*='linkedin.com/in/']")
                    if rec_link and rec_link.get("href"):
                        j["discovered_recruiter"] = {
                            "name": rec_link.get_text(" ", strip=True) or "Hiring Contact",
                            "linkedin_url": rec_link["href"].split("?")[0],
                        }
                except Exception:
                    pass

            if jobs:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*[_enrich_li(j) for j in jobs[:8]], return_exceptions=True),
                        timeout=5.5,
                    )
                except asyncio.TimeoutError:
                    pass

        return jobs, {
            "source": "LinkedIn Jobs",
            "status": "connected" if jobs else "no_results",
            "message": f"Fetched {len(jobs)} live listings from LinkedIn public search." if jobs else "No matching listings returned.",
            "search_url": search_url,
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {
            "source": "LinkedIn Jobs",
            "status": "error",
            "message": str(exc),
            "search_url": search_url,
            "count": 0,
        }


async def _fetch_remotive(query: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = "https://remotive.com/api/remote-jobs?limit=60"
    try:
        async with httpx.AsyncClient(timeout=9.0, headers=HEADERS) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return [], {"source": "Remotive", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": f"https://remotive.com/remote-jobs?search={quote_plus(query)}", "count": 0}
            data = resp.json()
        jobs = []
        for item in data.get("jobs", []):
            title = item.get("title", "")
            desc = clean_html_preserving_sections(item.get("description", ""))[:4500]
            tags_str = " ".join(item.get("tags") or [])
            if not _matches_query_terms(query, title, f"{tags_str} {desc[:500]}"):
                continue
            jobs.append({
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": item.get("candidate_required_location") or "Remote",
                "salary": item.get("salary") or "",
                "experience_required": _extract_experience_from_text(desc),
                "posted_date": (item.get("publication_date") or "")[:10],
                "source": "Remotive",
                "application_url": item.get("url", ""),
                "description": desc,
                "employment_type": (item.get("job_type") or "Full-time").replace("_", " ").title(),
                "work_mode": "Remote",
                "required_skills": item.get("tags") or _extract_skills_from_text(desc),
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "Remotive", "status": "connected", "message": f"Fetched {len(jobs)} remote jobs.", "search_url": f"https://remotive.com/remote-jobs?search={quote_plus(query)}", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Remotive", "status": "error", "message": str(exc), "search_url": "https://remotive.com", "count": 0}


async def _fetch_arbeitnow(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = "https://www.arbeitnow.com/api/job-board-api"
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return [], {"source": "Arbeitnow", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://www.arbeitnow.com", "count": 0}
            data = resp.json()
        q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
        loc_lower = location.lower().strip()
        jobs = []
        for item in data.get("data", []):
            title = item.get("title", "")
            desc = BeautifulSoup(item.get("description", ""), "lxml").get_text(" ", strip=True)
            tags = " ".join(item.get("tags") or [])
            hay = f"{title} {tags} {desc[:600]}".lower()
            if q_terms and not any(t in hay for t in q_terms):
                continue
            item_loc = item.get("location") or ("Remote" if item.get("remote") else "")
            if loc_lower and loc_lower not in ("remote", "anywhere") and loc_lower not in item_loc.lower() and not item.get("remote"):
                continue
            jobs.append({
                "title": title,
                "company": item.get("company_name", ""),
                "location": item_loc,
                "salary": "",
                "experience_required": _extract_experience_from_text(desc),
                "posted_date": str(item.get("created_at") or "")[:10],
                "source": "Arbeitnow",
                "application_url": item.get("url", ""),
                "description": desc[:3500],
                "employment_type": ", ".join(item.get("job_types") or ["Full-time"]),
                "work_mode": "Remote" if item.get("remote") else _infer_work_mode(desc, item_loc),
                "required_skills": item.get("tags") or _extract_skills_from_text(desc),
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "Arbeitnow", "status": "connected", "message": f"Matched {len(jobs)} listings.", "search_url": "https://www.arbeitnow.com", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Arbeitnow", "status": "error", "message": str(exc), "search_url": "https://www.arbeitnow.com", "count": 0}


async def _fetch_themuse(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    params = {"page": 1}
    if location:
        params["location"] = location
    url = "https://www.themuse.com/api/public/jobs"
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS) as client:
            resp = await client.get(url, params=params)
            if resp.status_code != 200 and location:
                resp = await client.get(url, params={"page": 1})
            if resp.status_code in (401, 403, 429) or "just a moment" in resp.text.lower() or "cloudflare" in resp.text.lower():
                return [], {
                    "source": "The Muse",
                    "status": "protected",
                    "message": "The Muse is behind Cloudflare anti-bot protection. Open directly in browser.",
                    "search_url": "https://www.themuse.com/jobs",
                    "count": 0,
                }
            if resp.status_code != 200:
                return [], {"source": "The Muse", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://www.themuse.com/jobs", "count": 0}
            data = resp.json()
        q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
        jobs = []
        for item in data.get("results", []):
            title = item.get("name", "")
            desc = BeautifulSoup(item.get("contents", ""), "lxml").get_text(" ", strip=True)
            if q_terms and not any(t in f"{title} {desc[:600]}".lower() for t in q_terms):
                continue
            locs = [l.get("name", "") for l in (item.get("locations") or [])]
            levels = [lv.get("name", "") for lv in (item.get("levels") or [])]
            jobs.append({
                "title": title,
                "company": (item.get("company") or {}).get("name", "Unknown"),
                "location": ", ".join(locs) or location or "Flexible",
                "salary": "",
                "experience_required": ", ".join(levels),
                "posted_date": (item.get("publication_date") or "")[:10],
                "source": "The Muse / Company Career Page",
                "application_url": (item.get("refs") or {}).get("landing_page", ""),
                "description": desc[:3500],
                "employment_type": "Full-time",
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "The Muse / Company Pages", "status": "connected", "message": f"Fetched {len(jobs)} company career listings.", "search_url": "https://www.themuse.com/jobs", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "The Muse / Company Pages", "status": "error", "message": str(exc), "search_url": "https://www.themuse.com/jobs", "count": 0}


def _internshala_slug(query: str) -> str:
    low = (query or "").lower()
    if "python" in low:
        return "python"
    if "full stack" in low or "fullstack" in low or "mern" in low:
        return "full-stack-development"
    if "backend" in low:
        return "backend-development"
    if "ai" in low or "ml" in low or "machine learning" in low or "data science" in low:
        return "machine-learning"
    if "software" in low:
        return "software-development"
    if "web" in low or "react" in low or "node" in low:
        return "web-development"
    return "software-development"


async def _fetch_internshala_public(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    slug = _internshala_slug(query)
    loc_low = (location or "").lower()
    city_seg = ""
    for city in ("bangalore", "bengaluru", "noida", "gurgaon", "gurugram", "delhi", "hyderabad", "pune", "mumbai", "chennai"):
        if city in loc_low:
            city_seg = "bangalore" if city == "bengaluru" else ("gurgaon" if city == "gurugram" else city)
            break
    urls = [
        f"https://internshala.com/internships/{slug}-internship" + (f"-in-{city_seg}/" if city_seg else "/"),
        f"https://internshala.com/jobs/{slug}-jobs" + (f"-in-{city_seg}/" if city_seg else "/"),
    ]
    if city_seg:
        urls.append(f"https://internshala.com/internships/{slug}-internship/")
    primary_url = urls[0]
    jobs: List[Dict[str, Any]] = []
    seen_hrefs = set()
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS, follow_redirects=True) as client:
            blocked = False
            for u in urls:
                resp = await client.get(u)
                if resp.status_code in (403, 429) or "cf-browser-verification" in resp.text.lower() or "captcha" in resp.text.lower():
                    blocked = True
                    continue
                if resp.status_code != 200:
                    continue
                soup = BeautifulSoup(resp.text, "lxml")
                cards = soup.select(".individual_internship")
                for c in cards:
                    t_el = c.select_one("h3.job-internship-name a") or c.select_one("a.job-title-href")
                    comp_el = c.select_one(".company-name") or c.select_one(".company_name")
                    loc_el = c.select_one(".locations a") or c.select_one(".location_link") or c.select_one("#location_names")
                    sal_el = c.select_one(".stipend")
                    if not t_el:
                        continue
                    href = t_el.get("href", "")
                    if href.startswith("/"):
                        href = f"https://internshala.com{href}"
                    clean_h = href.split("?")[0]
                    if clean_h in seen_hrefs:
                        continue
                    seen_hrefs.add(clean_h)
                    loc_txt = loc_el.get_text(" ", strip=True) if loc_el else (location or "India")
                    title_txt = t_el.get_text(strip=True)
                    comp_txt = comp_el.get_text(strip=True) if comp_el else "Indian Startup"
                    is_intern = "/internship/" in clean_h.lower() or "intern" in title_txt.lower()
                    jobs.append({
                        "title": title_txt,
                        "company": comp_txt,
                        "location": "Remote (Work from Home, India)" if "work from home" in loc_txt.lower() else f"{loc_txt}, India" if "india" not in loc_txt.lower() else loc_txt,
                        "salary": sal_el.get_text(" ", strip=True) if sal_el else "",
                        "experience_required": "Fresher / Internship" if is_intern else "0-2 years / Fresher",
                        "posted_date": "Recent",
                        "source": "Internshala",
                        "application_url": clean_h,
                        "description": f"{title_txt} at {comp_txt} ({loc_txt}).",
                        "employment_type": "Internship" if is_intern else "Full-time",
                        "work_mode": "Remote" if "work from home" in loc_txt.lower() else "Onsite",
                    })
                    if len(jobs) >= limit:
                        break
                if len(jobs) >= limit:
                    break

            # Fetch real full job descriptions from Internshala detail pages concurrently for top 8 cards
            sem_in = asyncio.Semaphore(4)

            async def _enrich_in(j: Dict[str, Any]) -> None:
                try:
                    async with sem_in:
                        dr = await client.get(j["application_url"], timeout=7.0)
                    if dr.status_code == 200:
                        dsoup = BeautifulSoup(dr.text, "lxml")
                        det = dsoup.select_one(".internship_details") or dsoup.select_one(".text-container")
                        if det:
                            j["description"] = clean_html_preserving_sections(str(det))[:4500]
                except Exception:
                    pass

            if jobs:
                await asyncio.gather(*[_enrich_in(j) for j in jobs[:8]], return_exceptions=True)

            if not jobs and blocked:
                return [], {
                    "source": "Internshala",
                    "status": "protected",
                    "message": "Protected by anti-bot / Cloudflare check. Open direct link.",
                    "search_url": primary_url,
                    "count": 0,
                }
            status = "connected" if jobs else "no_results"
            msg = f"Fetched {len(jobs)} verified Indian listings." if jobs else "No matching Indian listings on Internshala for this query."
            return jobs, {"source": "Internshala", "status": status, "message": msg, "search_url": primary_url, "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Internshala", "status": "error", "message": str(exc), "search_url": primary_url, "count": 0}


async def _check_respectful_platform(name: str, search_url: str, probe_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Checks public availability without ever bypassing login, Cloudflare, or CAPTCHA.
    Returns honest connection status + direct pre-filled search URL.
    """
    target = probe_url or search_url
    try:
        async with httpx.AsyncClient(timeout=4.5, headers=HEADERS, follow_redirects=True) as client:
            resp = await client.get(target)
            low = resp.text.lower()
            if resp.status_code in (401, 403, 429) or any(k in low for k in ["captcha", "cloudflare", "verify you are human", "datadome", "access denied"]):
                return {
                    "source": name,
                    "status": "protected",
                    "message": f"{name} requires browser login / anti-bot verification. Respected platform rules — open directly.",
                    "search_url": search_url,
                    "count": 0,
                }
            return {
                "source": name,
                "status": "browser_only",
                "message": f"{name} uses client-rendered search. Open direct pre-filled search link in browser.",
                "search_url": search_url,
                "count": 0,
            }
    except Exception:
        return {
            "source": name,
            "status": "unavailable",
            "message": f"Could not reach {name}. Use direct search link.",
            "search_url": search_url,
            "count": 0,
        }


async def _fetch_himalayas(query: str, location: str, limit: int = 10) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = "https://himalayas.app/jobs/api?limit=30"
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return [], {"source": "Himalayas", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://himalayas.app/jobs", "count": 0}
            data = resp.json()
        q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
        jobs = []
        for item in data.get("jobs", []):
            title = item.get("title", "")
            desc = BeautifulSoup(item.get("description", ""), "lxml").get_text(" ", strip=True)
            cats = " ".join(item.get("categories") or [])
            if q_terms and not any(t in f"{title} {cats} {desc[:600]}".lower() for t in q_terms):
                continue
            locs = ", ".join(item.get("locationRestrictions") or []) or "Remote"
            sal = ""
            if item.get("minSalary") or item.get("maxSalary"):
                curr = item.get("currency") or "USD"
                sal = f"{curr} {item.get('minSalary', '')}-{item.get('maxSalary', '')}".strip("-")
            jobs.append({
                "title": title,
                "company": item.get("companyName", "Unknown"),
                "location": locs,
                "salary": sal,
                "experience_required": ", ".join(item.get("seniority") or []),
                "posted_date": str(item.get("pubDate") or "")[:10],
                "source": "Himalayas",
                "application_url": item.get("applicationLink") or item.get("guid") or "https://himalayas.app/jobs",
                "description": desc[:3500],
                "employment_type": item.get("employmentType") or "Full-time",
                "work_mode": "Remote",
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "Himalayas", "status": "connected", "message": f"Matched {len(jobs)} live remote jobs.", "search_url": "https://himalayas.app/jobs", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Himalayas", "status": "error", "message": str(exc), "search_url": "https://himalayas.app/jobs", "count": 0}


def _expand_query_tokens(query: str) -> List[str]:
    q_low = (query or "").lower()
    tokens = [t.lower() for t in re.split(r"[\s,/|]+", query) if len(t) > 1]
    extra: List[str] = []
    if any(k in q_low for k in ("ai", "ml", "machine learning", "generative", "llm", "agent", "nlp")):
        extra.extend(["ai", "ml", "machine learning", "llm", "generative", "artificial intelligence", "nlp", "python"])
    if "python" in q_low:
        extra.extend(["python", "django", "fastapi", "flask", "backend"])
    if "full stack" in q_low or "fullstack" in q_low or "mern" in q_low:
        extra.extend(["full stack", "fullstack", "react", "node", "javascript", "typescript", "mern", "frontend", "backend"])
    if "backend" in q_low:
        extra.extend(["backend", "api", "python", "java", "node", "go", "microservices"])
    if "frontend" in q_low:
        extra.extend(["frontend", "react", "next", "typescript", "javascript", "ui"])
    if "power bi" in q_low or "bi developer" in q_low:
        extra.extend(["power bi", "powerbi", "bi", "analytics", "sql", "dashboard"])
    if "data analyst" in q_low or "business analyst" in q_low:
        extra.extend(["data analyst", "business analyst", "analytics", "sql", "excel", "bi"])
    if "software" in q_low:
        extra.extend(["software", "sde", "engineer", "developer", "backend", "full stack"])
    return list(dict.fromkeys([*tokens, *extra]))


def _matches_query_terms(query: str, title: str, desc_head: str = "") -> bool:
    tokens = _expand_query_tokens(query)
    if not tokens:
        return True
    title_low = (title or "").lower()
    hay = f"{title_low} {desc_head}".lower()
    # Prevent non-tech corporate/accounting/audit/sales/collections titles from matching generic "analyst"/"intern"/"data" boilerplate
    wants_business = any(k in query.lower() for k in ("business", "sales", "operations", "marketing", "product manager", "hr", "finance", "accounting", "audit", "tax"))
    if not wants_business and any(bad in title_low for bad in NON_TECH_ROLE_KEYWORDS):
        return False
    if not wants_business and any(bad in title_low for bad in ("internal audit", "chartered accountant", "tax", "payroll", "account executive", "sales executive", "business development", "telecaller", "collections", "resilience manager", "engagement manager", "assistant program manager", "accounting", "accounts payable", "accounts receivable", "procurement", "treasury", "bookkeep", "fp&a")):
        return False
    specific = [t for t in tokens if t not in ("intern", "junior", "fresher", "entry", "level", "developer", "engineer", "solution")]
    check_terms = specific or tokens
    title_hit = any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", title_low) for t in check_terms)
    if title_hit:
        return True
    desc_hit = any(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", hay) for t in check_terms)
    if not desc_hit:
        return False
    # Prevent duplicate 'wants_business' line below
    if wants_business:
        return True
    return bool(re.search(r"\b(engineer|developer|scientist|analyst|architect|sde|swe|mts|programmer|intern|trainee|software|data|ml|ai|python|java|stack|backend|frontend|devops|cloud|technical)\b", title_low))


async def _fetch_greenhouse_boards(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Queries public Greenhouse JSON boards without downloading giant HTML blobs for non-matching/international roles."""
    boards = [
        "glance", "groww", "stripe", "databricks", "cloudflare", "rubrik", "gitlab", "datadog",
        "mongodb", "cockroachlabs", "elastic", "coinbase", "scaleai", "anthropic",
        "figma", "vercel", "airtable", "slice", "zenoti", "druva", "postman",
    ]
    loc_low = location.lower().strip()
    wants_ind = not any(k in loc_low for k in ("usa", "united states", "uk", "europe", "canada", "international"))
    per_company_cap = max(3, min(6, (limit + 5) // 6))
    india_buckets: List[List[Dict[str, Any]]] = []
    remote_buckets: List[List[Dict[str, Any]]] = []
    try:
        sem = asyncio.Semaphore(10)
        async with httpx.AsyncClient(timeout=6.5, headers=HEADERS) as client:
            async def _get_gh(b: str):
                async with sem:
                    return await client.get(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs")
            resps = await asyncio.gather(*[_get_gh(b) for b in boards], return_exceptions=True)

            for b, r in zip(boards, resps):
                if isinstance(r, Exception) or getattr(r, "status_code", 0) != 200:
                    continue
                comp_india: List[Dict[str, Any]] = []
                comp_remote: List[Dict[str, Any]] = []
                for item in r.json().get("jobs", []):
                    title = item.get("title", "")
                    loc_name = (item.get("location") or {}).get("name", "")
                    loc_elig = classify_india_eligibility(loc_name, title, "", "Greenhouse Career Page")
                    if wants_ind and loc_elig["is_international_only"]:
                        continue
                    if not _matches_query_terms(query, title, ""):
                        continue
                    row = {
                        "id": item.get("id"),
                        "_board": b,
                        "title": title,
                        "company": b.title(),
                        "location": loc_name or "See career page",
                        "salary": "",
                        "experience_required": "",
                        "posted_date": (item.get("updated_at") or "")[:10],
                        "source": "Greenhouse Career Page",
                        "application_url": item.get("absolute_url", ""),
                        "description": f"{title} at {b.title()} ({loc_name or 'India'}).",
                        "employment_type": "Full-time",
                    }
                    if loc_elig["is_india_job"]:
                        comp_india.append(row)
                    else:
                        comp_remote.append(row)
                    if len(comp_india) >= per_company_cap and len(comp_remote) >= 2:
                        break
                if comp_india:
                    india_buckets.append(comp_india[:per_company_cap])
                if comp_remote:
                    remote_buckets.append(comp_remote[:3])

            jobs: List[Dict[str, Any]] = []
            for buckets in (india_buckets, remote_buckets):
                max_b = max((len(x) for x in buckets), default=0)
                for idx in range(max_b):
                    for bk in buckets:
                        if idx < len(bk) and len(jobs) < limit:
                            jobs.append(bk[idx])

            # Enrich only retained matched jobs with full descriptions (bounded concurrency & timeout)
            async def _enrich_gh(j: Dict[str, Any]) -> None:
                jid = j.pop("id", None)
                brd = j.pop("_board", "")
                if not jid or not brd:
                    return
                try:
                    async with sem:
                        dr = await client.get(f"https://boards-api.greenhouse.io/v1/boards/{brd}/jobs/{jid}", timeout=4.5)
                    if dr.status_code == 200:
                        raw_c = dr.json().get("content", "")
                        if raw_c:
                            desc = clean_html_preserving_sections(raw_c)[:3500]
                            j["description"] = desc
                            j["experience_required"] = _extract_experience_from_text(desc)
                except Exception:
                    pass

            if jobs:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(*[_enrich_gh(j) for j in jobs[:min(12, len(jobs))]], return_exceptions=True),
                        timeout=3.8,
                    )
                except asyncio.TimeoutError:
                    pass
                for j in jobs:
                    j.pop("id", None)
                    j.pop("_board", None)

        return jobs, {
            "source": "Greenhouse Career Pages",
            "status": "connected",
            "message": f"Fetched {len(jobs)} direct company career page jobs via Greenhouse API." if jobs else "Connected to Greenhouse public boards (0 matched current filters).",
            "search_url": "https://boards.greenhouse.io",
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {"source": "Greenhouse Career Pages", "status": "error", "message": str(exc), "search_url": "https://boards.greenhouse.io", "count": 0}


async def _fetch_ashby_boards(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Queries public Ashby JSON boards for verified India & Remote-India AI/tech openings."""
    boards = [
        "sarvam", "composio", "supabase", "elevenlabs", "anyscale",
        "perplexity", "replit", "langchain", "cohere", "posthog", "resend",
        "modal", "linear", "deepgram", "llamaindex",
    ]
    loc_low = location.lower().strip()
    wants_ind = not any(k in loc_low for k in ("usa", "united states", "uk", "europe", "canada", "international"))
    per_company_cap = max(3, min(6, (limit + 5) // 6))
    india_buckets: List[List[Dict[str, Any]]] = []
    remote_buckets: List[List[Dict[str, Any]]] = []
    try:
        sem = asyncio.Semaphore(8)
        async with httpx.AsyncClient(timeout=7.0, headers=HEADERS) as client:
            async def _get_ab(b: str):
                async with sem:
                    return await client.get(f"https://api.ashbyhq.com/posting-api/job-board/{b}")
            resps = await asyncio.gather(*[_get_ab(b) for b in boards], return_exceptions=True)
        for b, r in zip(boards, resps):
            if isinstance(r, Exception) or getattr(r, "status_code", 0) != 200:
                continue
            comp_india: List[Dict[str, Any]] = []
            comp_remote: List[Dict[str, Any]] = []
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc_name = item.get("location") or ""
                if not loc_name and isinstance(item.get("address"), dict):
                    loc_name = (item["address"].get("postalAddress") or {}).get("addressLocality") or ""
                if item.get("isRemote") and "remote" not in loc_name.lower():
                    loc_name = f"Remote{', ' + loc_name if loc_name else ''}"
                loc_elig = classify_india_eligibility(loc_name, title, "", "Ashby Career Page")
                if wants_ind and loc_elig["is_international_only"]:
                    continue
                raw_plain = item.get("descriptionPlain") or ""
                if not _matches_query_terms(query, title, raw_plain[:400]):
                    continue
                desc = (raw_plain or clean_html_preserving_sections(item.get("descriptionHtml") or ""))[:3500]
                row = {
                    "title": title,
                    "company": b.title(),
                    "location": loc_name or ("Remote" if item.get("isRemote") else "See career page"),
                    "salary": "",
                    "experience_required": _extract_experience_from_text(desc),
                    "posted_date": (item.get("publishedAt") or "")[:10],
                    "source": "Ashby Career Page",
                    "application_url": item.get("applyUrl") or item.get("jobUrl") or "",
                    "description": desc,
                    "employment_type": str(item.get("employmentType") or "Full-time").replace("FullTime", "Full-time"),
                    "work_mode": "Remote" if item.get("isRemote") else _infer_work_mode(desc, loc_name),
                }
                if loc_elig["is_india_job"]:
                    comp_india.append(row)
                else:
                    comp_remote.append(row)
                if len(comp_india) >= per_company_cap and len(comp_remote) >= 2:
                    break
            if comp_india:
                india_buckets.append(comp_india[:per_company_cap])
            if comp_remote:
                remote_buckets.append(comp_remote[:3])
        jobs: List[Dict[str, Any]] = []
        for buckets in (india_buckets, remote_buckets):
            max_b = max((len(x) for x in buckets), default=0)
            for idx in range(max_b):
                for bk in buckets:
                    if idx < len(bk) and len(jobs) < limit:
                        jobs.append(bk[idx])
        return jobs, {
            "source": "Ashby Career Pages",
            "status": "connected",
            "message": f"Fetched {len(jobs)} direct company career jobs via Ashby API." if jobs else "Connected to Ashby public boards (0 matched filters).",
            "search_url": "https://jobs.ashbyhq.com",
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {"source": "Ashby Career Pages", "status": "error", "message": str(exc), "search_url": "https://jobs.ashbyhq.com", "count": 0}


async def _fetch_company_ats_pages(query: str, location: str, limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Discovers live direct company career page postings on public Greenhouse/Lever boards."""
    from urllib.parse import urlparse, parse_qs, unquote
    search_q = f'(site:boards.greenhouse.io OR site:jobs.lever.co) "{query}" {location}'.strip()
    ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(search_q)}"
    jobs: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=HEADERS, follow_redirects=True) as client:
            resp = await client.get(ddg_url)
            if resp.status_code != 200:
                return [], {"source": "Company Career Pages", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": ddg_url, "count": 0}
            soup = BeautifulSoup(resp.text, "lxml")
            for res in soup.select(".result")[:limit]:
                a = res.select_one("a.result__a")
                snip = res.select_one(".result__snippet")
                if not a:
                    continue
                href = a.get("href", "")
                if "uddg=" in href:
                    qs = parse_qs(urlparse(href).query)
                    href = unquote(qs.get("uddg", [href])[0])
                if not ("greenhouse.io" in href or "lever.co" in href):
                    continue
                raw_title = a.get_text(" ", strip=True)
                parts = [p.strip() for p in re.split(r"\s[-–|@]\s|\sat\s", raw_title) if p.strip()]
                title = parts[0] if parts else raw_title
                # Infer company from URL path (e.g. boards.greenhouse.io/<company>/jobs/...)
                path_segs = [s for s in urlparse(href).path.split("/") if s]
                company = path_segs[0].replace("-", " ").title() if path_segs else (parts[1] if len(parts) > 1 else "Company Career Page")
                jobs.append({
                    "title": title[:120],
                    "company": company[:80],
                    "location": location or "See career page",
                    "salary": "",
                    "experience_required": "",
                    "posted_date": "Recent",
                    "source": "Company Career Page",
                    "application_url": href,
                    "description": snip.get_text(" ", strip=True) if snip else raw_title,
                    "employment_type": "Full-time",
                })
        return jobs, {
            "source": "Company Career Pages",
            "status": "connected" if jobs else "no_results",
            "message": f"Found {len(jobs)} direct Greenhouse/Lever career page listings." if jobs else "No direct ATS listings matched.",
            "search_url": ddg_url,
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {"source": "Company Career Pages", "status": "error", "message": str(exc), "search_url": ddg_url, "count": 0}


def _expand_related_roles(role: str) -> List[str]:
    low = role.lower()
    expansions: List[str] = []
    if "python" in low:
        expansions.extend(["Backend Developer", "Software Engineer"])
    elif "ai" in low or "ml" in low or "machine learning" in low:
        expansions.extend(["Machine Learning Engineer", "Data Scientist", "AI Engineer"])
    elif "full stack" in low or "fullstack" in low:
        expansions.extend(["Software Developer", "Backend Developer", "Frontend Developer"])
    elif "data" in low:
        expansions.extend(["Data Engineer", "Business Analyst", "Python Developer"])
    else:
        expansions.extend(["Software Developer", "Backend Engineer"])
    return [r for r in expansions if r.lower() != low][:2]


async def _fetch_lever_boards(query: str, location: str, limit: int = 12) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Queries public Lever JSON postings API for India-active company career openings."""
    boards = [
        "meesho", "cred", "hevodata", "pocketfm", "fampay", "zeta", "atlassian",
        "paytm", "khatabook", "moengage", "freshworks", "razorpay",
    ]
    loc_low = location.lower().strip()
    wants_ind = not any(k in loc_low for k in ("usa", "united states", "uk", "europe", "canada", "international"))
    per_company_cap = max(3, min(6, (limit + 5) // 6))
    india_buckets: List[List[Dict[str, Any]]] = []
    remote_buckets: List[List[Dict[str, Any]]] = []
    try:
        async with httpx.AsyncClient(timeout=7.5, headers=HEADERS) as client:
            resps = await asyncio.gather(
                *[client.get(f"https://api.lever.co/v0/postings/{b}?mode=json") for b in boards],
                return_exceptions=True,
            )
        for b, r in zip(boards, resps):
            if isinstance(r, Exception) or getattr(r, "status_code", 0) != 200:
                continue
            data = r.json() if isinstance(r.json(), list) else []
            comp_india: List[Dict[str, Any]] = []
            comp_remote: List[Dict[str, Any]] = []
            for item in data:
                title = item.get("text", "")
                cats = item.get("categories") or {}
                loc_name = cats.get("location") or ""
                loc_elig = classify_india_eligibility(loc_name, title, "", "Lever")
                if wants_ind and loc_elig["is_international_only"]:
                    continue
                desc = (item.get("descriptionPlain") or item.get("description") or "")[:3500]
                if not _matches_query_terms(query, title, desc[:400]):
                    continue
                created_ms = item.get("createdAt")
                pdate = ""
                if isinstance(created_ms, (int, float)):
                    pdate = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
                row = {
                    "title": title,
                    "company": b.title(),
                    "location": loc_name or "See career page",
                    "salary": "",
                    "experience_required": _extract_experience_from_text(desc),
                    "posted_date": pdate,
                    "source": "Lever",
                    "application_url": item.get("hostedUrl", ""),
                    "description": desc,
                    "employment_type": cats.get("commitment") or "Full-time",
                }
                if loc_elig["is_india_job"]:
                    comp_india.append(row)
                else:
                    comp_remote.append(row)
                if len(comp_india) >= per_company_cap and len(comp_remote) >= 2:
                    break
            if comp_india:
                india_buckets.append(comp_india[:per_company_cap])
            if comp_remote:
                remote_buckets.append(comp_remote[:3])
        jobs: List[Dict[str, Any]] = []
        for buckets in (india_buckets, remote_buckets):
            max_b = max((len(x) for x in buckets), default=0)
            for idx in range(max_b):
                for bk in buckets:
                    if idx < len(bk) and len(jobs) < limit:
                        jobs.append(bk[idx])
        return jobs, {
            "source": "Lever Career Pages",
            "status": "connected",
            "message": f"Fetched {len(jobs)} direct Lever openings." if jobs else "Connected to Lever public boards (0 matched filters).",
            "search_url": "https://jobs.lever.co",
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {"source": "Lever Career Pages", "status": "error", "message": str(exc), "search_url": "https://jobs.lever.co", "count": 0}


async def _fetch_jobicy(query: str, location: str, limit: int = 15) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = "https://jobicy.com/api/jobs"
    try:
        async with httpx.AsyncClient(timeout=9.0, headers=HEADERS) as client:
            resp = await client.get(url, params={"count": min(50, max(25, limit))})
            if resp.status_code != 200:
                resp = await client.get("https://jobicy.com/api/v2/remote-jobs", params={"count": min(50, max(25, limit))})
            if resp.status_code != 200:
                return [], {"source": "Jobicy", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://jobicy.com", "count": 0}
            data = resp.json()
        jobs: List[Dict[str, Any]] = []
        for item in data.get("jobs") or []:
            title = item.get("jobTitle") or ""
            desc = clean_html_preserving_sections(item.get("jobDescription") or item.get("jobExcerpt") or "")[:4500]
            lvl = item.get("jobLevel") or ""
            if not _matches_query_terms(query, title, desc[:500]):
                continue
            jobs.append({
                "title": title,
                "company": item.get("companyName") or "Remote Company",
                "location": item.get("jobGeo") or "Remote",
                "salary": "",
                "experience_required": lvl or _extract_experience_from_text(desc),
                "posted_date": (item.get("pubDate") or "")[:10],
                "source": "Jobicy",
                "application_url": item.get("url") or "",
                "description": desc,
                "employment_type": ", ".join(item.get("jobType") or ["Full-time"]) if isinstance(item.get("jobType"), list) else str(item.get("jobType") or "Full-time"),
                "work_mode": "Remote",
                "required_skills": _extract_skills_from_text(f"{title} {desc}"),
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "Jobicy", "status": "connected", "message": f"Fetched {len(jobs)} jobs via Jobicy public API.", "search_url": "https://jobicy.com", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Jobicy", "status": "error", "message": str(exc), "search_url": "https://jobicy.com", "count": 0}


async def _fetch_remoteok(query: str, limit: int = 15) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    url = "https://remoteok.com/api"
    q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
    try:
        async with httpx.AsyncClient(timeout=12.0, headers={"User-Agent": "CareerPilot-AI/3.0"}) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return [], {"source": "RemoteOK", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://remoteok.com", "count": 0}
            raw = resp.json()
        items = raw[1:] if isinstance(raw, list) and len(raw) > 1 else []
        jobs: List[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("position"):
                continue
            title = item.get("position") or ""
            tags = " ".join(item.get("tags") or [])
            desc = clean_html_preserving_sections(item.get("description") or "")[:4500]
            if not _matches_query_terms(query, title, f"{tags} {desc[:400]}"):
                continue
            app_u = item.get("apply_url") or item.get("url") or ""
            if app_u and not app_u.startswith("http"):
                app_u = f"https://remoteok.com{app_u}"
            jobs.append({
                "title": title,
                "company": item.get("company") or "Remote Company",
                "location": item.get("location") or "Remote",
                "salary": f"${item['salary_min']}-${item['salary_max']}" if item.get("salary_min") and item.get("salary_max") else "",
                "experience_required": _extract_experience_from_text(desc),
                "posted_date": (item.get("date") or "")[:10],
                "source": "RemoteOK",
                "application_url": app_u,
                "description": desc[:3500],
                "employment_type": "Full-time",
                "work_mode": "Remote",
                "required_skills": (item.get("tags") or [])[:12] or _extract_skills_from_text(desc),
            })
            if len(jobs) >= limit:
                break
        return jobs, {"source": "RemoteOK", "status": "connected", "message": f"Fetched {len(jobs)} jobs via RemoteOK public feed.", "search_url": "https://remoteok.com", "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "RemoteOK", "status": "error", "message": str(exc), "search_url": "https://remoteok.com", "count": 0}


def _with_honest_status(st: Dict[str, Any]) -> Dict[str, Any]:
    raw_st = st.get("status", "")
    cnt = int(st.get("count", 0) or 0)
    msg = st.get("message", "")
    out = dict(st)
    out["raw_status"] = raw_st
    out["status"] = normalize_honest_source_status(raw_st, cnt, msg)
    return out


async def _run_bounded_source(name: str, coro, timeout_s: float = 12.0) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Executes one source adapter under an isolated timeout so one slow portal never cancels fast sources."""
    try:
        return await asyncio.wait_for(coro, timeout=timeout_s)
    except asyncio.TimeoutError:
        return [], _with_honest_status({
            "source": name,
            "status": "unavailable",
            "message": f"{name} timed out after {int(timeout_s)}s; continuing with remaining sources.",
            "count": 0,
        })
    except Exception as exc:
        return [], _with_honest_status({
            "source": name,
            "status": "error",
            "message": str(exc),
            "count": 0,
        })


async def _gather_primary_india_boards(
    query: str,
    loc: str,
    limit: int,
    include_internships: bool = False,
    fresher_filter: bool = True,
    ats_query: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Primary India-focused sources: LinkedIn Jobs, Internshala, Greenhouse, Lever, Ashby, and company ATS pages."""
    per_board = max(20, min(60, limit))
    search_loc = loc.strip() or "India"
    q_ats = (ats_query or query).strip()
    tasks = [
        _run_bounded_source("LinkedIn Jobs", _fetch_linkedin_guest(query, search_loc, limit=per_board, fresher_filter=fresher_filter), timeout_s=14.0),
        _run_bounded_source("Internshala", _fetch_internshala_public(query, search_loc, limit=min(25, per_board)), timeout_s=9.0),
        _run_bounded_source("Greenhouse Career Pages", _fetch_greenhouse_boards(q_ats, search_loc, limit=min(60, per_board + 15)), timeout_s=16.0),
        _run_bounded_source("Lever Career Pages", _fetch_lever_boards(q_ats, search_loc, limit=min(50, per_board + 10)), timeout_s=14.0),
        _run_bounded_source("Ashby Career Pages", _fetch_ashby_boards(q_ats, search_loc, limit=min(50, per_board + 10)), timeout_s=14.0),
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    per_source_lists: List[List[Dict[str, Any]]] = []
    statuses: List[Dict[str, Any]] = []
    for item in results:
        if isinstance(item, Exception):
            statuses.append(_with_honest_status({"source": "Primary Source", "status": "unavailable", "message": str(item), "count": 0}))
            continue
        j_list, st = item
        per_source_lists.append(j_list)
        statuses.append(_with_honest_status(st))
    interleaved: List[Dict[str, Any]] = []
    max_len = max((len(lst) for lst in per_source_lists), default=0)
    for i in range(max_len):
        for lst in per_source_lists:
            if i < len(lst):
                interleaved.append(lst[i])
    return interleaved, statuses


async def _gather_remote_india_fallback(query: str, loc: str, limit: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Secondary public remote boards (used when primary India results are low or remote-open-to-India requested)."""
    per_board = max(15, min(35, limit))
    results = await asyncio.gather(
        _run_bounded_source("Remotive", _fetch_remotive(query, limit=per_board), timeout_s=10.0),
        _run_bounded_source("Arbeitnow", _fetch_arbeitnow(query, loc or "India", limit=per_board), timeout_s=10.0),
        _run_bounded_source("Himalayas", _fetch_himalayas(query, loc or "India", limit=per_board), timeout_s=10.0),
        _run_bounded_source("Jobicy", _fetch_jobicy(query, loc or "India", limit=min(15, per_board)), timeout_s=10.0),
        _run_bounded_source("RemoteOK", _fetch_remoteok(query, limit=min(15, per_board)), timeout_s=10.0),
    )
    all_items: List[Dict[str, Any]] = []
    statuses: List[Dict[str, Any]] = []
    for j_list, st in results:
        for it in j_list:
            it["is_fallback_board"] = True
        all_items.extend(j_list)
        statuses.append(_with_honest_status({**st, "message": f"[Remote Board] {st.get('message', '')}"}))
    return all_items, statuses


async def _gather_boards(query: str, loc: str, limit: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return await _gather_primary_india_boards(query, loc, limit)


async def run_job_hunter(
    user_id: str,
    role: str = "",
    skills: Optional[List[str]] = None,
    location: str = "",
    experience_level: str = "",
    work_mode: str = "",
    employment_type: str = "",
    limit: int = 20,
    conversation_id: Optional[str] = None,
    exclude_companies: Optional[List[str]] = None,
    posted_within_days: Optional[int] = None,
    roles: Optional[List[str]] = None,
    work_modes: Optional[List[str]] = None,
    employment_types: Optional[List[str]] = None,
    industries: Optional[List[str]] = None,
) -> Dict[str, Any]:
    async def _run_db(fn, *args, **kwargs):
        if db.active_mode == "supabase":
            return await asyncio.to_thread(fn, *args, **kwargs)
        return fn(*args, **kwargs)

    target_limit = max(1, min(60, int(limit or 20)))
    account_prefs_row = await _run_db(db.select_one, "job_preferences", user_id=user_id) or {}
    profile = await _run_db(db.select_one, "profiles", id=user_id) or {}
    conv = await _run_db(db.get_conversation, user_id, conversation_id) if conversation_id else None
    prefs = merge_effective_preferences(account_prefs_row, (conv or {}).get("preferences"))

    # Resolve the active resume for this conversation (or user's latest original resume)
    active_resume: Optional[Dict[str, Any]] = None
    conv_rid = (conv or {}).get("resume_id") or ((conv or {}).get("workflow_state") or {}).get("resume_id")
    if conv_rid:
        active_resume = await _run_db(db.select_one, "resumes", id=conv_rid, user_id=user_id)
    if not active_resume:
        all_resumes = await _run_db(db.select_all, "resumes", user_id=user_id, order_by="created_at")
        originals = [r for r in all_resumes if r.get("is_original")]
        active_resume = originals[0] if originals else (all_resumes[0] if all_resumes else None)
    resume_sd = (active_resume or {}).get("structured_data") or {}
    resume_meta = resume_sd.get("_file_meta") or {}
    resume_skills_all = list(dict.fromkeys([
        str(s).strip() for s in [
            *(resume_sd.get("skills") or []),
            *(resume_sd.get("programming_languages") or []),
            *(resume_sd.get("frameworks") or []),
            *(resume_sd.get("tools") or []),
            *(resume_sd.get("project_technologies") or []),
        ] if str(s).strip()
    ]))
    resume_inferred_roles = [str(r).strip() for r in (resume_meta.get("inferred_roles") or resume_sd.get("inferred_roles") or []) if str(r).strip()]
    if not resume_inferred_roles and resume_skills_all:
        from ..services.resume_parser import infer_roles_from_resume
        resume_inferred_roles = infer_roles_from_resume(resume_sd)

    target_roles_list = [r.strip() for r in (prefs.get("target_roles") or []) if r and r.strip()]
    passed_roles = [r.strip() for r in (roles or []) if r and r.strip()]
    if role.strip() and role.strip().lower() not in [r.lower() for r in target_roles_list] and not passed_roles:
        roles_pool = [role.strip()]
    else:
        roles_pool = list(dict.fromkeys([*passed_roles, *([role.strip()] if role.strip() else []), *target_roles_list]))
    # Blend resume-inferred roles when fewer than 3 roles exist (never overriding explicit single-role chat queries)
    if not role.strip() and not passed_roles and len(roles_pool) < 3 and resume_inferred_roles:
        for ir in resume_inferred_roles:
            if ir.lower() not in {r.lower() for r in roles_pool}:
                roles_pool.append(ir)
            if len(roles_pool) >= 5:
                break
    if not roles_pool:
        if resume_inferred_roles:
            roles_pool = resume_inferred_roles[:4]
        else:
            fallback_h = str(resume_sd.get("headline") or profile.get("headline") or "").strip()
            roles_pool = [fallback_h] if fallback_h else ["Software Developer"]
    eff_role = roles_pool[0]

    eff_skills_raw = list(dict.fromkeys([
        *(skills or []),
        *(prefs.get("skills") or []),
        *resume_skills_all,
        *(profile.get("skills") or []),
    ]))
    _low_prio_skills = {"html", "css", "html5", "css3", "git", "github", "ms office", "excel", "vs code", "vscode", "markdown", "json"}
    eff_skills = [
        *[s for s in eff_skills_raw if s.lower().strip() not in _low_prio_skills],
        *[s for s in eff_skills_raw if s.lower().strip() in _low_prio_skills],
    ]
    eff_skills_low = [s.lower() for s in eff_skills if len(s.strip()) >= 2]
    pref_locs_raw = [str(l).strip() for l in (prefs.get("preferred_locations") or []) if str(l).strip()]
    eff_location = location.strip() or ", ".join(pref_locs_raw) or profile.get("location") or "India"
    eff_exp = experience_level.strip() or prefs.get("experience_level") or "entry"
    pref_industries = [str(i).strip() for i in (industries if industries is not None else (prefs.get("preferred_industries") or [])) if str(i).strip()]
    custom_keywords = str(prefs.get("additional_requirements") or "").strip()
    raw_wm_list = work_modes if work_modes is not None else (prefs.get("work_modes") or [])
    pref_work_modes = [str(m).strip().lower() for m in raw_wm_list if str(m).strip() and str(m).strip().lower() != "any"]
    raw_et_list = employment_types if employment_types is not None else (prefs.get("employment_types") or [])
    pref_emp_types = [str(t).strip().lower() for t in raw_et_list if str(t).strip()]

    eff_work_mode = work_mode.strip().lower() or (pref_work_modes[0] if len(pref_work_modes) == 1 else (prefs.get("work_mode") or "any").lower())
    eff_emp_types = pref_emp_types or ([employment_type.strip().lower()] if employment_type.strip() else ([str(prefs.get("employment_type")).lower()] if prefs.get("employment_type") else []))
    eff_emp_type = employment_type.strip().lower() or (eff_emp_types[0] if len(eff_emp_types) == 1 else "")

    loc_low = eff_location.lower()
    loc_tokens = [x.strip().lower() for x in re.split(r"[,;]+", eff_location) if x.strip()]
    raw_cities = [
        tok for tok in loc_tokens
        if tok not in ("india", "pan india", "remote india", "remote – india", "remote - india", "remote", "hybrid", "on-site", "onsite")
    ]
    # Expand city synonyms so "Bangalore" matches "Bengaluru" and "Gurgaon" matches "Gurugram"
    selected_cities: List[str] = []
    for c in raw_cities:
        selected_cities.append(c)
        if c == "bangalore" and "bengaluru" not in selected_cities:
            selected_cities.append("bengaluru")
        elif c == "bengaluru" and "bangalore" not in selected_cities:
            selected_cities.append("bangalore")
        elif c == "gurgaon" and "gurugram" not in selected_cities:
            selected_cities.append("gurugram")
        elif c == "gurugram" and "gurgaon" not in selected_cities:
            selected_cities.append("gurgaon")
    explicit_intl = any(k in loc_low for k in ("usa", "united states", "us only", "uk", "united kingdom", "europe", "germany", "canada", "australia", "international", "global only"))
    wants_india = (not explicit_intl) and (
        "india" in loc_low
        or "pan india" in loc_low
        or "remote" in loc_low
        or any(c in loc_low for c in (*PRIORITY1_INDIA_CITIES, *PRIORITY2_INDIA_CITIES))
        or bool(selected_cities)
        or not eff_location.strip()
    )
    wants_remote_included = (
        "remote" in loc_low
        or eff_work_mode == "remote"
        or "remote" in pref_work_modes
    )
    # Only hard-reject non-remote jobs when user requested Remote-ONLY without specific cities / hybrid / onsite
    has_non_remote_locs = ("pan india" in loc_low) or bool(selected_cities) or ("hybrid" in loc_low) or ("onsite" in loc_low) or ("on-site" in loc_low)
    wants_remote_explicit = (
        (work_mode.lower() == "remote" and not has_non_remote_locs)
        or (pref_work_modes == ["remote"] and not has_non_remote_locs)
        or (eff_work_mode == "remote" and not pref_work_modes and not has_non_remote_locs)
        or (wants_remote_included and not has_non_remote_locs and not pref_work_modes)
    )
    eff_exp_low = eff_exp.lower()
    wants_mid_2_3 = any(k in eff_exp_low for k in ("2–3", "2-3", "3–5", "3-5", "mid", "senior", "5+", "4+", "3+", "lead", "experienced"))
    wants_1_2 = (not wants_mid_2_3) and any(k in eff_exp_low for k in ("1–2", "1-2"))
    wants_fresher = (not wants_mid_2_3) and (not wants_1_2) and (
        any(k in eff_exp_low for k in ("fresher", "entry", "0", "1", "graduate", "trainee", "intern", "junior"))
        or not eff_exp_low.strip()
    )

    # Search primary role on LinkedIn/Internshala and multi-role ATS batch cleanly
    query = eff_role.strip()
    ats_terms = list(roles_pool[:5])
    if eff_skills:
        ats_terms.extend([sk for sk in eff_skills[:6] if sk.lower() not in {t.lower() for t in ats_terms}])
    if custom_keywords:
        ats_terms.extend([kw.strip() for kw in re.split(r"[,;]+", custom_keywords) if len(kw.strip()) >= 2][:4])
    ats_query = ", ".join(ats_terms)
    search_city = "India"
    for p1 in (
        "Bengaluru", "Bangalore", "Noida", "Gurugram", "Gurgaon", "Delhi NCR", "Delhi",
        "Hyderabad", "Pune", "Mumbai", "Chennai", "Jaipur", "Patna", "Kolkata",
        "Ahmedabad", "Chandigarh", "Lucknow", "Indore", "Kochi",
    ):
        if p1.lower() in loc_low:
            search_city = p1
            break

    q_enc = quote_plus(query)
    loc_enc = quote_plus(search_city)
    naukri_slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")

    # Honest checks on primary Indian portals (Naukri login/JS, Indeed/Wellfound/Foundit/Cutshort restrictions)
    platform_checks = [
        _check_respectful_platform("Naukri.com", f"https://www.naukri.com/{naukri_slug}-jobs"),
        _check_respectful_platform("Indeed", f"https://www.indeed.com/jobs?q={q_enc}&l={loc_enc}"),
        _check_respectful_platform("Wellfound", f"https://wellfound.com/jobs?q={q_enc}"),
        _check_respectful_platform("Foundit", f"https://www.foundit.in/srp/results?query={q_enc}&locations={loc_enc}"),
        _check_respectful_platform("Cutshort", f"https://cutshort.io/jobs/{naukri_slug}-jobs"),
    ]

    search_deadline = time.monotonic() + (34.0 if target_limit >= 30 else 26.0)

    async def _step1_boards() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        # When user selects multiple Indian cities, search India broadly in Step 1 so all selected cities are covered
        use_all_india = (len(raw_cities) > 1) or (search_city == "India") or wants_remote_included
        step1_loc = "India" if use_all_india else search_city
        step1_timeout = 20.0 if target_limit >= 30 else 18.0
        try:
            return await asyncio.wait_for(
                _gather_primary_india_boards(
                    query,
                    step1_loc if wants_india else eff_location,
                    target_limit + 15,
                    include_internships=wants_fresher,
                    fresher_filter=wants_fresher,
                    ats_query=ats_query,
                ),
                timeout=step1_timeout,
            )
        except asyncio.TimeoutError:
            return [], [
                _with_honest_status({
                    "source": "Primary India Boards",
                    "status": "unavailable",
                    "message": f"Primary boards timed out after {int(step1_timeout)}s; continuing with fallback sources.",
                    "count": 0,
                })
            ]

    # Step 1: Primary Indian + India-active ATS sources across user roles
    (raw_jobs, source_statuses), check_statuses = await asyncio.gather(
        _step1_boards(),
        asyncio.gather(*platform_checks),
    )
    for item in raw_jobs:
        item["is_similar_role"] = False
    source_statuses.extend(_with_honest_status(cs) for cs in check_statuses)

    def _count_eligible_stage_a(items: List[Dict[str, Any]]) -> int:
        cnt = 0
        for it in items:
            reg = classify_india_eligibility(it.get("location", ""), it.get("title", ""), it.get("description", ""), it.get("source", ""))
            if wants_india and reg["is_international_only"]:
                continue
            it_loc = it.get("location") or eff_location or ""
            it_desc = it.get("description", "")
            it_wm = (it.get("work_mode") or _infer_work_mode(it_desc, it_loc)).lower().replace("-", "").replace(" ", "")
            if wants_remote_explicit and it_wm != "remote" and "remote" not in it_loc.lower():
                continue
            if posted_within_days and not _is_within_days(it.get("posted_date", ""), posted_within_days):
                continue
            r_ok, _ = check_role_eligibility(it.get("title", ""), it_desc, roles_pool)
            if not r_ok:
                continue
            elig_chk = analyze_experience_eligibility(it.get("title", ""), it_desc, it.get("experience_required", ""))
            if wants_fresher and (elig_chk["eligibility_code"] in ("EXPERIENCE_MANDATORY", "NOT_ELIGIBLE") or (elig_chk["min_years_required"] >= 2.5 and not elig_chk["freshers_eligible"])):
                continue
            if wants_1_2 and (elig_chk["min_years_required"] >= 3.5 and not elig_chk["freshers_eligible"]):
                continue
            cnt += 1
        return cnt

    expansion_note = ""
    india_viable = _count_eligible_stage_a(raw_jobs)

    # Step 2: Query additional explicit user-selected roles (roles_pool[1:3]) on LinkedIn/Internshala if needed
    for extra_role in roles_pool[1:3]:
        if india_viable >= target_limit or time.monotonic() >= search_deadline:
            break
        try:
            li_extra, _ = await asyncio.wait_for(
                _fetch_linkedin_guest(extra_role, search_city if wants_india else eff_location, limit=min(15, target_limit), fresher_filter=wants_fresher),
                timeout=max(4.0, min(10.0, search_deadline - time.monotonic())),
            )
            for item in li_extra:
                item["is_similar_role"] = False
            raw_jobs.extend(li_extra)
            india_viable = _count_eligible_stage_a(raw_jobs)
        except Exception:
            pass

    # Step 3: Broaden city to all-India if specific city count < target_limit
    if wants_india and search_city != "India" and india_viable < target_limit and time.monotonic() < search_deadline:
        try:
            all_in_items, _ = await asyncio.wait_for(
                _gather_primary_india_boards(query, "India", target_limit, include_internships=wants_fresher, fresher_filter=wants_fresher, ats_query=ats_query),
                timeout=max(5.0, min(12.0, search_deadline - time.monotonic())),
            )
            for item in all_in_items:
                item["is_similar_role"] = False
            raw_jobs.extend(all_in_items)
            india_viable = _count_eligible_stage_a(raw_jobs)
        except asyncio.TimeoutError:
            pass

    if india_viable < target_limit and time.monotonic() < search_deadline:
        expanded_roles = _expand_related_roles(eff_role)
        extra_jobs: List[Dict[str, Any]] = []
        try:
            exp_results = await asyncio.wait_for(
                asyncio.gather(
                    *[
                        _fetch_linkedin_guest(
                            alt_role,
                            search_city if wants_india else eff_location,
                            limit=min(12, target_limit),
                            fresher_filter=wants_fresher,
                        )
                        for alt_role in expanded_roles
                    ],
                    return_exceptions=True,
                ),
                timeout=max(4.0, min(10.0, search_deadline - time.monotonic())),
            )
            for alt_role, res_pair in zip(expanded_roles, exp_results):
                if isinstance(res_pair, Exception):
                    continue
                alt_items, _ = res_pair
                for item in alt_items:
                    item["is_similar_role"] = True
                    item["expansion_role"] = alt_role
                extra_jobs.extend(alt_items)
        except asyncio.TimeoutError:
            pass
        if extra_jobs:
            raw_jobs.extend(extra_jobs)
            expansion_note = f"Expanded to related technical India roles ({', '.join(expanded_roles)}) cleanly separated."

    # Step 4: Remote jobs open to India (always run if user requested Remote/Remote India, or if primary < target_limit)
    india_viable = _count_eligible_stage_a(raw_jobs)
    if (wants_remote_included or india_viable < target_limit) and time.monotonic() < search_deadline:
        try:
            fb_items, fb_statuses = await asyncio.wait_for(
                _gather_remote_india_fallback(ats_query if len(roles_pool) > 1 else query, eff_location, target_limit),
                timeout=max(5.0, min(12.0, search_deadline - time.monotonic())),
            )
            source_statuses.extend(fb_statuses)
            for item in fb_items:
                item["is_similar_role"] = False
            raw_jobs.extend(fb_items)
            if fb_items:
                expansion_note = (expansion_note + " Filtered secondary remote boards strictly to India-open / Worldwide postings.").strip()
        except asyncio.TimeoutError:
            pass

    # Build strict conversation-level deduplication sets so prior results NEVER repeat in this chat
    all_user_jobs = await _run_db(db.select_all, "jobs", user_id=user_id)
    user_jobs_by_id = {j["id"]: j for j in all_user_jobs}
    existing_by_ext = {j["external_id"]: j for j in all_user_jobs if j.get("external_id")}
    conv_job_ids = set(((conv or {}).get("workflow_state") or {}).get("job_ids") or [])
    already_shown_jobs = [user_jobs_by_id[jid] for jid in conv_job_ids if jid in user_jobs_by_id] if conversation_id else all_user_jobs

    seen_canon_urls = set()
    seen_title_comp_loc = set()
    seen_title_comp = set()
    for ej in already_shown_jobs:
        cu, tcl = _job_dedup_keys(ej.get("title", ""), ej.get("company", ""), ej.get("location", ""), ej.get("application_url", ""))
        if cu:
            seen_canon_urls.add(cu)
        seen_title_comp_loc.add(tcl)
        seen_title_comp.add(f"{re.sub(r'[^a-z0-9]+', ' ', ej.get('title', '').lower()).strip()}|{re.sub(r'[^a-z0-9]+', ' ', ej.get('company', '').lower()).strip()}")

    excl_comp_set = {c.strip().lower() for c in (exclude_companies or []) if c.strip()}
    search_session_id = hashlib.sha256(f"{user_id}|{utc_now()}".encode("utf-8")).hexdigest()[:12]
    now_iso = utc_now()

    # Load existing HR Radar posts & contacts for bidirectional Job <-> HR linking
    hr_rows = [r for r in await _run_db(db.select_all, "saved_searches", user_id=user_id) if r.get("query") == "__HR_RADAR__"]
    hr_by_company: Dict[str, Dict[str, Any]] = {}
    for hr in hr_rows:
        hf = hr.get("filters") or {}
        if conversation_id and hf.get("conversation_id") and hf.get("conversation_id") != conversation_id:
            continue
        hc = (hf.get("company") or "").strip().lower()
        if hc and hc not in ("see author profile", "unknown company", "see hiring thread", ""):
            hr_by_company.setdefault(hc, {"id": hr["id"], **hf})

    existing_contacts = await _run_db(db.select_all, "referral_contacts", user_id=user_id)
    existing_contact_keys = {
        ((c.get("company") or "").lower(), (c.get("name") or "").lower(), (c.get("linkedin_url") or "").lower())
        for c in existing_contacts
    }
    saved_recruiter_ids: List[str] = []

    saved_jobs: List[Dict[str, Any]] = []
    excluded_jobs: List[Dict[str, Any]] = []
    skipped_duplicates = 0
    exact_count = 0
    relaxed_count = 0
    unique_by_source: Dict[str, int] = {}
    rej_loc_by_source: Dict[str, int] = {}
    rej_role_by_source: Dict[str, int] = {}
    dedup_key_to_prep: Dict[str, Dict[str, Any]] = {}

    def _sort_priority_key(it: Dict[str, Any]) -> Tuple[int, int, int, int, int, float]:
        reg = classify_india_eligibility(it.get("location", ""), it.get("title", ""), it.get("description", ""), it.get("source", ""))
        prio_rank = reg.get("india_priority_rank", 9)
        sim_rank = 1 if it.get("is_similar_role") else 0
        loc_text_low = (it.get("location") or "").lower()
        city_match = (
            (not selected_cities and not wants_remote_included)
            or any(c in loc_text_low for c in selected_cities)
            or (wants_remote_included and (reg.get("is_remote_open_to_india") or "remote" in loc_text_low))
        )
        city_rank = 0 if city_match else 1
        ind_hits = _match_industries(f"{it.get('company', '')} {it.get('title', '')} {it.get('description', '')}", pref_industries)
        ind_rank = 0 if (ind_hits or not pref_industries) else 1
        kw_rank = 0
        if custom_keywords:
            kw_terms = [k.strip().lower() for k in re.split(r"[,;]+", custom_keywords) if len(k.strip()) >= 2]
            hay_kw = f"{it.get('title', '')} {it.get('description', '')[:800]}".lower()
            kw_rank = 0 if any(k in hay_kw for k in kw_terms) else 1
        w_mode_it = (it.get("work_mode") or _infer_work_mode(it.get("description", ""), it.get("location", ""))).lower().replace("-", "").replace(" ", "")
        wm_rank = 0 if (not pref_work_modes or w_mode_it in {m.replace("-", "").replace(" ", "") for m in pref_work_modes}) else 1
        skill_hits = 0
        if eff_skills_low:
            hay_sk = f"{it.get('title', '')} {' '.join(it.get('required_skills') or [])} {it.get('description', '')[:1000]}".lower()
            skill_hits = sum(1 for sk in eff_skills_low[:16] if sk in hay_sk)
        _, hrs = classify_freshness(it.get("posted_date", ""))
        return (kw_rank, ind_rank, wm_rank, city_rank, prio_rank, sim_rank, -skill_hits, 0 if hrs is not None else 1, hrs if hrs is not None else 999999.0)

    raw_jobs.sort(key=_sort_priority_key)

    role_filter_pool = roles_pool

    for item in raw_jobs:
        if len(saved_jobs) >= target_limit:
            break
        title = item.get("title", "").strip()
        company = item.get("company", "").strip()
        app_url = item.get("application_url", "").strip()
        loc_val = item.get("location") or eff_location or "Not specified"
        desc = item.get("description", "")
        src_name = item.get("source", "Public Board")
        if not title or not app_url:
            continue
        if _check_expired(f"{title} {desc}"):
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": "Listing marked expired/closed."})
            rej_role_by_source[src_name] = rej_role_by_source.get(src_name, 0) + 1
            continue
        if company.lower() in excl_comp_set:
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": "Company already shown in this conversation."})
            continue

        # STAGE A.1: Hard India geographic / remote-open-to-India filter
        india_elig = classify_india_eligibility(loc_val, title, desc, src_name)
        if wants_india and india_elig["is_international_only"]:
            rej_loc_by_source[src_name] = rej_loc_by_source.get(src_name, 0) + 1
            excluded_jobs.append({
                "title": title,
                "company": company,
                "source": src_name,
                "reason": f"Rejected by India filter ({loc_val} is outside India / US-locked / not explicitly open to India).",
            })
            continue

        w_mode = item.get("work_mode") or _infer_work_mode(desc, loc_val)
        w_mode_norm = w_mode.lower().replace("-", "").replace(" ", "")
        if wants_remote_explicit and w_mode_norm != "remote" and "remote" not in loc_val.lower():
            rej_loc_by_source[src_name] = rej_loc_by_source.get(src_name, 0) + 1
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": f"Work mode mismatch (requested Remote, job is {w_mode})."})
            continue
        if eff_emp_types == ["internship"] and "intern" not in f"{title} {item.get('employment_type', '')} {desc[:400]}".lower():
            rej_role_by_source[src_name] = rej_role_by_source.get(src_name, 0) + 1
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": "Employment type mismatch (requested Internship)."})
            continue
        if posted_within_days and not _is_within_days(item.get("posted_date", ""), posted_within_days):
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": f"Posted older than requested {posted_within_days} day window."})
            continue

        # STAGE A.2: Hard target role / non-technical business & sales filter
        role_ok, role_reason = check_role_eligibility(title, desc, role_filter_pool)
        if not role_ok:
            rej_role_by_source[src_name] = rej_role_by_source.get(src_name, 0) + 1
            excluded_jobs.append({"title": title, "company": company, "source": src_name, "reason": role_reason})
            continue

        # STAGE A.3: Hard fresher / 1-2yr / senior experience eligibility gate
        elig = analyze_experience_eligibility(title, desc, item.get("experience_required", ""))
        if wants_fresher and (elig["eligibility_code"] in ("EXPERIENCE_MANDATORY", "NOT_ELIGIBLE") or (elig["min_years_required"] >= 2.5 and not elig["freshers_eligible"])):
            rej_role_by_source[src_name] = rej_role_by_source.get(src_name, 0) + 1
            excluded_jobs.append({
                "title": title,
                "company": company,
                "source": src_name,
                "eligibility_code": elig["eligibility_code"],
                "reason": f"Mandatory experience gate ({elig['eligibility_code']}: {elig['mandatory_experience'] or '3+ years'}; freshers not eligible).",
            })
            continue
        if wants_1_2 and (elig["min_years_required"] >= 3.5 and not elig["freshers_eligible"]):
            rej_role_by_source[src_name] = rej_role_by_source.get(src_name, 0) + 1
            excluded_jobs.append({
                "title": title,
                "company": company,
                "source": src_name,
                "eligibility_code": elig["eligibility_code"],
                "reason": f"Experience gate exceeds 1-2 years ({elig['mandatory_experience'] or '3.5+ years'}).",
            })
            continue

        canon_u, tcl_key = _job_dedup_keys(title, company, loc_val, app_url)
        tc_key = f"{re.sub(r'[^a-z0-9]+', ' ', title.lower()).strip()}|{re.sub(r'[^a-z0-9]+', ' ', company.lower()).strip()}"

        if (canon_u and canon_u in seen_canon_urls) or tcl_key in seen_title_comp_loc or tc_key in seen_title_comp:
            skipped_duplicates += 1
            # Preserve multi-source attribution when the same opening appears on another platform
            existing_prep = (
                dedup_key_to_prep.get(canon_u)
                or dedup_key_to_prep.get(tcl_key)
                or dedup_key_to_prep.get(tc_key)
            )
            if existing_prep and isinstance(existing_prep.get("record"), dict):
                mb_ex = dict(existing_prep["record"].get("match_breakdown") or {})
                v2_ex = dict(mb_ex.get("v2_meta") or {})
                also = list(v2_ex.get("also_found_on") or [])
                if src_name and src_name != existing_prep.get("src_name") and src_name not in also:
                    also.append(src_name)
                    v2_ex["also_found_on"] = also
                    mb_ex["v2_meta"] = v2_ex
                    existing_prep["record"]["match_breakdown"] = mb_ex
            continue

        if canon_u:
            seen_canon_urls.add(canon_u)
        seen_title_comp_loc.add(tcl_key)
        seen_title_comp.add(tc_key)

        if item.get("is_similar_role"):
            relaxed_count += 1
            desc_prefix = f"[Similar / Related Role: '{item.get('expansion_role')}']\n"
            if not desc.startswith("[Similar"):
                desc = desc_prefix + desc
        else:
            exact_count += 1

        req_skills = item.get("required_skills") or _extract_skills_from_text(f"{title} {desc}")
        exp_req = item.get("experience_required") or _extract_experience_from_text(desc) or eff_exp
        ext_id = _make_external_id(title, company, app_url)
        unique_by_source[src_name] = unique_by_source.get(src_name, 0) + 1

        fresh_bucket, age_hours = classify_freshness(item.get("posted_date", ""))
        route_meta = classify_application_route_url(app_url, src_name, item)
        structured_jd = extract_structured_jd(
            desc,
            title=title,
            company=company,
            location=loc_val,
            work_mode=w_mode,
            salary=item.get("salary") or "",
            exp_req=exp_req,
            application_url=_canonical_url(app_url) or app_url,
            source=src_name,
        )
        formatted_desc = clean_html_preserving_sections(desc)
        if not structured_jd["full_jd_available"] and "Full job description unavailable" not in formatted_desc:
            formatted_desc = f"{structured_jd['jd_notice']}\n\n{formatted_desc}".strip()

        existing_rec = existing_by_ext.get(ext_id)
        is_reposted = bool(existing_rec and existing_rec.get("posted_date") and item.get("posted_date") and existing_rec.get("posted_date") != item.get("posted_date"))

        # Check matching HR post for this company
        comp_key = company.strip().lower()
        matched_hr = hr_by_company.get(comp_key)
        if not matched_hr and comp_key:
            for hck, hval in hr_by_company.items():
                if comp_key in hck or hck in comp_key:
                    matched_hr = hval
                    break

        matched_industries = _match_industries(f"{company} {title} {desc[:1200]}", pref_industries)
        v2_meta = {
            "freshness_bucket": fresh_bucket,
            "posted_age_hours": age_hours,
            "eligibility": elig,
            "eligibility_code": elig["eligibility_code"],
            "india_eligibility": india_elig,
            "matched_industries": matched_industries,
            "score_calculated": False,
            "is_similar_role": bool(item.get("is_similar_role")),
            "structured_jd": structured_jd,
            "full_jd_available": structured_jd["full_jd_available"],
            "jd_notice": structured_jd["jd_notice"],
            "application_route": route_meta,
            "discovered_recruiter": item.get("discovered_recruiter"),
            "linked_hr_post_id": matched_hr.get("id", "") if matched_hr else "",
            "linked_hr_author": matched_hr.get("author_name", "") if matched_hr else "",
            "linked_hr_url": (matched_hr.get("post_url") or matched_hr.get("linkedin_profile_url") or "") if matched_hr else "",
            "is_reposted": is_reposted,
            "data_confidence": "High" if src_name in ("Greenhouse Career Page", "Lever", "Ashby Career Page", "LinkedIn Jobs", "Internshala", "Remotive", "Arbeitnow") else "Medium",
            "last_verified_at": now_iso,
        }

        record = {
            "user_id": user_id,
            "external_id": ext_id,
            "title": title,
            "company": company,
            "location": loc_val,
            "work_mode": w_mode,
            "employment_type": item.get("employment_type") or employment_type or "Full-time",
            "salary": item.get("salary") or "",
            "experience_required": exp_req,
            "posted_date": item.get("posted_date") or "",
            "source": src_name,
            "application_url": _canonical_url(app_url) or app_url,
            "description": formatted_desc,
            "required_skills": req_skills,
            "is_duplicate": False,
            "is_expired": False,
            "match_breakdown": {"v2_meta": v2_meta},
            "selected": existing_rec.get("selected", False) if (existing_rec and existing_rec["id"] in conv_job_ids) else False,
            "application_status": existing_rec.get("application_status", "DISCOVERED") if existing_rec else "DISCOVERED",
            "status_history": [
                *((existing_rec or {}).get("status_history") or []),
                {
                    "status": "Discovered",
                    "changed_at": now_iso,
                    "first_discovered_at": (existing_rec or {}).get("discovered_at") or now_iso,
                    "last_checked_at": now_iso,
                    "freshness_bucket": fresh_bucket,
                    "search_session_id": search_session_id,
                    "conversation_id": conversation_id or "",
                    "note": f"Unique listing via {src_name} ({fresh_bucket})",
                },
            ][-8:],
            "discovered_at": (existing_rec or {}).get("discovered_at") or now_iso,
            "updated_at": now_iso,
        }
        item_prep = {
            "record": record,
            "rec_info": item.get("discovered_recruiter") or {},
            "company": company,
            "app_url": app_url,
            "src_name": src_name,
            "fresh_bucket": fresh_bucket,
            "age_hours": age_hours,
            "elig": elig,
        }
        saved_jobs.append(item_prep)
        if canon_u:
            dedup_key_to_prep[canon_u] = item_prep
        dedup_key_to_prep[tcl_key] = item_prep
        dedup_key_to_prep[tc_key] = item_prep

    if db.active_mode == "supabase" and saved_jobs:
        sem_up = asyncio.Semaphore(6)

        async def _persist_job_item(prep: Dict[str, Any]) -> Dict[str, Any]:
            async with sem_up:
                persisted = await asyncio.to_thread(db.upsert, "jobs", prep["record"], ["user_id", "external_id"])
            rec_info = prep["rec_info"]
            if rec_info.get("name"):
                ck = (prep["company"].lower(), rec_info["name"].lower(), (rec_info.get("linkedin_url") or "").lower())
                if ck not in existing_contact_keys:
                    existing_contact_keys.add(ck)
                    async with sem_up:
                        c_saved = await asyncio.to_thread(
                            db.upsert,
                            "referral_contacts",
                            {
                                "user_id": user_id,
                                "job_id": persisted["id"],
                                "name": rec_info["name"],
                                "designation": rec_info.get("designation") or "Job Poster / Recruiter",
                                "company": prep["company"],
                                "department": "Talent Acquisition / Hiring",
                                "linkedin_url": rec_info.get("linkedin_url") or "",
                                "email": "",
                                "email_verification_status": "Unavailable",
                                "relevance_reason": f"Public job poster / recruiter displayed on {prep['src_name']} job page. | Confidence: High | Evidence: {prep['app_url']}",
                                "source_url": rec_info.get("linkedin_url") or prep["app_url"],
                                "approval_status": "pending",
                                "created_at": now_iso,
                            },
                        )
                    saved_recruiter_ids.append(c_saved["id"])
            persisted["freshness_bucket"] = prep["fresh_bucket"]
            persisted["posted_age_hours"] = prep["age_hours"]
            persisted["eligibility"] = prep["elig"]
            return persisted

        persisted_results = await asyncio.gather(*[_persist_job_item(p) for p in saved_jobs], return_exceptions=True)
        saved_jobs = [r for r in persisted_results if isinstance(r, dict)]
    else:
        persisted_seq: List[Dict[str, Any]] = []
        for prep in saved_jobs:
            persisted = db.upsert("jobs", prep["record"], conflict_cols=["user_id", "external_id"])
            rec_info = prep["rec_info"]
            if rec_info.get("name"):
                ck = (prep["company"].lower(), rec_info["name"].lower(), (rec_info.get("linkedin_url") or "").lower())
                if ck not in existing_contact_keys:
                    existing_contact_keys.add(ck)
                    c_saved = db.upsert(
                        "referral_contacts",
                        {
                            "user_id": user_id,
                            "job_id": persisted["id"],
                            "name": rec_info["name"],
                            "designation": rec_info.get("designation") or "Job Poster / Recruiter",
                            "company": prep["company"],
                            "department": "Talent Acquisition / Hiring",
                            "linkedin_url": rec_info.get("linkedin_url") or "",
                            "email": "",
                            "email_verification_status": "Unavailable",
                            "relevance_reason": f"Public job poster / recruiter displayed on {prep['src_name']} job page. | Confidence: High | Evidence: {prep['app_url']}",
                            "source_url": rec_info.get("linkedin_url") or prep["app_url"],
                            "approval_status": "pending",
                            "created_at": now_iso,
                        },
                    )
                    saved_recruiter_ids.append(c_saved["id"])
            persisted["freshness_bucket"] = prep["fresh_bucket"]
            persisted["posted_age_hours"] = prep["age_hours"]
            persisted["eligibility"] = prep["elig"]
            persisted_seq.append(persisted)
        saved_jobs = persisted_seq

    if conversation_id and saved_jobs:
        await _run_db(db.append_conv_state_ids, user_id, conversation_id, "job_ids", [j["id"] for j in saved_jobs])
    if conversation_id and saved_recruiter_ids:
        await _run_db(db.append_conv_state_ids, user_id, conversation_id, "contact_ids", saved_recruiter_ids)

    # Enrich source transparency metrics (discovered vs retained vs rejected_by_location vs rejected_by_role vs access_restrictions)
    for st in source_statuses:
        src_key = st.get("source", "")
        matched_cnt = 0
        rej_loc = 0
        rej_role = 0
        for u_src, u_val in unique_by_source.items():
            if u_src.lower() in src_key.lower() or src_key.lower() in u_src.lower():
                matched_cnt += u_val
        for r_src, r_val in rej_loc_by_source.items():
            if r_src.lower() in src_key.lower() or src_key.lower() in r_src.lower():
                rej_loc += r_val
        for rr_src, rr_val in rej_role_by_source.items():
            if rr_src.lower() in src_key.lower() or src_key.lower() in rr_src.lower():
                rej_role += rr_val
        st["discovered"] = max(int(st.get("count", 0) or 0), matched_cnt)
        st["unique_retained"] = matched_cnt
        st["rejected_by_location"] = rej_loc
        st["rejected_by_role"] = rej_role
        if matched_cnt > 0:
            st["status"] = "Successfully searched"
        st["access_restrictions"] = "" if st.get("status", "").startswith("Successfully") else (st.get("message") or st.get("status", ""))
        st["checked_at"] = now_iso
        if st.get("raw_status") in ("connected", "ok", "no_results") and st["discovered"] == 0:
            st["status"] = "Successfully searched (0 matches)"

    # Deduplicate source_statuses by source name (combine counts across city fallback passes cleanly)
    dedup_statuses: List[Dict[str, Any]] = []
    idx_by_src: Dict[str, int] = {}
    for st in source_statuses:
        sk = (st.get("source") or "").strip().lower()
        if sk in idx_by_src:
            prev = dedup_statuses[idx_by_src[sk]]
            prev["discovered"] = max(int(prev.get("discovered") or 0), int(st.get("discovered") or 0), int(prev.get("unique_retained") or 0))
            if st.get("status", "").startswith("Successfully searched") and not prev.get("status", "").startswith("Successfully searched"):
                prev["status"] = st["status"]
                prev["message"] = st.get("message") or prev.get("message")
                prev["access_restrictions"] = ""
        else:
            idx_by_src[sk] = len(dedup_statuses)
            dedup_statuses.append(st)
    source_statuses = dedup_statuses

    await _run_db(
        db.upsert,
        "saved_searches",
        {
            "user_id": user_id,
            "query": query,
            "filters": {
                "location": eff_location,
                "experience_level": eff_exp,
                "work_mode": work_mode,
                "employment_type": employment_type,
                "requested_limit": target_limit,
                "conversation_id": conversation_id or "",
                "search_session_id": search_session_id,
            },
            "source_status": source_statuses,
            "results_count": len(saved_jobs),
            "created_at": now_iso,
        },
    )

    return {
        "query": query,
        "location": eff_location,
        "requested_limit": target_limit,
        "search_session_id": search_session_id,
        "jobs": saved_jobs,
        "total_found": len(saved_jobs),
        "raw_retrieved_count": len(raw_jobs),
        "exact_matches_count": exact_count,
        "relaxed_matches_count": relaxed_count,
        "expansion_note": expansion_note,
        "duplicates_flagged": skipped_duplicates,
        "excluded_jobs": excluded_jobs[:40],
        "excluded_count": len(excluded_jobs),
        "source_statuses": source_statuses,
        "skills_used": eff_skills[:15],
        "roles_used": roles_pool[:5],
        "resume_id": (active_resume or {}).get("id", ""),
        "resume_version": (active_resume or {}).get("version", 1),
        "resume_filename": (active_resume or {}).get("title") or (resume_meta.get("filename") if isinstance(resume_meta, dict) else "") or "",
    }


async def check_all_job_sources() -> List[Dict[str, Any]]:
    """Checks live availability of primary Indian + optional fallback job platforms without bypassing protections."""
    results = await asyncio.gather(
        _fetch_linkedin_guest("Python Developer", "India", limit=2),
        _check_respectful_platform("Naukri.com", "https://www.naukri.com/python-developer-jobs"),
        _fetch_internshala_public("Python", "India", limit=2),
        _fetch_greenhouse_boards("Engineer", "India", limit=2),
        _fetch_lever_boards("Engineer", "India", limit=2),
        _fetch_ashby_boards("Engineer", "India", limit=2),
        _check_respectful_platform("Indeed", "https://www.indeed.com/jobs?q=python+developer&l=India"),
        _check_respectful_platform("Wellfound", "https://wellfound.com/jobs"),
        _check_respectful_platform("Foundit", "https://www.foundit.in/srp/results?query=python&locations=India"),
        _check_respectful_platform("Cutshort", "https://cutshort.io/jobs/python-developer-jobs"),
        _fetch_remotive("Python", limit=2),
        _fetch_arbeitnow("Python", "India", limit=2),
    )
    statuses: List[Dict[str, Any]] = []
    for item in results:
        st = item[1] if isinstance(item, tuple) else item
        statuses.append(_with_honest_status(st))
    return statuses

