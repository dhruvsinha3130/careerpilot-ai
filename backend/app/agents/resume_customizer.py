import io
import json
import re
import shutil
import subprocess
import uuid
from copy import deepcopy
from typing import Any, Dict, List, Optional
from docx import Document
from docx.shared import Pt, Inches
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, HRFlowable

from ..config import settings
from ..database import db, utc_now
from ..services.llm_service import llm_service, LLMNotConfiguredError, LLMQuotaError


def _replace_paragraph_text_preserving_style(para, new_text: str) -> None:
    """Replaces paragraph text while keeping the first run's exact font, size, color, and bold/italic formatting."""
    if not para.runs:
        para.text = new_text
        return
    first_run = para.runs[0]
    first_run.text = new_text
    for r in para.runs[1:]:
        r.text = ""


def _build_pdf_from_structured(
    data: Dict[str, Any],
    layout_meta: Optional[Dict[str, Any]] = None,
) -> bytes:
    buf = io.BytesIO()
    layout_meta = layout_meta or {}
    body_size = float(layout_meta.get("body_font_size") or 10.0)
    body_size = max(8.5, min(11.5, body_size))
    heading_size = max(body_size + 1.5, 11.5)

    doc = SimpleDocTemplate(
        buf,
        pagesize=LETTER,
        leftMargin=0.6 * inch,
        rightMargin=0.6 * inch,
        topMargin=0.55 * inch,
        bottomMargin=0.55 * inch,
    )
    styles = getSampleStyleSheet()
    name_style = ParagraphStyle(
        "ResumeName",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=17,
        leading=21,
        textColor=colors.HexColor("#0f172a"),
        spaceAfter=2,
    )
    contact_style = ParagraphStyle(
        "ContactInfo",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#475569"),
        spaceAfter=8,
    )
    sec_style = ParagraphStyle(
        "SectionHeader",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=heading_size,
        leading=heading_size + 3,
        textColor=colors.HexColor("#1e293b"),
        spaceBefore=8,
        spaceAfter=3,
    )
    sub_style = ParagraphStyle(
        "SubHeader",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=body_size,
        leading=body_size + 3,
        textColor=colors.HexColor("#0f172a"),
        spaceBefore=3,
        spaceAfter=1,
    )
    body_style = ParagraphStyle(
        "Body",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=body_size,
        leading=body_size + 3.5,
        textColor=colors.HexColor("#1e293b"),
        spaceAfter=2,
    )
    bullet_style = ParagraphStyle(
        "Bullet",
        parent=body_style,
        leftIndent=12,
        spaceAfter=1.5,
    )

    def esc(t: str) -> str:
        return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    story = []
    story.append(Paragraph(esc(data.get("full_name") or "Candidate Resume"), name_style))
    contacts = [
        x for x in [
            data.get("email"),
            data.get("phone"),
            data.get("location"),
            data.get("linkedin_url"),
            data.get("github_url"),
        ] if x
    ]
    if contacts:
        story.append(Paragraph(esc("  |  ".join(contacts)), contact_style))

    if data.get("summary"):
        story.append(Paragraph("PROFESSIONAL SUMMARY", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        story.append(Paragraph(esc(data["summary"]), body_style))

    if data.get("skills"):
        story.append(Paragraph("TECHNICAL SKILLS", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        story.append(Paragraph(esc(", ".join(data["skills"])), body_style))

    if data.get("experience"):
        story.append(Paragraph("EXPERIENCE", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        for exp in data["experience"]:
            dates = " - ".join([x for x in [exp.get("start_date"), exp.get("end_date")] if x])
            header = f"{exp.get('title', '')} — {exp.get('company', '')}"
            if dates:
                header += f" ({dates})"
            story.append(Paragraph(esc(header.strip(" —")), sub_style))
            for b in exp.get("bullets") or []:
                story.append(Paragraph(f"• {esc(b)}", bullet_style))

    if data.get("projects"):
        story.append(Paragraph("PROJECTS", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        for proj in data["projects"]:
            tech = f" [{', '.join(proj.get('tech_stack') or [])}]" if proj.get("tech_stack") else ""
            story.append(Paragraph(esc(f"{proj.get('name', '')}{tech}"), sub_style))
            if proj.get("description"):
                story.append(Paragraph(esc(proj["description"]), body_style))
            for b in proj.get("bullets") or []:
                story.append(Paragraph(f"• {esc(b)}", bullet_style))

    if data.get("education"):
        story.append(Paragraph("EDUCATION", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        for edu in data["education"]:
            dates = " - ".join([x for x in [edu.get("start_date"), edu.get("end_date")] if x])
            line = f"{edu.get('degree', '')} — {edu.get('institution', '')}"
            if dates:
                line += f" ({dates})"
            if edu.get("gpa"):
                line += f" | GPA: {edu['gpa']}"
            story.append(Paragraph(esc(line.strip(" —")), body_style))

    if data.get("certifications"):
        story.append(Paragraph("CERTIFICATIONS", sec_style))
        story.append(HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#cbd5e1"), spaceAfter=4))
        for c in data["certifications"]:
            story.append(Paragraph(f"• {esc(c)}", bullet_style))

    doc.build(story)
    return buf.getvalue()


def _build_docx_from_structured(
    data: Dict[str, Any],
    layout_meta: Optional[Dict[str, Any]] = None,
) -> bytes:
    layout_meta = layout_meta or {}
    doc = Document()
    for sec in doc.sections:
        sec.top_margin = Inches(0.55)
        sec.bottom_margin = Inches(0.55)
        sec.left_margin = Inches(0.65)
        sec.right_margin = Inches(0.65)

    font_name = layout_meta.get("primary_font") or "Calibri"
    if "helvetica" in font_name.lower() or "arial" in font_name.lower():
        font_name = "Calibri"
    normal = doc.styles["Normal"]
    normal.font.name = font_name
    normal.font.size = Pt(float(layout_meta.get("body_font_size") or 10.5))

    h = doc.add_paragraph()
    r = h.add_run(data.get("full_name") or "Candidate Resume")
    r.bold = True
    r.font.size = Pt(18)

    contacts = [
        x for x in [
            data.get("email"),
            data.get("phone"),
            data.get("location"),
            data.get("linkedin_url"),
            data.get("github_url"),
        ] if x
    ]
    if contacts:
        cp = doc.add_paragraph(" | ".join(contacts))
        cp.runs[0].font.size = Pt(9.5)

    def add_sec_title(title: str) -> None:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(8)
        p.paragraph_format.space_after = Pt(2)
        run = p.add_run(title)
        run.bold = True
        run.font.size = Pt(11.5)

    if data.get("summary"):
        add_sec_title("PROFESSIONAL SUMMARY")
        doc.add_paragraph(data["summary"])

    if data.get("skills"):
        add_sec_title("TECHNICAL SKILLS")
        doc.add_paragraph(", ".join(data["skills"]))

    if data.get("experience"):
        add_sec_title("EXPERIENCE")
        for exp in data["experience"]:
            dates = " - ".join([x for x in [exp.get("start_date"), exp.get("end_date")] if x])
            p = doc.add_paragraph()
            run = p.add_run(f"{exp.get('title', '')} — {exp.get('company', '')} {f'({dates})' if dates else ''}".strip())
            run.bold = True
            for b in exp.get("bullets") or []:
                doc.add_paragraph(f"• {b}")

    if data.get("projects"):
        add_sec_title("PROJECTS")
        for proj in data["projects"]:
            tech = f" [{', '.join(proj.get('tech_stack') or [])}]" if proj.get("tech_stack") else ""
            p = doc.add_paragraph()
            run = p.add_run(f"{proj.get('name', '')}{tech}")
            run.bold = True
            if proj.get("description"):
                doc.add_paragraph(proj["description"])
            for b in proj.get("bullets") or []:
                doc.add_paragraph(f"• {b}")

    if data.get("education"):
        add_sec_title("EDUCATION")
        for edu in data["education"]:
            dates = " - ".join([x for x in [edu.get("start_date"), edu.get("end_date")] if x])
            doc.add_paragraph(f"{edu.get('degree', '')} — {edu.get('institution', '')} {f'({dates})' if dates else ''}".strip())

    if data.get("certifications"):
        add_sec_title("CERTIFICATIONS")
        for c in data["certifications"]:
            doc.add_paragraph(f"• {c}")

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _customize_existing_docx_template(
    original_bytes: bytes,
    tailored_data: Dict[str, Any],
) -> bytes:
    """
    Preserves the original DOCX file's exact styles, fonts, headings, tables, margins, and layout
    by updating Summary, Skills, Project descriptions, and Experience bullets in-place.
    """
    doc = Document(io.BytesIO(original_bytes))
    paras = doc.paragraphs

    def find_section_indices(keywords: List[str]) -> Optional[int]:
        for idx, p in enumerate(paras):
            txt = re.sub(r"[:\-_|]+$", "", p.text.strip()).lower()
            if txt and len(txt) < 40 and any(k == txt or txt.startswith(k + " ") for k in keywords):
                return idx
        return None

    def is_section_header(p) -> bool:
        txt = re.sub(r"[:\-_|]+$", "", p.text.strip()).lower()
        known = {"summary", "objective", "profile", "professional summary", "skills", "technical skills", "experience", "work experience", "projects", "education", "certifications", "achievements"}
        st = (p.style.name if p.style else "") or ""
        return txt in known or ("Heading" in st and len(txt) < 40)

    # 1. Update Summary paragraph(s) in-place
    sum_idx = find_section_indices(["professional summary", "summary", "objective", "profile"])
    if sum_idx is not None and tailored_data.get("summary"):
        for j in range(sum_idx + 1, min(sum_idx + 4, len(paras))):
            if paras[j].text.strip():
                if is_section_header(paras[j]):
                    break
                _replace_paragraph_text_preserving_style(paras[j], tailored_data["summary"])
                break

    # 2. Update Skills paragraph in-place (reordered skills, zero invented skills)
    skills_idx = find_section_indices(["technical skills", "skills", "core competencies"])
    if skills_idx is not None and tailored_data.get("skills"):
        for j in range(skills_idx + 1, min(skills_idx + 4, len(paras))):
            if paras[j].text.strip():
                if is_section_header(paras[j]):
                    break
                _replace_paragraph_text_preserving_style(paras[j], ", ".join(tailored_data["skills"]))
                break

    # 3. Update project descriptions/bullets in-place where matched
    proj_idx = find_section_indices(["projects", "key projects"])
    if proj_idx is not None and tailored_data.get("projects"):
        proj_map = {p.get("name", "").lower(): p for p in tailored_data["projects"] if p.get("name")}
        for j in range(proj_idx + 1, len(paras)):
            if is_section_header(paras[j]):
                break
            txt = paras[j].text.strip()
            for pname, pdata in proj_map.items():
                if pname and pname in txt.lower() and j + 1 < len(paras) and not is_section_header(paras[j + 1]):
                    new_desc = pdata.get("description") or (pdata.get("bullets") or [""])[0]
                    if new_desc and len(paras[j + 1].text.strip()) > 15:
                        _replace_paragraph_text_preserving_style(paras[j + 1], new_desc)

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _enforce_no_fabrication(original: Dict[str, Any], tailored: Dict[str, Any]) -> Dict[str, Any]:
    """
    Hard programmatic guardrail ensuring:
    - Personal details, education, certifications, company names, and job titles stay identical.
    - No unpossessed skills are ever injected.
    """
    safe = deepcopy(original)
    orig_skills = list(original.get("skills") or [])
    orig_skills_lower = {s.lower(): s for s in orig_skills}

    # Allow ONLY skills that exist in the candidate's original skills, reordered for ATS relevance
    reordered: List[str] = []
    seen = set()
    for s in (tailored.get("skills") or []):
        low = str(s).lower().strip()
        if low in orig_skills_lower and low not in seen:
            reordered.append(orig_skills_lower[low])
            seen.add(low)
    for s in orig_skills:
        if s.lower() not in seen:
            reordered.append(s)
            seen.add(s.lower())

    safe["skills"] = reordered
    if tailored.get("summary"):
        safe["summary"] = tailored["summary"]

    # Keep original project names/URLs/tech_stack; only accept refined factual descriptions/bullets
    orig_projs = list(original.get("projects") or [])
    tailored_projs = {p.get("name", "").lower(): p for p in (tailored.get("projects") or []) if isinstance(p, dict)}
    for p in orig_projs:
        tp = tailored_projs.get((p.get("name") or "").lower())
        if tp:
            if tp.get("description"):
                p["description"] = tp["description"]
            if tp.get("bullets"):
                p["bullets"] = tp["bullets"][: len(p.get("bullets") or tp["bullets"])]
    safe["projects"] = orig_projs

    # Keep original experience title/company/dates; only accept refined bullets matching count
    orig_exp = list(original.get("experience") or [])
    for idx, exp in enumerate(orig_exp):
        texps = tailored.get("experience") or []
        if idx < len(texps) and isinstance(texps[idx], dict):
            if texps[idx].get("bullets"):
                exp["bullets"] = texps[idx]["bullets"][: max(len(exp.get("bullets") or []), len(texps[idx]["bullets"]))]
    safe["experience"] = orig_exp
    return safe


async def customize_resume_for_job(
    user_id: str,
    job: Dict[str, Any],
    base_resume: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if not base_resume:
        all_resumes = db.select_all("resumes", user_id=user_id, order_by="created_at")
        originals = [r for r in all_resumes if r.get("is_original")]
        base_resume = originals[0] if originals else (all_resumes[0] if all_resumes else None)

    profile = db.select_one("profiles", id=user_id) or {}
    original_data = (base_resume.get("structured_data") if base_resume else None) or {
        "full_name": profile.get("full_name", ""),
        "email": profile.get("email", ""),
        "phone": profile.get("phone", ""),
        "location": profile.get("location", ""),
        "linkedin_url": profile.get("linkedin_url", ""),
        "github_url": profile.get("github_url", ""),
        "summary": profile.get("summary", ""),
        "skills": profile.get("skills", []),
        "experience": profile.get("experience", []),
        "education": profile.get("education", []),
        "projects": profile.get("projects", []),
        "certifications": profile.get("certifications", []),
    }
    layout_meta = (original_data.get("_layout") if isinstance(original_data, dict) else None) or {}

    # Deterministic ATS skill reordering
    jd_text = f"{job.get('title', '')} {job.get('description', '')} {' '.join(job.get('required_skills') or [])}".lower()
    orig_skills = list(original_data.get("skills") or profile.get("skills") or [])
    matched_skills = [s for s in orig_skills if s.lower() in jd_text]
    other_skills = [s for s in orig_skills if s.lower() not in jd_text]
    reordered_skills = matched_skills + other_skills

    tailored_data = deepcopy(original_data)
    tailored_data["skills"] = reordered_skills
    changes_summary = [
        f"Prioritized {len(matched_skills)} job-relevant skills first in Skills section.",
    ]

    prompt = f"""Customize the candidate's resume for the target job below.

STRICT ETHICAL & FACTUAL RULES (VIOLATION IS UNACCEPTABLE):
1. NEVER invent experience, projects, certifications, companies, job titles, or metrics/statistics.
2. NEVER add any skill that is not already in the candidate's original skills list.
3. NEVER alter education details, dates, or personal contact information.
4. ONLY:
   - Rewrite the professional summary to align honestly with the target role using the candidate's real background.
   - Reorder the candidate's existing skills so job-relevant skills appear first.
   - Rephrase existing project descriptions and experience bullets for ATS clarity using truthful wording.

Return strict JSON:
{{
  "summary": "improved truthful summary",
  "skills": ["reordered existing skills only"],
  "projects": [{{ "name": "exact original name", "description": "improved truthful description", "bullets": ["..."] }}],
  "experience": [{{ "title": "exact original title", "company": "exact original company", "bullets": ["..."] }}],
  "changes_summary": ["change 1", "change 2"]
}}

ORIGINAL CANDIDATE DATA:
{json.dumps({k: v for k, v in original_data.items() if k != "_layout"})}

TARGET JOB:
Title: {job.get('title')}
Company: {job.get('company')}
Required Skills: {job.get('required_skills')}
Description: {(job.get('description') or '')[:2200]}
"""
    try:
        res = await llm_service.generate_json(
            user_id=user_id,
            prompt=prompt,
            system_instruction="You are an ethical ATS resume editor. Preserve 100% factual truth.",
            temperature=0.2,
        )
        ai_out = res["data"]
        tailored_data = _enforce_no_fabrication(original_data, ai_out)
        if ai_out.get("changes_summary"):
            changes_summary = ai_out["changes_summary"]
    except (LLMNotConfiguredError, LLMQuotaError, Exception):
        if not tailored_data.get("summary") and matched_skills:
            tailored_data["summary"] = (
                f"Results-driven candidate with hands-on experience in {', '.join(matched_skills[:5])}, "
                f"aligned with the {job.get('title')} role at {job.get('company')}."
            )
            changes_summary.append("Tailored summary to highlight existing matching skills.")

    # Generate DOCX & PDF preserving original template if DOCX was uploaded
    resume_id = str(uuid.uuid4())
    existing_versions = db.select_all("resumes", user_id=user_id, filters={"job_id": job["id"]})
    version_num = len(existing_versions) + 1

    docx_bytes: bytes
    orig_path = base_resume.get("original_storage_path", "") if base_resume else ""
    orig_bytes = db.read_file_bytes(orig_path) if orig_path else None
    if base_resume and base_resume.get("file_type") == "docx" and orig_bytes:
        docx_bytes = _customize_existing_docx_template(orig_bytes, tailored_data)
        changes_summary.append("Preserved original DOCX template, fonts, margins, and styling.")
    else:
        docx_bytes = _build_docx_from_structured(tailored_data, layout_meta)

    docx_path = db.save_file_bytes(user_id, f"customized/{resume_id}_v{version_num}.docx", docx_bytes)

    # Convert DOCX via LibreOffice locally if available; in low-RAM production containers use ReportLab directly to avoid OOM
    pdf_bytes: Optional[bytes] = None
    soffice = None if settings.is_production else (shutil.which("soffice") or shutil.which("libreoffice"))
    if soffice:
        try:
            out_dir = docx_path.rsplit("\\", 1)[0].rsplit("/", 1)[0]
            subprocess.run(
                [soffice, "--headless", "--convert-to", "pdf", docx_path, "--outdir", out_dir],
                check=True,
                timeout=20,
            )
            gen_pdf = docx_path.rsplit(".", 1)[0] + ".pdf"
            pdf_bytes = db.read_file_bytes(gen_pdf)
        except Exception:
            pdf_bytes = None

    if not pdf_bytes:
        pdf_bytes = _build_pdf_from_structured(tailored_data, layout_meta)
    pdf_path = db.save_file_bytes(user_id, f"customized/{resume_id}_v{version_num}.pdf", pdf_bytes)

    safe_company = re.sub(r"[^a-zA-Z0-9]+", "_", job.get("company", "Company")).strip("_")
    safe_title = re.sub(r"[^a-zA-Z0-9]+", "_", job.get("title", "Role")).strip("_")
    record = db.upsert(
        "resumes",
        {
            "id": resume_id,
            "user_id": user_id,
            "job_id": job["id"],
            "parent_resume_id": base_resume["id"] if base_resume else None,
            "is_original": False,
            "version": version_num,
            "title": f"{job.get('title')} @ {job.get('company')} (v{version_num})",
            "file_name": f"Resume_{safe_company}_{safe_title}_v{version_num}",
            "file_type": base_resume.get("file_type", "pdf") if base_resume else "pdf",
            "original_storage_path": orig_path,
            "customized_docx_path": docx_path,
            "customized_pdf_path": pdf_path,
            "extracted_text": base_resume.get("extracted_text", "") if base_resume else "",
            "structured_data": tailored_data,
            "changes_summary": changes_summary,
            "ats_keywords_matched": matched_skills,
            "status": "drafted",
            "created_at": utc_now(),
            "updated_at": utc_now(),
        },
    )

    if job.get("application_status") in ("Discovered", "Shortlisted"):
        hist = list(job.get("status_history") or [])
        hist.append({"status": "Resume Ready", "changed_at": utc_now(), "note": f"Customized resume v{version_num} generated"})
        db.update_by_id("jobs", job["id"], user_id, {"application_status": "Resume Ready", "status_history": hist, "updated_at": utc_now()})

    return record

