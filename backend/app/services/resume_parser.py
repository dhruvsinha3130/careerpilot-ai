import io
import re
from typing import Any, Dict, List, Tuple
from docx import Document
from pypdf import PdfReader
from pdfminer.high_level import extract_pages
from pdfminer.layout import LTTextContainer, LTChar

from .llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError

COMMON_SKILLS = [
    "Python", "JavaScript", "TypeScript", "Java", "C++", "C#", "Go", "Rust", "SQL",
    "React", "Next.js", "Node.js", "FastAPI", "Django", "Flask", "Express", "Spring Boot",
    "PostgreSQL", "MySQL", "MongoDB", "Redis", "Supabase", "Firebase",
    "Docker", "Kubernetes", "AWS", "GCP", "Azure", "Git", "GitHub", "Linux",
    "Tailwind CSS", "HTML", "CSS", "REST API", "GraphQL",
    "PyTorch", "TensorFlow", "Scikit-learn", "Pandas", "NumPy", "LangChain", "Machine Learning",
    "Deep Learning", "NLP", "LLM", "Generative AI", "RAG", "Data Structures", "Algorithms",
    "OOP", "DBMS", "System Design", "CI/CD", "Terraform", "Playwright", "Jest", "Pytest",
]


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


def heuristic_parse_resume(text: str) -> Dict[str, Any]:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    email_m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text)
    phone_m = re.search(r"(\+?\d[\d\s\-()]{8,16}\d)", text)
    linkedin_m = re.search(r"(https?://(?:www\.)?linkedin\.com/in/[A-Za-z0-9\-_%]+/?)", text, re.I)
    github_m = re.search(r"(https?://(?:www\.)?github\.com/[A-Za-z0-9\-_]+/?)", text, re.I)

    found_skills = []
    lower_text = text.lower()
    for s in COMMON_SKILLS:
        pattern = r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9])"
        if re.search(pattern, lower_text):
            found_skills.append(s)

    # Extract section chunks heuristically
    section_names = ["summary", "objective", "profile", "skills", "experience", "work experience", "projects", "education", "certifications"]
    sections: Dict[str, List[str]] = {"header": []}
    current = "header"
    for line in lines:
        clean = re.sub(r"[:\-_|]+$", "", line).strip().lower()
        if clean in section_names or (len(clean) < 28 and any(clean == sn or clean.startswith(sn + " ") for sn in section_names)):
            current = clean
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)

    full_name = lines[0] if lines and "@" not in lines[0] and len(lines[0].split()) <= 5 else ""
    summary_lines = sections.get("summary") or sections.get("objective") or sections.get("profile") or []
    summary = " ".join(summary_lines[:4])

    exp_lines = sections.get("experience") or sections.get("work experience") or []
    experience = []
    if exp_lines:
        experience.append({
            "title": exp_lines[0][:80],
            "company": exp_lines[1][:60] if len(exp_lines) > 1 else "",
            "location": "",
            "start_date": "",
            "end_date": "",
            "bullets": [l.lstrip("•-* ").strip() for l in exp_lines[1:6] if l.strip()],
        })

    proj_lines = sections.get("projects") or []
    projects = []
    if proj_lines:
        projects.append({
            "name": proj_lines[0][:80],
            "description": " ".join(proj_lines[1:3])[:260],
            "tech_stack": [s for s in found_skills if s.lower() in " ".join(proj_lines).lower()][:6],
            "url": "",
            "bullets": [l.lstrip("•-* ").strip() for l in proj_lines[1:5] if l.strip()],
        })

    edu_lines = sections.get("education") or []
    education = []
    if edu_lines:
        education.append({
            "degree": edu_lines[0][:90],
            "institution": edu_lines[1][:90] if len(edu_lines) > 1 else "",
            "start_date": "",
            "end_date": "",
            "gpa": "",
        })

    cert_lines = sections.get("certifications") or []

    return {
        "full_name": full_name,
        "email": email_m.group(0) if email_m else "",
        "phone": phone_m.group(0).strip() if phone_m else "",
        "location": "",
        "linkedin_url": linkedin_m.group(0) if linkedin_m else "",
        "github_url": github_m.group(0) if github_m else "",
        "portfolio_url": "",
        "headline": "",
        "summary": summary,
        "skills": found_skills,
        "experience": experience,
        "education": education,
        "projects": projects,
        "certifications": cert_lines[:6],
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
            # Merge missing keys safely
            for k, v in fallback.items():
                if not data.get(k) and v:
                    data[k] = v
            data["_parsed_by"] = f"{res['provider']}:{res['model']}"
            return data
    except (LLMNotConfiguredError, LLMQuotaError, Exception) as exc:
        fallback["_parse_note"] = f"Parsed locally ({type(exc).__name__}). Add Gemini API key in Settings for AI deep parsing."
    return fallback

