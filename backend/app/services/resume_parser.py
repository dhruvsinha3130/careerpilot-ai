import hashlib
import io
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple
from docx import Document
from pypdf import PdfReader
from pdfminer.high_level import extract_pages
from pdfminer.layout import LTTextContainer, LTChar

from .llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError

PROGRAMMING_LANGUAGES = [
    "Python", "JavaScript", "TypeScript", "Java", "C++", "C#", "C", "Go", "Rust", "SQL", "HTML", "CSS", "PHP", "Ruby", "Kotlin", "Swift",
]
FRAMEWORKS = [
    "React", "Next.js", "Node.js", "FastAPI", "Django", "Flask", "Express", "Spring Boot", "Angular", "Vue",
    "Tailwind CSS", "PyTorch", "TensorFlow", "Scikit-learn", "Keras", "Pandas", "NumPy", "Matplotlib",
    "EfficientNet", "OpenCV", "LangChain", "Hugging Face",
]
TOOLS = [
    "PostgreSQL", "MySQL", "MongoDB", "Redis", "Supabase", "Firebase", "SQLite", "Docker", "Kubernetes",
    "AWS", "GCP", "Azure", "Git", "GitHub", "Linux", "REST API", "GraphQL", "Pytest", "Jest", "Playwright",
    "Postman", "VS Code", "Jupyter Notebook", "Power BI", "Tableau", "Excel", "Groq API", "Gemini API",
]
DOMAIN_KEYWORDS = [
    "Machine Learning", "Deep Learning", "NLP", "LLM", "Generative AI", "Prompt Engineering", "Agentic AI",
    "RAG", "Computer Vision", "Data Structures", "Algorithms", "OOP", "DBMS", "Operating Systems",
    "Computer Networks", "System Design", "CI/CD",
]

COMMON_SKILLS = list(dict.fromkeys([
    *PROGRAMMING_LANGUAGES, *FRAMEWORKS, *TOOLS, *DOMAIN_KEYWORDS,
]))


def categorize_skills(skills: List[str]) -> Dict[str, List[str]]:
    langs_low = {s.lower(): s for s in PROGRAMMING_LANGUAGES}
    fw_low = {s.lower(): s for s in FRAMEWORKS}
    tools_low = {s.lower(): s for s in TOOLS}
    kw_low = {s.lower(): s for s in DOMAIN_KEYWORDS}
    out = {
        "programming_languages": [],
        "frameworks": [],
        "tools": [],
        "keywords": [],
    }
    for s in skills or []:
        sl = s.lower().strip()
        if sl in langs_low and langs_low[sl] not in out["programming_languages"]:
            out["programming_languages"].append(langs_low[sl])
        elif sl in fw_low and fw_low[sl] not in out["frameworks"]:
            out["frameworks"].append(fw_low[sl])
        elif sl in tools_low and tools_low[sl] not in out["tools"]:
            out["tools"].append(tools_low[sl])
        elif sl in kw_low and kw_low[sl] not in out["keywords"]:
            out["keywords"].append(kw_low[sl])
        elif s not in out["keywords"]:
            out["keywords"].append(s)
    return out


def extract_docx_text_and_layout(file_bytes: bytes) -> Tuple[str, Dict[str, Any]]:
    doc = Document(io.BytesIO(file_bytes))
    lines: List[str] = []
    fonts: List[str] = []
    font_sizes: List[float] = []
    headings: List[str] = []

    for para in doc.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        lines.append(txt)
        style_name = (para.style.name if para.style else "") or ""
        if "Heading" in style_name or (txt.isupper() and len(txt) < 45):
            headings.append(txt)
        for run in para.runs:
            if run.font.name:
                fonts.append(run.font.name)
            if run.font.size:
                font_sizes.append(round(run.font.size.pt, 1))

    for table in doc.tables:
        for row in table.rows:
            row_cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if row_cells:
                lines.append(" | ".join(row_cells))

    sec = doc.sections[0] if doc.sections else None
    margins = {}
    if sec:
        margins = {
            "top_in": round(sec.top_margin.inches, 2) if sec.top_margin else 0.75,
            "bottom_in": round(sec.bottom_margin.inches, 2) if sec.bottom_margin else 0.75,
            "left_in": round(sec.left_margin.inches, 2) if sec.left_margin else 0.75,
            "right_in": round(sec.right_margin.inches, 2) if sec.right_margin else 0.75,
        }

    primary_font = max(set(fonts), key=fonts.count) if fonts else "Calibri"
    avg_size = round(sum(font_sizes) / len(font_sizes), 1) if font_sizes else 10.5
    layout_meta = {
        "source_format": "docx",
        "primary_font": primary_font,
        "body_font_size": avg_size,
        "detected_headings": headings[:12],
        "margins": margins,
        "has_tables": len(doc.tables) > 0,
    }
    return "\n".join(lines), layout_meta


def extract_txt_text_and_layout(file_bytes: bytes) -> Tuple[str, Dict[str, Any]]:
    text = ""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text.strip()
    return text, {
        "source_format": "txt",
        "line_count": len([ln for ln in text.splitlines() if ln.strip()]),
        "char_count": len(text),
    }


def compute_resume_content_hash(file_bytes: bytes) -> str:
    return hashlib.sha256(file_bytes).hexdigest()


def infer_roles_from_resume(structured: Dict[str, Any]) -> List[str]:
    """Derives target job roles directly from actual resume skills, projects, and experience."""
    skills_low = {str(s).lower().strip() for s in (structured.get("skills") or [])}
    proj_tech_low = {str(s).lower().strip() for s in (structured.get("project_technologies") or [])}
    headline_low = str(structured.get("headline") or "").lower()
    all_terms = skills_low | proj_tech_low
    combo = " ".join(all_terms) + " " + headline_low

    roles: List[str] = []

    def _add(r: str) -> None:
        if r not in roles:
            roles.append(r)

    if any(k in combo for k in ("agentic ai", "ai agent", "langchain", "rag")):
        _add("AI Agent Developer")
    if any(k in combo for k in ("generative ai", "llm", "gemini api", "groq api", "prompt engineering", "hugging face")):
        _add("Generative AI Engineer")
    if any(k in combo for k in ("machine learning", "deep learning", "pytorch", "tensorflow", "scikit-learn", "keras", "nlp", "computer vision", "efficientnet", "opencv")):
        _add("AI/ML Engineer")
        _add("AI Engineer")
    if "python" in all_terms:
        _add("Python Developer")
    if any(k in all_terms for k in ("fastapi", "django", "flask", "spring boot", "express", "node.js", "go", "rest api", "graphql")):
        _add("Backend Developer")
    if any(k in all_terms for k in ("react", "next.js", "node.js", "mongodb")) and any(k in all_terms for k in ("express", "node.js", "python", "fastapi", "django", "postgresql", "mongodb")):
        _add("Full Stack Developer")
    elif any(k in all_terms for k in ("react", "next.js", "angular", "vue", "tailwind css")):
        _add("Frontend Developer")
    if any(k in all_terms for k in ("power bi", "tableau", "excel")) or ("sql" in all_terms and "pandas" in all_terms):
        _add("Data Analyst")
    if "java" in all_terms:
        _add("Java Developer")
    if not roles and all_terms:
        _add("Software Engineer")
    return roles[:6]


def compute_extraction_metadata(text: str, structured: Dict[str, Any], error: str = "") -> Dict[str, Any]:
    """Produces honest extraction status and missing-section diagnostics."""
    now_iso = datetime.now(timezone.utc).isoformat()
    if error:
        return {
            "extraction_status": "failed",
            "extracted_at": now_iso,
            "extraction_error": error,
            "missing_sections": ["skills", "education", "experience", "projects"],
        }
    if not (text or "").strip():
        return {
            "extraction_status": "failed",
            "extracted_at": now_iso,
            "extraction_error": "No readable text found. If this is a scanned image PDF, upload a text-based PDF, DOCX, or TXT file.",
            "missing_sections": ["skills", "education", "experience", "projects"],
        }
    missing: List[str] = []
    if not structured.get("skills"):
        missing.append("skills")
    if not structured.get("education"):
        missing.append("education")
    if not (structured.get("experience") or structured.get("internship_experience")):
        missing.append("experience")
    if not structured.get("projects"):
        missing.append("projects")
    if not structured.get("certifications"):
        missing.append("certifications")

    core_found = sum(1 for k in ("skills", "education", "projects") if k not in missing) + (
        1 if (structured.get("experience") or structured.get("internship_experience")) else 0
    )
    if core_found >= 3 and len(structured.get("skills") or []) >= 2:
        status = "succeeded"
    elif core_found >= 1 or len(text.strip()) >= 80:
        status = "partial"
    else:
        status = "failed"
    return {
        "extraction_status": status,
        "extracted_at": now_iso,
        "extraction_error": "" if status != "failed" else "Insufficient structured content extracted from resume.",
        "missing_sections": missing,
    }


def extract_pdf_text_and_layout(file_bytes: bytes) -> Tuple[str, Dict[str, Any]]:
    reader = PdfReader(io.BytesIO(file_bytes))
    pages_text = []
    for p in reader.pages:
        pages_text.append(p.extract_text() or "")
    text = "\n".join(pages_text).strip()

    fonts: List[str] = []
    sizes: List[float] = []
    try:
        for page_layout in extract_pages(io.BytesIO(file_bytes)):
            for element in page_layout:
                if isinstance(element, LTTextContainer):
                    for text_line in element:
                        for char in text_line:
                            if isinstance(char, LTChar):
                                if char.fontname:
                                    fonts.append(char.fontname.split("+")[-1])
                                sizes.append(round(char.size, 1))
                                break
    except Exception:
        pass

    primary_font = max(set(fonts), key=fonts.count) if fonts else "Helvetica"
    body_size = max(set(sizes), key=sizes.count) if sizes else 10.0
    heading_size = max(sizes) if sizes else 14.0
    layout_meta = {
        "source_format": "pdf",
        "page_count": len(reader.pages),
        "primary_font": primary_font,
        "body_font_size": body_size,
        "heading_font_size": heading_size,
    }
    return text, layout_meta


_NON_PROJECT_SIDEBAR_LABELS = {
    "github", "linkedin", "portfolio", "email", "phone", "english", "hindi",
    "languages", "certifications", "certificates", "technical skills", "skills", "education",
}
_CERT_BLEED_MARKERS = (
    "certification", "certificate", "prompt engineering", "agentic ai",
    "generative ai &", "machine learning &", "udemy", "coursera", "nptel", "forage",
)


def _clean_projects_and_artifacts(raw_projects: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Filters out bare certification/sidebar labels accidentally grouped into two-column PDF projects."""
    cleaned: List[Dict[str, Any]] = []
    inferred_certs: List[str] = []
    has_rich_project = any(
        isinstance(p, dict)
        and (
            bool(p.get("bullets"))
            or (len((p.get("description") or "").strip()) > len((p.get("name") or "").strip()) + 12)
        )
        for p in raw_projects
    )
    for p in raw_projects:
        if not isinstance(p, dict):
            continue
        name = (p.get("name") or "").strip()
        desc = (p.get("description") or "").strip()
        bullets = [b for b in (p.get("bullets") or []) if str(b).strip()]
        url = (p.get("url") or "").strip()
        low = name.lower()
        if not name or low in _NON_PROJECT_SIDEBAR_LABELS:
            continue
        bare_single_line = (not bullets) and (not url) and (not desc or desc.lower() == low)
        if bare_single_line and (
            has_rich_project
            or any(m in low for m in _CERT_BLEED_MARKERS)
        ):
            if len(name.split()) >= 2 and name not in inferred_certs:
                inferred_certs.append(name)
            continue
        cleaned.append(p)
    return cleaned, inferred_certs


def _parse_project_blocks_and_certs(
    proj_lines: List[str], skills_pool: List[str]
) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Splits multi-project blocks and extracts any two-column certification bleed separately."""
    if not proj_lines:
        return [], []
    blocks: List[List[str]] = []
    cur: List[str] = []
    for ln in proj_lines:
        is_bullet = ln.startswith(("•", "-", "*", "●", "◦"))
        looks_like_title = (
            not is_bullet
            and len(ln) <= 95
            and ("|" in ln or "—" in ln or " - " in ln or "http" in ln.lower() or (len(ln.split()) <= 8 and not ln.endswith(".")))
        )
        if looks_like_title and cur and (any(len(x) > 15 for x in cur) or len(cur) == 1):
            blocks.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        blocks.append(cur)

    projects: List[Dict[str, Any]] = []
    for blk in blocks[:12]:
        title = blk[0].lstrip("•-*●◦ ").strip()[:100]
        body = " ".join(blk[1:]) if len(blk) > 1 else blk[0]
        tech_stack = [
            s for s in skills_pool
            if re.search(r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9])", " ".join(blk).lower())
        ][:10]
        u_m = re.search(r"https?://[^\s)]+", " ".join(blk))
        projects.append({
            "name": title,
            "description": re.sub(r"\s+", " ", body).strip()[:400],
            "tech_stack": tech_stack,
            "url": u_m.group(0) if u_m else "",
            "bullets": [l.lstrip("•-*●◦ ").strip() for l in blk[1:6] if l.strip()],
        })
    clean_projects, inferred_certs = _clean_projects_and_artifacts(projects)
    return clean_projects[:8], inferred_certs


def _split_project_blocks(proj_lines: List[str], skills_pool: List[str]) -> List[Dict[str, Any]]:
    """Splits multi-project sections accurately rather than collapsing everything into 1 project."""
    clean_projects, _ = _parse_project_blocks_and_certs(proj_lines, skills_pool)
    return clean_projects


def _split_experience_blocks(exp_lines: List[str]) -> List[Dict[str, Any]]:
    if not exp_lines:
        return []
    blocks: List[List[str]] = []
    cur: List[str] = []
    for ln in exp_lines:
        is_bullet = ln.startswith(("•", "-", "*", "●", "◦"))
        looks_like_role = not is_bullet and len(ln) <= 95 and (
            any(k in ln.lower() for k in ("intern", "developer", "engineer", "analyst", "trainee", "associate", "freelance", "|", "202"))
        )
        if looks_like_role and cur:
            blocks.append(cur)
            cur = [ln]
        else:
            cur.append(ln)
    if cur:
        blocks.append(cur)
    out: List[Dict[str, Any]] = []
    for blk in blocks[:6]:
        parts = [p.strip() for p in re.split(r"\s*[|\-–]\s*", blk[0]) if p.strip()]
        out.append({
            "title": (parts[0] if parts else blk[0])[:80],
            "company": (parts[1] if len(parts) > 1 else (blk[1] if len(blk) > 1 and not blk[1].startswith(("•", "-")) else ""))[:60],
            "location": "",
            "start_date": "",
            "end_date": "",
            "bullets": [l.lstrip("•-*●◦ ").strip() for l in blk[1:6] if l.strip()],
        })
    return out


def _extract_education_entries(edu_lines: List[str], full_text: str) -> List[Dict[str, Any]]:
    deg_pat = re.compile(r"(Master of Computer Applications|MCA|Bachelor of Technology|B\.?\s*Tech|Bachelor of Engineering|B\.?\s*E\.?|BCA|B\.?\s*Sc|M\.?\s*Tech|M\.?\s*Sc|MBA|Diploma)", re.I)
    entries: List[Dict[str, Any]] = []
    if edu_lines:
        cur_deg = ""
        cur_inst = ""
        for ln in edu_lines:
            if deg_pat.search(ln):
                if cur_deg:
                    entries.append({"degree": cur_deg[:100], "institution": cur_inst[:100], "start_date": "", "end_date": "", "gpa": ""})
                cur_deg = ln
                cur_inst = ""
            elif not cur_deg:
                cur_deg = ln
            elif not cur_inst:
                cur_inst = ln
        if cur_deg:
            entries.append({"degree": cur_deg[:100], "institution": cur_inst[:100], "start_date": "", "end_date": "", "gpa": ""})
    elif deg_pat.search(full_text):
        m = deg_pat.search(full_text)
        if m:
            entries.append({"degree": m.group(0), "institution": "", "start_date": "", "end_date": "", "gpa": ""})
    return entries[:4]


def heuristic_parse_resume(text: str) -> Dict[str, Any]:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    phone_m = re.search(r"(\+?\d[\d\s\-()]{8,16}\d)", text)
    linkedin_m = re.search(r"(https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?)", text, re.I)
    github_m = re.search(r"(https?://(?:www\.)?github\.com/[A-Za-z0-9\-_]+/?)", text, re.I)

    found_skills = []
    lower_text = text.lower()
    for s in COMMON_SKILLS:
        if s == "C":
            if re.search(r"(?<![a-z0-9+#])c(?:\s*,|\s*\||\s+language|\s*/\s*c\+\+)(?![a-z0-9+#])", lower_text):
                found_skills.append("C")
            continue
        pattern = r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9])"
        if re.search(pattern, lower_text):
            found_skills.append(s)

    # Recognize comprehensive resume section headings so languages/achievements never leak into certifications
    section_aliases = {
        "summary": "summary", "objective": "summary", "profile": "summary", "career objective": "summary", "about me": "summary",
        "skills": "skills", "technical skills": "skills", "core competencies": "skills", "technologies": "skills", "tech stack": "skills",
        "experience": "experience", "work experience": "experience", "professional experience": "experience",
        "internships": "internships", "internship": "internships", "internship experience": "internships",
        "projects": "projects", "personal projects": "projects", "academic projects": "projects", "key projects": "projects",
        "education": "education", "academic background": "education", "qualifications": "education",
        "certifications": "certifications", "certificates": "certifications", "licenses & certifications": "certifications",
        "achievements": "other", "awards": "other", "languages": "languages", "interests": "other", "hobbies": "other",
        "coursework": "coursework", "relevant coursework": "coursework", "extracurricular": "other", "declaration": "other",
    }
    sections: Dict[str, List[str]] = {"header": []}
    current = "header"
    for line in lines:
        clean = re.sub(r"[:\-_|•]+$", "", line).strip().lower()
        mapped = section_aliases.get(clean)
        if not mapped and len(clean) < 34:
            for k, v in section_aliases.items():
                if clean == k or clean.startswith(k + ":") or clean.startswith(k + " "):
                    mapped = v
                    break
        if mapped:
            current = mapped
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)

    full_name = lines[0] if lines and "@" not in lines[0] and len(lines[0].split()) <= 5 else ""
    summary_lines = sections.get("summary") or []
    summary = " ".join(summary_lines[:5])

    experience = _split_experience_blocks(sections.get("experience") or [])
    internships = _split_experience_blocks(sections.get("internships") or [])
    for exp_item in experience:
        if "intern" in (exp_item.get("title") or "").lower() and exp_item not in internships:
            internships.append(exp_item)

    projects, extra_certs = _parse_project_blocks_and_certs(sections.get("projects") or [], found_skills)
    project_technologies = list(dict.fromkeys([t for p in projects for t in (p.get("tech_stack") or [])]))
    education = _extract_education_entries(sections.get("education") or [], text)

    raw_certs = [c.lstrip("•-*●◦ ").strip() for c in (sections.get("certifications") or [])]
    merged_certs = raw_certs + [c for c in extra_certs if c not in raw_certs]
    certifications = [c for c in merged_certs if c and not any(bad in c.lower() for bad in ("english", "hindi", "languages"))][:10]

    categorized = categorize_skills(found_skills)
    loc_m = re.search(r"\b(India|Bangalore|Bengaluru|Hyderabad|Pune|Mumbai|Delhi|Noida|Gurugram|Gurgaon|Chennai|Kolkata|Jaipur)\b", text, re.I)

    return {
        "full_name": full_name,
        "email": email_m.group(0) if email_m else "",
        "phone": phone_m.group(0).strip() if phone_m else "",
        "location": loc_m.group(0) if loc_m else "",
        "linkedin_url": linkedin_m.group(0) if linkedin_m else "",
        "github_url": github_m.group(0) if github_m else "",
        "portfolio_url": "",
        "headline": "",
        "summary": summary,
        "skills": found_skills,
        "programming_languages": categorized["programming_languages"],
        "frameworks": categorized["frameworks"],
        "tools": categorized["tools"],
        "keywords": categorized["keywords"],
        "project_technologies": project_technologies,
        "experience": experience,
        "internship_experience": internships,
        "education": education,
        "projects": projects,
        "certifications": certifications,
        "parse_quality": "good" if (len(text.strip()) >= 100 and (found_skills or projects or education or experience)) else "incomplete",
    }


async def parse_resume_with_ai(user_id: str, text: str) -> Dict[str, Any]:
    fallback = heuristic_parse_resume(text)
    prompt = f"""Extract the candidate's ACTUAL resume information into strict JSON.
NEVER invent or guess details not present in the resume text. Return empty strings or empty arrays for missing items.

Required JSON schema:
{{
  "full_name": "",
  "email": "",
  "phone": "",
  "location": "",
  "linkedin_url": "",
  "github_url": "",
  "portfolio_url": "",
  "headline": "",
  "summary": "",
  "skills": ["skill1", "skill2"],
  "programming_languages": ["lang1"],
  "frameworks": ["fw1"],
  "tools": ["tool1"],
  "experience": [
    {{
      "title": "",
      "company": "",
      "location": "",
      "start_date": "",
      "end_date": "",
      "bullets": ["bullet1"]
    }}
  ],
  "internship_experience": [
    {{
      "title": "",
      "company": "",
      "location": "",
      "start_date": "",
      "end_date": "",
      "bullets": ["bullet1"]
    }}
  ],
  "education": [
    {{
      "degree": "",
      "institution": "",
      "start_date": "",
      "end_date": "",
      "gpa": ""
    }}
  ],
  "projects": [
    {{
      "name": "",
      "description": "",
      "tech_stack": ["tech1"],
      "url": "",
      "bullets": ["bullet1"]
    }}
  ],
  "certifications": ["cert1"]
}}

RESUME TEXT:
{text[:15000]}
"""
    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You are an accurate ATS resume parser. Extract only factual data present in the text.",
            temperature=0.1,
        )
        data = res["data"]
        if isinstance(data, dict):
            for k, v in fallback.items():
                if not data.get(k) and v:
                    data[k] = v
            existing_skills = list(data.get("skills") or [])
            seen_sk = {str(s).lower() for s in existing_skills}
            for sk in fallback.get("skills") or []:
                if sk.lower() not in seen_sk:
                    existing_skills.append(sk)
                    seen_sk.add(sk.lower())
            data["skills"] = existing_skills
            clean_p, ai_extra_certs = _clean_projects_and_artifacts(data.get("projects") or [])
            data["projects"] = clean_p[:8]
            existing_certs = [c for c in (data.get("certifications") or []) if c and not any(b in str(c).lower() for b in ("english", "hindi", "languages"))]
            for c in ai_extra_certs + (fallback.get("certifications") or []):
                if c not in existing_certs:
                    existing_certs.append(c)
            data["certifications"] = existing_certs[:10]
            cat = categorize_skills(data.get("skills") or [])
            data["programming_languages"] = cat["programming_languages"]
            data["frameworks"] = cat["frameworks"]
            data["tools"] = cat["tools"]
            data["keywords"] = cat["keywords"]
            data["project_technologies"] = list(dict.fromkeys([t for p in (data.get("projects") or []) if isinstance(p, dict) for t in (p.get("tech_stack") or [])]))
            data["parse_quality"] = "good" if (data.get("skills") or data.get("projects") or data.get("education")) else fallback["parse_quality"]
            data["_parsed_by"] = f"{res['provider']}:{res['model']}"
            return data
    except (LLMNotConfiguredError, LLMQuotaError, Exception) as exc:
        fallback["_parse_note"] = f"Parsed locally ({type(exc).__name__}). Add Gemini API key in Settings for AI deep parsing."
    return fallback

