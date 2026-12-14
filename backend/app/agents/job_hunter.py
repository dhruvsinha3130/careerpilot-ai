import asyncio
import hashlib
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse, parse_qs, urlencode, urlunparse
import httpx
from bs4 import BeautifulSoup

from ..database import db, utc_now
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
    m = re.search(r"(\d+\s*[-–to]+\s*\d+\s*\+?\s*years?|\d+\+\s*years?|entry[\s\-]level|fresher|intern)", text, re.I)
    return m.group(0).strip() if m else ""


def _infer_work_mode(text: str, location: str) -> str:
    combo = f"{text} {location}".lower()
    if "remote" in combo:
        return "Remote"
    if "hybrid" in combo:
        return "Hybrid"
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
    """Detects nuanced fresher eligibility vs mandatory experience without blind rejection."""
    combo = f"{title} {exp_req} {desc[:2500]}".lower()
    freshers_can_apply = any(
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
            "intern",
        )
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

    t_low = title.lower()
    senior_title = any(
        re.search(r"\b" + re.escape(k) + r"\b", t_low)
        for k in ("senior", "sr", "staff", "principal", "lead", "architect", "manager", "director", "head")
    )
    if senior_title and not freshers_can_apply:
        mandatory_years = max(mandatory_years, 3.0)
        if not mandatory_str:
            mandatory_str = "Senior / Leadership level (3+ years implied)"

    if freshers_can_apply and mandatory_years <= 1.0:
        freshers_eligible = True
    elif mandatory_years == 0.0 and any(k in t_low for k in ("intern", "trainee", "junior", "associate", "fresher", "graduate", "entry")):
        freshers_eligible = True
    else:
        freshers_eligible = mandatory_years == 0.0 and not senior_title

    zero_to_one_ok = freshers_eligible or mandatory_years <= 1.0
    zero_to_two_ok = zero_to_one_ok or mandatory_years <= 2.0

    # V3 9-tier Experience Eligibility Code
    if "intern" in t_low or "intern" in (exp_req or "").lower():
        elig_code = "INTERNSHIP_ELIGIBLE"
    elif mandatory_years >= 2.5 and not freshers_eligible:
        elig_code = "EXPERIENCE_MANDATORY"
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


async def _fetch_linkedin_guest(query: str, location: str, limit: int = 15) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    search_url = f"https://www.linkedin.com/jobs/search/?keywords={quote_plus(query)}&location={quote_plus(location)}"
    api_url = (
        f"https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        f"?keywords={quote_plus(query)}&location={quote_plus(location)}&start=0"
    )
    jobs: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS, follow_redirects=True) as client:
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
            cards = soup.select("li")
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

            # Enrich top 8 LinkedIn jobs with full JD, direct ATS/external URL, Easy Apply check, and public poster/recruiter card
            for j in jobs[:8]:
                try:
                    m = re.search(r"-(\d+)/?$", j["application_url"])
                    if m:
                        detail_url = f"https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/{m.group(1)}"
                        dr = await client.get(detail_url)
                        if dr.status_code == 200:
                            dsoup = BeautifulSoup(dr.text, "lxml")
                            desc_el = dsoup.select_one(".show-more-less-html__markup") or dsoup.select_one(".description__text")
                            if desc_el:
                                j["description"] = desc_el.get_text(" ", strip=True)[:3500]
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
    url = f"https://remotive.com/api/remote-jobs?search={quote_plus(query)}"
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return [], {"source": "Remotive API", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": f"https://remotive.com/remote-jobs?search={quote_plus(query)}", "count": 0}
            data = resp.json()
        jobs = []
        for item in data.get("jobs", [])[:limit]:
            desc = BeautifulSoup(item.get("description", ""), "lxml").get_text(" ", strip=True)
            jobs.append({
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": item.get("candidate_required_location") or "Remote",
                "salary": item.get("salary") or "",
                "experience_required": _extract_experience_from_text(desc),
                "posted_date": (item.get("publication_date") or "")[:10],
                "source": "Remotive",
                "application_url": item.get("url", ""),
                "description": desc[:3500],
                "employment_type": (item.get("job_type") or "Full-time").replace("_", " ").title(),
                "work_mode": "Remote",
                "required_skills": item.get("tags") or _extract_skills_from_text(desc),
            })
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


async def _fetch_internshala_public(query: str, location: str, limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-") or "software-development"
    url = f"https://internshala.com/jobs/{slug}-jobs/"
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=HEADERS, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code in (403, 429) or "cf-browser-verification" in resp.text.lower() or "captcha" in resp.text.lower():
                return [], {
                    "source": "Internshala",
                    "status": "protected",
                    "message": "Protected by anti-bot / Cloudflare check. Use direct link to browse.",
                    "search_url": url,
                    "count": 0,
                }
            if resp.status_code != 200:
                return [], {"source": "Internshala", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": url, "count": 0}
            soup = BeautifulSoup(resp.text, "lxml")
            cards = soup.select(".individual_internship")
            jobs = []
            for c in cards[:limit]:
                t_el = c.select_one("h3.job-internship-name a") or c.select_one("a.job-title-href")
                comp_el = c.select_one(".company-name") or c.select_one(".company_name")
                loc_el = c.select_one(".locations a") or c.select_one("#location_names")
                sal_el = c.select_one(".stipend")
                if not t_el:
                    continue
                href = t_el.get("href", "")
                if href.startswith("/"):
                    href = f"https://internshala.com{href}"
                jobs.append({
                    "title": t_el.get_text(strip=True),
                    "company": comp_el.get_text(strip=True) if comp_el else "Company",
                    "location": loc_el.get_text(strip=True) if loc_el else location or "India",
                    "salary": sal_el.get_text(strip=True) if sal_el else "",
                    "experience_required": "Entry / Internship",
                    "posted_date": "Recent",
                    "source": "Internshala",
                    "application_url": href,
                    "description": f"{t_el.get_text(strip=True)} at {comp_el.get_text(strip=True) if comp_el else ''}.",
                    "employment_type": "Full-time / Internship",
                })
            status = "connected" if jobs else "protected"
            msg = f"Fetched {len(jobs)} jobs." if jobs else "Dynamic JS/anti-bot rendering on Internshala; open link directly."
            return jobs, {"source": "Internshala", "status": status, "message": msg, "search_url": url, "count": len(jobs)}
    except Exception as exc:
        return [], {"source": "Internshala", "status": "error", "message": str(exc), "search_url": url, "count": 0}


async def _check_respectful_platform(name: str, search_url: str, probe_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Checks public availability without ever bypassing login, Cloudflare, or CAPTCHA.
    Returns honest connection status + direct pre-filled search URL.
    """
    target = probe_url or search_url
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=HEADERS, follow_redirects=True) as client:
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


async def _fetch_greenhouse_boards(query: str, location: str, limit: int = 8) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Queries public Greenhouse JSON boards for real company career openings."""
    boards = ["stripe", "databricks", "figma", "razorpay", "postman", "groww", "cloudflare", "anthropic"]
    q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
    loc_low = location.lower().strip()
    jobs: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=HEADERS) as client:
            resps = await asyncio.gather(
                *[client.get(f"https://boards-api.greenhouse.io/v1/boards/{b}/jobs?content=true") for b in boards],
                return_exceptions=True,
            )
        for b, r in zip(boards, resps):
            if isinstance(r, Exception) or getattr(r, "status_code", 0) != 200:
                continue
            for item in r.json().get("jobs", []):
                title = item.get("title", "")
                loc_name = (item.get("location") or {}).get("name", "")
                desc = BeautifulSoup(item.get("content", ""), "lxml").get_text(" ", strip=True)
                if q_terms and not any(t in f"{title} {desc[:400]}".lower() for t in q_terms):
                    continue
                if loc_low and loc_low not in ("anywhere", "all") and loc_low not in loc_name.lower() and "remote" not in loc_name.lower():
                    continue
                jobs.append({
                    "title": title,
                    "company": b.title(),
                    "location": loc_name or "See career page",
                    "salary": "",
                    "experience_required": _extract_experience_from_text(desc),
                    "posted_date": (item.get("updated_at") or "")[:10],
                    "source": "Greenhouse Career Page",
                    "application_url": item.get("absolute_url", ""),
                    "description": desc[:3500],
                    "employment_type": "Full-time",
                })
                if len(jobs) >= limit:
                    break
            if len(jobs) >= limit:
                break
        return jobs, {
            "source": "Greenhouse Career Pages",
            "status": "connected",
            "message": f"Fetched {len(jobs)} direct company career page jobs via Greenhouse API." if jobs else "Connected to Greenhouse public boards (0 matched current filters).",
            "search_url": "https://boards.greenhouse.io",
            "count": len(jobs),
        }
    except Exception as exc:
        return [], {"source": "Greenhouse Career Pages", "status": "error", "message": str(exc), "search_url": "https://boards.greenhouse.io", "count": 0}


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
    """Queries public Lever JSON postings API for real company career openings."""
    boards = ["netflix", "palantir", "plaid", "shieldai", "wealthfront", "attentive", "imbue"]
    q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
    loc_low = location.lower().strip()
    jobs: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=HEADERS) as client:
            resps = await asyncio.gather(
                *[client.get(f"https://api.lever.co/v0/postings/{b}?mode=json") for b in boards],
                return_exceptions=True,
            )
        for b, r in zip(boards, resps):
            if isinstance(r, Exception) or getattr(r, "status_code", 0) != 200:
                continue
            data = r.json() if isinstance(r.json(), list) else []
            for item in data:
                title = item.get("text", "")
                cats = item.get("categories") or {}
                loc_name = cats.get("location") or ""
                desc = (item.get("descriptionPlain") or item.get("description") or "")[:3500]
                if q_terms and not any(t in f"{title} {desc[:400]}".lower() for t in q_terms):
                    continue
                if loc_low and loc_low not in ("anywhere", "all", "india", "remote") and loc_low not in loc_name.lower() and "remote" not in loc_name.lower():
                    continue
                created_ms = item.get("createdAt")
                pdate = ""
                if isinstance(created_ms, (int, float)):
                    pdate = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
                jobs.append({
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
                })
                if len(jobs) >= limit:
                    break
            if len(jobs) >= limit:
                break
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
    url = "https://jobicy.com/api/v2/remote-jobs"
    q_terms = [t.lower() for t in re.split(r"[\s,/]+", query) if len(t) > 1]
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS) as client:
            resp = await client.get(url, params={"count": min(50, max(20, limit))})
            if resp.status_code != 200:
                return [], {"source": "Jobicy", "status": "unavailable", "message": f"HTTP {resp.status_code}", "search_url": "https://jobicy.com", "count": 0}
            data = resp.json()
        jobs: List[Dict[str, Any]] = []
        for item in data.get("jobs") or []:
            title = item.get("jobTitle") or ""
            desc = BeautifulSoup(item.get("jobDescription") or item.get("jobExcerpt") or "", "lxml").get_text(" ", strip=True)
            lvl = item.get("jobLevel") or ""
            hay = f"{title} {desc[:500]}".lower()
            if q_terms and not any(t in hay for t in q_terms):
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
                "description": desc[:3500],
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
            desc = BeautifulSoup(item.get("description") or "", "lxml").get_text(" ", strip=True)
            if q_terms and not any(t in f"{title} {tags} {desc[:400]}".lower() for t in q_terms):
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


async def _gather_boards(query: str, loc: str, limit: int) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    per_board = max(15, min(35, limit))
    tasks = [
        _fetch_linkedin_guest(query, loc, limit=per_board),
        _fetch_remotive(query, limit=per_board),
        _fetch_arbeitnow(query, loc, limit=per_board),
        _fetch_jobicy(query, loc, limit=min(20, per_board)),
        _fetch_remoteok(query, limit=min(20, per_board)),
        _fetch_himalayas(query, loc, limit=per_board),
        _fetch_greenhouse_boards(query, loc, limit=min(25, per_board)),
        _fetch_lever_boards(query, loc, limit=min(20, per_board)),
        _fetch_themuse(query, loc, limit=per_board),
        _fetch_company_ats_pages(query, loc, limit=min(15, per_board)),
        _fetch_internshala_public(query, loc, limit=min(15, per_board)),
    ]
    results = await asyncio.gather(*tasks)
    per_source_lists: List[List[Dict[str, Any]]] = []
    statuses: List[Dict[str, Any]] = []
    for j_list, st in results:
        per_source_lists.append(j_list)
        statuses.append(st)
    interleaved: List[Dict[str, Any]] = []
    max_len = max((len(lst) for lst in per_source_lists), default=0)
    for i in range(max_len):
        for lst in per_source_lists:
            if i < len(lst):
                interleaved.append(lst[i])
    return interleaved, statuses


async def run_job_hunter(
    user_id: str,
    role: str = "",
    skills: Optional[List[str]] = None,
    location: str = "",
    experience_level: str = "",
    work_mode: str = "",
    employment_type: str = "",
    limit: int = 25,
    conversation_id: Optional[str] = None,
    exclude_companies: Optional[List[str]] = None,
    posted_within_days: Optional[int] = None,
) -> Dict[str, Any]:
    target_limit = max(1, min(60, int(limit or 25)))
    prefs = db.select_one("job_preferences", user_id=user_id) or {}
    profile = db.select_one("profiles", id=user_id) or {}
    conv = db.get_conversation(user_id, conversation_id) if conversation_id else None
    if conv and conv.get("preferences"):
        prefs = {**prefs, **conv["preferences"]}

    eff_role = role.strip() or ", ".join(prefs.get("target_roles") or []) or profile.get("headline") or "Python Software Developer"
    eff_skills = skills or prefs.get("skills") or profile.get("skills") or []
    eff_location = location.strip() or ", ".join(prefs.get("preferred_locations") or []) or profile.get("location") or "India"
    eff_exp = experience_level.strip() or prefs.get("experience_level") or "fresher"

    query = eff_role
    if eff_skills and len(query.split()) <= 2:
        query = f"{eff_role} {' '.join(eff_skills[:2])}".strip()

    q_enc = quote_plus(query)
    loc_enc = quote_plus(eff_location or "India")
    naukri_slug = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")

    platform_checks = [
        _check_respectful_platform("Indeed", f"https://www.indeed.com/jobs?q={q_enc}&l={loc_enc}"),
        _check_respectful_platform("Naukri.com", f"https://www.naukri.com/{naukri_slug}-jobs"),
        _check_respectful_platform("Wellfound", f"https://wellfound.com/jobs?q={q_enc}"),
        _check_respectful_platform("Foundit", f"https://www.foundit.in/srp/results?query={q_enc}&locations={loc_enc}"),
        _check_respectful_platform("Cutshort", f"https://cutshort.io/jobs/{naukri_slug}-jobs"),
    ]

    (raw_jobs, source_statuses), check_statuses = await asyncio.gather(
        _gather_boards(query, eff_location, target_limit + 25),
        asyncio.gather(*platform_checks),
    )
    for item in raw_jobs:
        item["is_similar_role"] = False
    source_statuses.extend(check_statuses)

    # Adaptive expansion pass ONLY if primary unique count looks small
    expansion_note = ""
    if len(raw_jobs) < target_limit + 10:
        expanded_roles = _expand_related_roles(eff_role)
        extra_jobs: List[Dict[str, Any]] = []
        for alt_role in expanded_roles:
            if len(raw_jobs) + len(extra_jobs) >= target_limit + 30:
                break
            alt_items, _ = await _gather_boards(alt_role, eff_location or "Remote", target_limit)
            for item in alt_items:
                item["is_similar_role"] = True
                item["expansion_role"] = alt_role
            extra_jobs.extend(alt_items)
        if extra_jobs:
            raw_jobs.extend(extra_jobs)
            expansion_note = (
                f"Expanded search to closely related titles ({', '.join(expanded_roles)}) "
                f"to bring more unique opportunities."
            )

    # Build strict conversation-level deduplication sets so prior results NEVER repeat in this chat
    all_user_jobs = db.select_all("jobs", user_id=user_id)
    user_jobs_by_id = {j["id"]: j for j in all_user_jobs}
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

    # Load existing HR Radar posts & contacts for Priority 5/9 bidirectional Job <-> HR linking
    hr_rows = [r for r in db.select_all("saved_searches", user_id=user_id) if r.get("query") == "__HR_RADAR__"]
    hr_by_company: Dict[str, Dict[str, Any]] = {}
    for hr in hr_rows:
        hf = hr.get("filters") or {}
        if conversation_id and hf.get("conversation_id") and hf.get("conversation_id") != conversation_id:
            continue
        hc = (hf.get("company") or "").strip().lower()
        if hc and hc not in ("see author profile", "unknown company", "see hiring thread", ""):
            hr_by_company.setdefault(hc, {"id": hr["id"], **hf})

    existing_contacts = db.select_all("referral_contacts", user_id=user_id)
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

    def _sort_freshness_key(it: Dict[str, Any]) -> Tuple[int, float]:
        _, hrs = classify_freshness(it.get("posted_date", ""))
        if hrs is None:
            return (1, 999999.0)
        return (0, hrs)

    raw_jobs.sort(key=_sort_freshness_key)

    eff_exp_low = eff_exp.lower()
    wants_senior = any(k in eff_exp_low for k in ("senior", "5+", "4+", "3+", "lead", "experienced (3"))
    wants_fresher = (not wants_senior) or any(k in eff_exp_low for k in ("fresher", "entry", "0", "1", "2", "graduate", "trainee", "intern", "junior"))

    for item in raw_jobs:
        if len(saved_jobs) >= target_limit:
            break
        title = item.get("title", "").strip()
        company = item.get("company", "").strip()
        app_url = item.get("application_url", "").strip()
        loc_val = item.get("location") or eff_location or "Not specified"
        desc = item.get("description", "")
        if not title or not app_url:
            continue
        if _check_expired(f"{title} {desc}"):
            excluded_jobs.append({"title": title, "company": company, "source": item.get("source", ""), "reason": "Listing marked expired/closed."})
            continue
        if company.lower() in excl_comp_set:
            excluded_jobs.append({"title": title, "company": company, "source": item.get("source", ""), "reason": "Company already shown in this conversation."})
            continue
        w_mode = item.get("work_mode") or _infer_work_mode(desc, loc_val)
        if work_mode.lower() == "remote" and w_mode.lower() != "remote" and "remote" not in loc_val.lower():
            excluded_jobs.append({"title": title, "company": company, "source": item.get("source", ""), "reason": f"Work mode mismatch (requested Remote, job is {w_mode})."})
            continue
        if posted_within_days and not _is_within_days(item.get("posted_date", ""), posted_within_days):
            excluded_jobs.append({"title": title, "company": company, "source": item.get("source", ""), "reason": f"Posted older than requested {posted_within_days} day window."})
            continue

        elig = analyze_experience_eligibility(title, desc, item.get("experience_required", ""))
        if wants_fresher and (elig["eligibility_code"] in ("EXPERIENCE_MANDATORY", "NOT_ELIGIBLE") or (elig["min_years_required"] >= 2.5 and not elig["freshers_eligible"])):
            excluded_jobs.append({
                "title": title,
                "company": company,
                "source": item.get("source", ""),
                "eligibility_code": elig["eligibility_code"],
                "reason": f"Mandatory experience gate ({elig['eligibility_code']}: {elig['mandatory_experience'] or '3+ years'}; freshers not eligible).",
            })
            continue

        canon_u, tcl_key = _job_dedup_keys(title, company, loc_val, app_url)
        tc_key = f"{re.sub(r'[^a-z0-9]+', ' ', title.lower()).strip()}|{re.sub(r'[^a-z0-9]+', ' ', company.lower()).strip()}"

        if (canon_u and canon_u in seen_canon_urls) or tcl_key in seen_title_comp_loc or tc_key in seen_title_comp:
            skipped_duplicates += 1
            continue

        if canon_u:
            seen_canon_urls.add(canon_u)
        seen_title_comp_loc.add(tcl_key)
        seen_title_comp.add(tc_key)

        if item.get("is_similar_role"):
            relaxed_count += 1
            desc_prefix = f"[Similar / Relaxed Match via '{item.get('expansion_role')}'] "
            if not desc.startswith("[Similar"):
                desc = desc_prefix + desc
        else:
            exact_count += 1

        req_skills = item.get("required_skills") or _extract_skills_from_text(f"{title} {desc}")
        exp_req = item.get("experience_required") or _extract_experience_from_text(desc) or eff_exp
        ext_id = _make_external_id(title, company, app_url)
        src_name = item.get("source", "Public Board")
        unique_by_source[src_name] = unique_by_source.get(src_name, 0) + 1

        fresh_bucket, age_hours = classify_freshness(item.get("posted_date", ""))
        route_meta = classify_application_route_url(app_url, src_name, item)
        existing_rec = db.select_one("jobs", user_id=user_id, external_id=ext_id)
        is_reposted = bool(existing_rec and existing_rec.get("posted_date") and item.get("posted_date") and existing_rec.get("posted_date") != item.get("posted_date"))

        # Check matching HR post for this company
        comp_key = company.strip().lower()
        matched_hr = hr_by_company.get(comp_key)
        if not matched_hr and comp_key:
            for hck, hval in hr_by_company.items():
                if comp_key in hck or hck in comp_key:
                    matched_hr = hval
                    break

        v2_meta = {
            "freshness_bucket": fresh_bucket,
            "posted_age_hours": age_hours,
            "eligibility": elig,
            "eligibility_code": elig["eligibility_code"],
            "application_route": route_meta,
            "discovered_recruiter": item.get("discovered_recruiter"),
            "linked_hr_post_id": matched_hr.get("id", "") if matched_hr else "",
            "linked_hr_author": matched_hr.get("author_name", "") if matched_hr else "",
            "linked_hr_url": (matched_hr.get("post_url") or matched_hr.get("linkedin_profile_url") or "") if matched_hr else "",
            "is_reposted": is_reposted,
            "data_confidence": "High" if src_name in ("Greenhouse Career Page", "Lever", "Remotive", "Arbeitnow", "Himalayas", "Jobicy", "RemoteOK") else "Medium",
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
            "description": desc,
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
        persisted = db.upsert("jobs", record, conflict_cols=["user_id", "external_id"])
        # Persist discovered public LinkedIn job-page recruiter cleanly into referral_contacts
        rec_info = item.get("discovered_recruiter") or {}
        if rec_info.get("name"):
            ck = (company.lower(), rec_info["name"].lower(), (rec_info.get("linkedin_url") or "").lower())
            if ck not in existing_contact_keys:
                existing_contact_keys.add(ck)
                c_saved = db.upsert(
                    "referral_contacts",
                    {
                        "user_id": user_id,
                        "job_id": persisted["id"],
                        "name": rec_info["name"],
                        "designation": rec_info.get("designation") or "Job Poster / Recruiter",
                        "company": company,
                        "department": "Talent Acquisition / Hiring",
                        "linkedin_url": rec_info.get("linkedin_url") or "",
                        "email": "",
                        "email_verification_status": "Unavailable",
                        "relevance_reason": f"Public job poster / recruiter displayed on {src_name} job page. | Confidence: High | Evidence: {app_url}",
                        "source_url": rec_info.get("linkedin_url") or app_url,
                        "approval_status": "pending",
                        "created_at": now_iso,
                    },
                )
                saved_recruiter_ids.append(c_saved["id"])

        persisted["freshness_bucket"] = fresh_bucket
        persisted["posted_age_hours"] = age_hours
        persisted["eligibility"] = elig
        saved_jobs.append(persisted)

    if conversation_id and saved_jobs:
        db.append_conv_state_ids(user_id, conversation_id, "job_ids", [j["id"] for j in saved_jobs])
    if conversation_id and saved_recruiter_ids:
        db.append_conv_state_ids(user_id, conversation_id, "contact_ids", saved_recruiter_ids)

    # Enrich source transparency metrics (discovered vs unique_retained vs last_checked_at)
    for st in source_statuses:
        src_key = st.get("source", "")
        matched_cnt = 0
        for u_src, u_val in unique_by_source.items():
            if u_src.lower() in src_key.lower() or src_key.lower() in u_src.lower():
                matched_cnt += u_val
        st["discovered"] = st.get("count", 0)
        st["unique_retained"] = matched_cnt
        st["checked_at"] = now_iso

    db.upsert(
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
        "exact_matches_count": exact_count,
        "relaxed_matches_count": relaxed_count,
        "expansion_note": expansion_note,
        "duplicates_flagged": skipped_duplicates,
        "excluded_jobs": excluded_jobs[:40],
        "excluded_count": len(excluded_jobs),
        "source_statuses": source_statuses,
    }


async def check_all_job_sources() -> List[Dict[str, Any]]:
    """Checks live availability of all configured job platforms without scraping restricted pages."""
    results = await asyncio.gather(
        _fetch_linkedin_guest("Software Engineer", "Remote", limit=2),
        _fetch_remotive("Software", limit=2),
        _fetch_arbeitnow("Developer", "", limit=2),
        _fetch_jobicy("Developer", "", limit=2),
        _fetch_remoteok("Developer", limit=2),
        _fetch_himalayas("Developer", "", limit=2),
        _fetch_greenhouse_boards("Engineer", "", limit=2),
        _fetch_lever_boards("Engineer", "", limit=2),
        _fetch_themuse("Developer", "", limit=2),
        _fetch_internshala_public("Software", "", limit=2),
        _check_respectful_platform("Indeed", "https://www.indeed.com/jobs?q=software+engineer"),
        _check_respectful_platform("Naukri.com", "https://www.naukri.com/software-developer-jobs"),
        _check_respectful_platform("Wellfound", "https://wellfound.com/jobs"),
        _check_respectful_platform("Foundit", "https://www.foundit.in/srp/results?query=software"),
        _check_respectful_platform("Cutshort", "https://cutshort.io/jobs/python-developer-jobs"),
    )
    statuses: List[Dict[str, Any]] = []
    for item in results:
        if isinstance(item, tuple):
            statuses.append(item[1])
        else:
            statuses.append(item)
    return statuses

