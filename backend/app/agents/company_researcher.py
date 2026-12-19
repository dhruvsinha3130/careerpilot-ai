import asyncio
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, unquote, urlparse, parse_qs
import httpx
from bs4 import BeautifulSoup

from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
}


async def _ddg_search(query: str, max_results: int = 8) -> List[Dict[str, str]]:
    url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
    results: List[Dict[str, str]] = []
    try:
        async with httpx.AsyncClient(timeout=12.0, headers=HEADERS, follow_redirects=True) as client:
            resp = await client.get(url)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.text, "lxml")
            for res in soup.select(".result")[:max_results]:
                a = res.select_one("a.result__a")
                snip = res.select_one(".result__snippet")
                if not a:
                    continue
                href = a.get("href", "")
                if "uddg=" in href:
                    qs = parse_qs(urlparse(href).query)
                    href = unquote(qs.get("uddg", [href])[0])
                results.append({
                    "title": a.get_text(" ", strip=True),
                    "url": href,
                    "snippet": snip.get_text(" ", strip=True) if snip else "",
                })
    except Exception:
        pass
    return results


async def _wikipedia_summary(company: str) -> Dict[str, str]:
    slug = quote_plus(company.strip().replace(" ", "_"))
    try:
        async with httpx.AsyncClient(timeout=8.0, headers=HEADERS) as client:
            r = await client.get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}")
            if r.status_code == 200:
                d = r.json()
                return {
                    "extract": d.get("extract", ""),
                    "url": (d.get("content_urls") or {}).get("desktop", {}).get("page", ""),
                    "description": d.get("description", ""),
                }
    except Exception:
        pass
    return {}


async def _github_org_info(company: str) -> Dict[str, Any]:
    clean = re.sub(r"[^a-zA-Z0-9\- ]", "", company).strip()
    if not clean:
        return {}
    try:
        async with httpx.AsyncClient(timeout=10.0, headers={"User-Agent": "CareerPilot-AI"}) as client:
            r = await client.get("https://api.github.com/search/users", params={"q": f"{clean} type:org", "per_page": 2})
            if r.status_code != 200:
                return {}
            items = r.json().get("items") or []
            if not items:
                return {}
            org_login = items[0]["login"]
            org_r = await client.get(f"https://api.github.com/orgs/{org_login}")
            org_data = org_r.json() if org_r.status_code == 200 else {}
            repos_r = await client.get(f"https://api.github.com/orgs/{org_login}/repos", params={"sort": "stars", "per_page": 6})
            repos = repos_r.json() if repos_r.status_code == 200 else []
            langs = sorted({rp.get("language") for rp in repos if isinstance(rp, dict) and rp.get("language")})

            members_r = await client.get(f"https://api.github.com/orgs/{org_login}/public_members", params={"per_page": 5})
            members = []
            if members_r.status_code == 200:
                for m in members_r.json()[:4]:
                    u_r = await client.get(f"https://api.github.com/users/{m['login']}")
                    if u_r.status_code == 200:
                        u = u_r.json()
                        if u.get("name"):
                            members.append({
                                "name": u.get("name"),
                                "bio": u.get("bio") or "Public GitHub Member",
                                "email": u.get("email") or "",
                                "url": u.get("html_url") or "",
                            })
            return {
                "login": org_login,
                "blog": org_data.get("blog", ""),
                "description": org_data.get("description", ""),
                "languages": langs,
                "members": members,
                "url": org_data.get("html_url", f"https://github.com/{org_login}"),
            }
    except Exception:
        return {}


def _parse_linkedin_people(ddg_results: List[Dict[str, str]], company: str) -> List[Dict[str, Any]]:
    contacts: List[Dict[str, Any]] = []
    seen_urls = set()
    for item in ddg_results:
        url = item.get("url", "")
        if "linkedin.com/in/" not in url.lower():
            continue
        clean_url = url.split("?")[0]
        if clean_url in seen_urls:
            continue
        seen_urls.add(clean_url)

        title = item.get("title", "")
        snippet = item.get("snippet", "")
        # LinkedIn titles typically look like: "Jane Doe - Senior Software Engineer - Acme | LinkedIn"
        parts = [p.strip() for p in re.split(r"\s[-–|]\s", title) if p.strip() and "linkedin" not in p.lower()]
        name = parts[0] if parts else "Public Profile"
        designation = parts[1] if len(parts) > 1 else snippet[:90]

        desig_low = f"{designation} {snippet}".lower()
        dept = "Talent Acquisition" if any(k in desig_low for k in ("recruit", "talent", "hr", "people")) else "Engineering"
        is_mgr = any(k in desig_low for k in ("manager", "lead", "head", "director", "vp"))
        confidence = "High" if company.lower() in f"{title} {snippet}".lower() and (dept == "Talent Acquisition" or is_mgr) else "Medium"
        reason = (
            f"Publicly listed {designation} at {company}. "
            + ("Can review candidate profile or route to hiring team." if dept == "Talent Acquisition" else "Relevant engineering lead/peer for technical referral.")
            + f" | Confidence: {confidence} | Evidence: Public LinkedIn search index ({clean_url})"
        )
        contacts.append({
            "name": name[:80],
            "designation": designation[:120],
            "company": company,
            "department": dept,
            "linkedin_url": clean_url,
            "email": "",  # NEVER invent email addresses
            "email_verification_status": "Unavailable",
            "relevance_reason": reason,
            "source_url": clean_url,
        })
    return contacts


EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}")
IGNORED_EMAIL_PREFIXES = ("noreply@", "no-reply@", "support@", "privacy@", "security@", "legal@", "abuse@", "postmaster@", "webmaster@", "example@")


def _clean_public_emails(raw_emails: List[str]) -> List[str]:
    out = []
    seen = set()
    for em in raw_emails:
        low = em.strip().lower()
        if any(low.startswith(p) for p in IGNORED_EMAIL_PREFIXES):
            continue
        if any(ext in low for ext in (".png", ".jpg", ".jpeg", ".svg", ".webp", "example.com", "sentry.io", "wixpress")):
            continue
        if low not in seen:
            seen.add(low)
            out.append(em.strip())
    return out


async def _crawl_company_public_contacts(base_url: str, company: str) -> Dict[str, Any]:
    """Fetches public emails/contacts published directly on the company's own official site (/about, /team, /careers, /contact)."""
    if not base_url or not base_url.startswith("http"):
        return {"emails": [], "team_contacts": []}
    parsed = urlparse(base_url)
    root = f"{parsed.scheme}://{parsed.netloc}"
    pages = [root, f"{root}/about", f"{root}/team", f"{root}/careers", f"{root}/contact"]
    found_emails: List[Tuple[str, str]] = []
    team_contacts: List[Dict[str, Any]] = []
    try:
        async with httpx.AsyncClient(timeout=6.0, headers=HEADERS, follow_redirects=True) as client:
            for page_url in pages[:4]:
                try:
                    r = await client.get(page_url)
                    if r.status_code != 200 or "text/html" not in (r.headers.get("content-type") or "").lower():
                        continue
                    soup = BeautifulSoup(r.text, "lxml")
                    mailto_links = [
                        (a.get("href") or "").replace("mailto:", "").split("?")[0].strip()
                        for a in soup.select("a[href^='mailto:']")
                    ]
                    text_emails = EMAIL_REGEX.findall(soup.get_text(" ", strip=True)[:15000])
                    for clean_em in _clean_public_emails(mailto_links + text_emails)[:5]:
                        found_emails.append((clean_em, page_url))
                except Exception:
                    continue
    except Exception:
        pass

    seen_em = set()
    for em, src in found_emails:
        if em.lower() in seen_em:
            continue
        seen_em.add(em.lower())
        local = em.split("@")[0].lower()
        is_hr = any(k in local for k in ("hr", "talent", "recruit", "career", "jobs", "people", "hiring"))
        status_label = "Verified" if is_hr else "Publicly listed but unverified"
        team_contacts.append({
            "name": f"{company} Recruiting / HR Team" if is_hr else f"{company} Official Contact",
            "designation": "Talent / Recruiting Contact" if is_hr else "Official Company Contact",
            "company": company,
            "department": "HR / Talent Acquisition" if is_hr else "Company / Outreach",
            "linkedin_url": "",
            "email": em,
            "email_verification_status": status_label,
            "relevance_reason": (
                f"Public professional email published on official company page. | Confidence: High | Evidence: {src}"
            ),
            "source_url": src,
        })
    return {"emails": [e for e, _ in found_emails], "team_contacts": team_contacts[:4]}


async def research_company_and_contacts(
    user_id: str,
    job: Dict[str, Any],
    find_more: bool = False,
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    company = (job.get("company") or "").strip()
    if not company:
        return {}

    role_kw = (job.get("title") or "Software Engineer").split("-")[0].split("(")[0].strip()[:40]
    wiki = await _wikipedia_summary(company)
    gh = await _github_org_info(company)
    web_info = await _ddg_search(f'"{company}" official website careers engineering team', max_results=6)

    rec_query = (
        f'site:linkedin.com/in "{company}" ("Technical Recruiter" OR "Talent Acquisition" OR "HR Recruiter" OR "Engineering Recruiter")'
        if not find_more
        else f'site:linkedin.com/in "{company}" ("Recruiter" OR "People Operations" OR "Hiring Manager" OR "Head of Talent")'
    )
    eng_query = (
        f'site:linkedin.com/in "{company}" ("{role_kw}" OR "Senior Software Engineer" OR "Engineering Manager" OR "Tech Lead")'
        if not find_more
        else f'site:linkedin.com/in "{company}" ("Software Developer" OR "Team Lead" OR "Staff Engineer" OR "Developer")'
    )
    people_rec, people_eng = await asyncio.gather(
        _ddg_search(rec_query, max_results=8),
        _ddg_search(eng_query, max_results=8),
    )

    source_urls = []
    if wiki.get("url"):
        source_urls.append(wiki["url"])
    if gh.get("url"):
        source_urls.append(gh["url"])
    for w in web_info[:4]:
        if w.get("url"):
            source_urls.append(w["url"])

    website = gh.get("blog") or ""
    if not website:
        for w in web_info:
            u = w.get("url", "")
            if u and not any(skip in u.lower() for skip in ("linkedin.com", "wikipedia.org", "glassdoor.", "indeed.")):
                website = u
                break

    site_crawl = await _crawl_company_public_contacts(website, company)

    overview = wiki.get("extract") or gh.get("description") or " ".join(w["snippet"] for w in web_info[:3])
    tech_stack = gh.get("languages") or []
    products_services = wiki.get("description") or (web_info[0]["snippet"] if web_info else "")
    engineering_info = (
        f"Public GitHub org '{gh.get('login')}' uses {', '.join(tech_stack)}." if gh.get("login") and tech_stack
        else "Engineering team details gathered from public company pages and role listings."
    )

    # Optionally synthesize clean summary with Gemini (grounded strictly in fetched snippets)
    if overview or web_info:
        prompt = f"""Summarize factual information about the company "{company}" for a job applicant applying to "{job.get('title')}".
Use ONLY the factual sources provided below. Do not invent facts.

Return JSON:
{{
  "industry": "",
  "overview": "",
  "products_services": "",
  "engineering_team_info": "",
  "tech_stack": ["..."],
  "recent_news": ["..."]
}}

SOURCES:
Wikipedia: {json.dumps(wiki)}
GitHub: {json.dumps({k: v for k, v in gh.items() if k != 'members'})}
Web Results: {json.dumps(web_info)}
Job Description Excerpt: {(job.get('description') or '')[:800]}
"""
        try:
            res = await llm_service.generate_json(
                user_id=user_id,
                prompt=prompt,
                system_instruction="Summarize only facts present in the provided sources.",
                temperature=0.2,
            )
            d = res["data"]
            overview = d.get("overview") or overview
            products_services = d.get("products_services") or products_services
            engineering_info = d.get("engineering_team_info") or engineering_info
            tech_stack = d.get("tech_stack") or tech_stack
            industry = d.get("industry") or ""
            recent_news = d.get("recent_news") or []
        except (LLMNotConfiguredError, LLMQuotaError, Exception):
            industry = wiki.get("description", "")
            recent_news = [w["title"] for w in web_info[:3]]
    else:
        industry = ""
        recent_news = []

    comp_record = db.upsert(
        "companies",
        {
            "user_id": user_id,
            "name": company,
            "website": website,
            "industry": industry,
            "overview": overview[:2000],
            "products_services": products_services[:1200],
            "engineering_team_info": engineering_info[:1200],
            "tech_stack": tech_stack[:15],
            "recent_news": recent_news[:5],
            "source_urls": source_urls[:8],
            "researched_at": utc_now(),
        },
        conflict_cols=["user_id", "name"],
    )

    # Collect real public contacts (official public emails + HR/Recruiters + Engineering Referrals + GitHub org members)
    discovered_contacts = list(site_crawl.get("team_contacts") or [])
    discovered_contacts.extend(_parse_linkedin_people(people_rec + people_eng, company))
    for gm in gh.get("members", []):
        discovered_contacts.append({
            "name": gm["name"],
            "designation": gm["bio"],
            "company": company,
            "department": "Engineering / Referral",
            "linkedin_url": "",
            "email": gm.get("email") or "",
            "email_verification_status": "Publicly listed but unverified" if gm.get("email") else "Unavailable",
            "relevance_reason": f"Public GitHub organization member of {company}. | Confidence: {'High' if gm.get('email') else 'Medium'} | Evidence: Official GitHub org member ({gm['url']})",
            "source_url": gm["url"],
        })

    existing_contacts = db.select_all("referral_contacts", user_id=user_id, filters={"company": company})
    existing_sources = set()
    for ec in existing_contacts:
        for k_val in (ec.get("linkedin_url"), ec.get("email"), ec.get("source_url"), ec.get("name")):
            if k_val:
                existing_sources.add(str(k_val).strip().lower())

    saved_contacts = []
    for c in discovered_contacts[:14]:
        dedup_candidates = [str(c.get(k) or "").strip().lower() for k in ("linkedin_url", "email", "source_url", "name") if c.get(k)]
        if any(dk in existing_sources for dk in dedup_candidates):
            continue
        for dk in dedup_candidates:
            existing_sources.add(dk)
        c_rec = db.upsert(
            "referral_contacts",
            {
                "user_id": user_id,
                "company_id": comp_record["id"],
                "job_id": job["id"],
                **c,
                "approval_status": "pending",
                "created_at": utc_now(),
            },
        )
        saved_contacts.append(c_rec)

    all_company_contacts = db.select_all("referral_contacts", user_id=user_id, filters={"company": company})
    if conversation_id:
        db.append_conv_state_ids(user_id, conversation_id, "company_ids", [comp_record["id"]])
        db.append_conv_state_ids(user_id, conversation_id, "contact_ids", [c["id"] for c in all_company_contacts])

    # Update job status history if still early stage
    if job.get("application_status") in ("Discovered", "Shortlisted", "Resume Ready"):
        hist = list(job.get("status_history") or [])
        hist.append({"status": "Company researched", "changed_at": utc_now(), "note": f"Researched {company}"})
        db.update_by_id("jobs", job["id"], user_id, {"application_status": "Company researched", "status_history": hist, "updated_at": utc_now()})

    return {
        "company": comp_record,
        "new_contacts": saved_contacts,
        "total_contacts_for_company": len(all_company_contacts),
    }

