"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  FileCheck2,
  Loader2,
  RefreshCw,
  Save,
  Sparkles,
} from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function ProfileAnalysisPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [analyzing, setAnalyzing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [savedMsg, setSavedMsg] = useState("");

  const [analysis, setAnalysis] = useState<any>(null);
  const [resume, setResume] = useState<any>(null);

  // Editable Profile fields
  const [fullName, setFullName] = useState("");
  const [headline, setHeadline] = useState("");
  const [summary, setSummary] = useState("");
  const [skillsText, setSkillsText] = useState("");
  const [educationText, setEducationText] = useState("");
  const [projectsText, setProjectsText] = useState("");
  const [experienceText, setExperienceText] = useState("");
  const [certsText, setCertsText] = useState("");

  const populateProfileForm = (prof: any, resItem: any, an: any) => {
    const struct = resItem?.structured_data || {};
    setFullName(prof?.full_name || struct.name || "");
    setHeadline(prof?.headline || "");
    setSummary(prof?.summary || struct.summary || "");

    const skillList = prof?.skills?.length ? prof.skills : an?.skills_detected || struct.skills || [];
    setSkillsText(Array.isArray(skillList) ? skillList.join(", ") : "");

    const eduList = prof?.education?.length ? prof.education : an?.education || struct.education || [];
    setEducationText(
      Array.isArray(eduList)
        ? eduList
            .map((e: any) => (typeof e === "string" ? e : e.text || JSON.stringify(e)))
            .join("\n")
        : ""
    );

    const projList = prof?.projects?.length ? prof.projects : an?.projects || struct.projects || [];
    setProjectsText(
      Array.isArray(projList)
        ? projList
            .map((p: any) =>
              typeof p === "string" ? p : p.name ? `${p.name}: ${p.description || ""}` : JSON.stringify(p)
            )
            .join("\n")
        : ""
    );

    const expList = prof?.experience?.length ? prof.experience : an?.experience || struct.experience || [];
    setExperienceText(
      Array.isArray(expList)
        ? expList
            .map((x: any) => (typeof x === "string" ? x : x.text || JSON.stringify(x)))
            .join("\n")
        : ""
    );

    const certList = prof?.certifications?.length
      ? prof.certifications
      : an?.certifications || struct.certifications || [];
    setCertsText(Array.isArray(certList) ? certList.join(", ") : "");
  };

  const runAnalysis = async () => {
    setAnalyzing(true);
    setError("");
    try {
      const res = await apiFetch("/api/resumes/analyze", { method: "POST" });
      setAnalysis(res.analysis || null);
      setResume(res.resume || null);
      populateProfileForm(res.profile || {}, res.resume || {}, res.analysis || {});
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Resume analysis failed.");
    } finally {
      setAnalyzing(false);
    }
  };

  useEffect(() => {
    (async () => {
      try {
        const [pRes, rRes] = await Promise.all([
          apiFetch("/api/profile"),
          apiFetch("/api/resumes"),
        ]);
        const originals = (rRes.resumes || []).filter((r: any) => r.is_original);
        const orig = originals[0] || null;
        setResume(orig);

        const existingAnalysis = orig?.structured_data?._analysis || null;
        if (existingAnalysis) {
          setAnalysis(existingAnalysis);
          populateProfileForm(pRes.profile || {}, orig, existingAnalysis);
        } else if (orig) {
          // Automatically start Resume Analysis Agent once a resume exists
          setLoading(false);
          await runAnalysis();
          return;
        }
      } catch (err: any) {
        setError(err.message || "Failed to load profile analysis.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const handleSaveProfile = async (goToJobs = false) => {
    setSaving(true);
    setError("");
    setSavedMsg("");
    try {
      const skillsArr = skillsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const eduArr = educationText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean)
        .map((text) => ({ text }));
      const projArr = projectsText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean)
        .map((line) => {
          const [name, ...rest] = line.split(":");
          return { name: name.trim(), description: rest.join(":").trim() };
        });
      const expArr = experienceText
        .split("\n")
        .map((s) => s.trim())
        .filter(Boolean)
        .map((text) => ({ text }));
      const certsArr = certsText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);

      await apiFetch("/api/profile", {
        method: "PUT",
        body: JSON.stringify({
          full_name: fullName.trim(),
          headline: headline.trim(),
          summary: summary.trim(),
          skills: skillsArr,
          education: eduArr,
          projects: projArr,
          experience: expArr,
          certifications: certsArr,
        }),
      });
      setSavedMsg("Profile summary saved to Supabase.");
      notifyWorkflowRefresh();
      if (goToJobs) {
        router.push("/jobs");
      }
    } catch (err: any) {
      setError(err.message || "Failed to update profile.");
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-6 text-sm text-[#A1A1AA]">
        <Loader2 className="mr-2 inline h-4 w-4 animate-spin" />
        Loading profile and resume analysis...
      </Card>
    );
  }

  if (!resume) {
    return (
      <Card className="space-y-4 p-6">
        <h1 className="text-xl font-semibold text-[#F5F5F5]">Resume Required First</h1>
        <p className="text-sm text-[#A1A1AA]">
          Upload your original PDF or DOCX resume before running the Resume Analysis Agent.
        </p>
        <Link href="/resumes">
          <PrimaryButton>
            <span>Go to Step 1: Upload Resume</span>
            <ArrowRight className="h-4 w-4" />
          </PrimaryButton>
        </Link>
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div>
          <div className="mb-1 flex items-center gap-2">
            <span className="rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D]">
              Step 3 of 10
            </span>
            <StatusPill status={analyzing ? "analyzing" : analysis ? "analysis completed" : "pending"} />
          </div>
          <h1 className="text-2xl font-semibold text-[#F5F5F5]">
            Resume Analysis & Editable Profile
          </h1>
          <p className="mt-1 text-sm text-[#A1A1AA]">
            Review skills detected from <span className="text-[#F5F5F5]">{resume.file_name}</span>, inspect missing keywords against your target roles, and refine your verified profile.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <SecondaryButton onClick={runAnalysis} disabled={analyzing}>
            {analyzing ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <RefreshCw className="h-4 w-4" />
            )}
            <span>{analyzing ? "Analyzing..." : "Re-analyze Resume"}</span>
          </SecondaryButton>
          {analysis && (
            <PrimaryButton onClick={() => handleSaveProfile(true)} disabled={saving}>
              <span>Save & Find Matching Jobs</span>
              <ArrowRight className="h-4 w-4" />
            </PrimaryButton>
          )}
        </div>
      </div>

      {error && (
        <div className="flex items-center gap-2 rounded-xl border border-[#E28A8A]/40 bg-[#E28A8A]/10 px-4 py-3 text-sm text-[#E28A8A]">
          <AlertCircle className="h-4 w-4 shrink-0" />
          <span>{error}</span>
        </div>
      )}

      {savedMsg && (
        <div className="flex items-center gap-2 rounded-xl border border-[#86B99A]/40 bg-[#86B99A]/10 px-4 py-3 text-sm text-[#86B99A]">
          <CheckCircle2 className="h-4 w-4 shrink-0" />
          <span>{savedMsg}</span>
        </div>
      )}

      {analyzing && !analysis ? (
        <Card className="flex items-center gap-3 p-6 text-sm text-[#E8D27D]">
          <Loader2 className="h-5 w-5 animate-spin" />
          <span>Resume Analysis Agent is extracting your education, projects, skills, and keywords...</span>
        </Card>
      ) : null}

      {analysis && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <Card className="p-5">
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-[#F5F5F5]">
              <FileCheck2 className="h-4 w-4 text-[#86B99A]" />
              <span>Skills Detected ({(analysis.skills_detected || []).length})</span>
            </div>
            <div className="flex flex-wrap gap-1.5">
              {(analysis.skills_detected || []).map((skill: string) => (
                <span
                  key={skill}
                  className="rounded-lg border border-[#86B99A]/30 bg-[#86B99A]/10 px-2.5 py-1 text-xs text-[#86B99A]"
                >
                  {skill}
                </span>
              ))}
            </div>

            <div className="mt-4">
              <p className="text-xs font-semibold uppercase tracking-wider text-[#A1A1AA]">
                Relevant Job Roles
              </p>
              <div className="mt-1.5 flex flex-wrap gap-1.5">
                {(analysis.relevant_job_roles || []).map((role: string) => (
                  <span
                    key={role}
                    className="rounded-lg border border-[#E8D27D]/30 bg-[#28230F] px-2.5 py-1 text-xs text-[#E8D27D]"
                  >
                    {role}
                  </span>
                ))}
              </div>
            </div>
          </Card>

          <Card className="p-5">
            <div className="mb-2 flex items-center gap-2 text-sm font-semibold text-[#F5F5F5]">
              <Sparkles className="h-4 w-4 text-[#DDBB72]" />
              <span>Missing / Weak Keywords & Suggestions</span>
            </div>
            {(analysis.missing_or_weak_keywords || []).length > 0 ? (
              <div className="mb-3 flex flex-wrap gap-1.5">
                {analysis.missing_or_weak_keywords.map((kw: string) => (
                  <span
                    key={kw}
                    className="rounded-lg border border-[#DDBB72]/35 bg-[#DDBB72]/10 px-2.5 py-1 text-xs text-[#DDBB72]"
                  >
                    {kw}
                  </span>
                ))}
              </div>
            ) : (
              <p className="mb-3 text-xs text-[#86B99A]">
                Strong skill coverage against your selected target preferences.
              </p>
            )}
            <ul className="space-y-1.5 text-xs text-[#A1A1AA]">
              {(analysis.resume_improvement_suggestions || []).map((tip: string, idx: number) => (
                <li key={idx} className="rounded-lg border border-[#292929] bg-[#191919] px-3 py-2">
                  {tip}
                </li>
              ))}
            </ul>
          </Card>
        </div>
      )}

      {/* Editable Profile Summary */}
      <Card className="space-y-4 p-6">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-base font-semibold text-[#F5F5F5]">
              Verified Editable Profile Summary
            </h2>
            <p className="text-xs text-[#A1A1AA]">
              Correct any extracted details below before searching and matching jobs.
            </p>
          </div>
          <SecondaryButton onClick={() => handleSaveProfile(false)} disabled={saving}>
            <Save className="h-4 w-4" />
            <span>{saving ? "Saving..." : "Save Profile"}</span>
          </SecondaryButton>
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">Full Name</label>
            <input
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">Headline</label>
            <input
              value={headline}
              onChange={(e) => setHeadline(e.target.value)}
              placeholder="e.g. Python & AI/ML Engineer"
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
        </div>

        <div>
          <label className="text-xs font-medium text-[#A1A1AA]">Professional Summary</label>
          <textarea
            rows={3}
            value={summary}
            onChange={(e) => setSummary(e.target.value)}
            className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
          />
        </div>

        <div>
          <label className="text-xs font-medium text-[#A1A1AA]">
            Verified Technical Skills (comma-separated)
          </label>
          <textarea
            rows={2}
            value={skillsText}
            onChange={(e) => setSkillsText(e.target.value)}
            className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-sm text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Projects (one per line: Name: Description)
            </label>
            <textarea
              rows={4}
              value={projectsText}
              onChange={(e) => setProjectsText(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Experience (one entry per line)
            </label>
            <textarea
              rows={4}
              value={experienceText}
              onChange={(e) => setExperienceText(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Education (one entry per line)
            </label>
            <textarea
              rows={2}
              value={educationText}
              onChange={(e) => setEducationText(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
          <div>
            <label className="text-xs font-medium text-[#A1A1AA]">
              Certifications (comma-separated)
            </label>
            <textarea
              rows={2}
              value={certsText}
              onChange={(e) => setCertsText(e.target.value)}
              className="mt-1.5 w-full rounded-xl border border-[#292929] bg-[#1B1B1B] px-3 py-2 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#292929] pt-4">
          <p className="text-xs text-[#A1A1AA]">
            Your profile is ready. Find matching jobs next.
          </p>
          <PrimaryButton onClick={() => handleSaveProfile(true)} disabled={saving}>
            <span>Save & Continue to Find Jobs</span>
            <ArrowRight className="h-4 w-4" />
          </PrimaryButton>
        </div>
      </Card>
    </div>
  );
}

