"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  CheckCircle2,
  Download,
  Edit3,
  FileText,
  Loader2,
  Save,
  Sparkles,
  Trash2,
} from "lucide-react";
import { apiFetch, downloadProtectedFile, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function CustomizedResumesPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [originalResume, setOriginalResume] = useState<any>(null);
  const [customizedList, setCustomizedList] = useState<any[]>([]);
  const [shortlistedJobs, setShortlistedJobs] = useState<any[]>([]);
  const [active, setActive] = useState<any>(null);
  const [jobsMap, setJobsMap] = useState<Record<string, any>>({});

  const [generating, setGenerating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [editSummary, setEditSummary] = useState("");
  const [editSkills, setEditSkills] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  const loadData = async () => {
    try {
      const [rRes, jRes] = await Promise.all([
        apiFetch("/api/resumes"),
        apiFetch("/api/jobs"),
      ]);
      const resumes = rRes.resumes || [];
      const orig = resumes.find((r: any) => r.is_original) || null;
      const custom = resumes.filter((r: any) => !r.is_original);
      setOriginalResume(orig);
      setCustomizedList(custom);

      const jm: Record<string, any> = {};
      const shortlisted: any[] = [];
      for (const j of jRes.jobs || []) {
        jm[j.id] = j;
        if (j.selected) shortlisted.push(j);
      }
      setJobsMap(jm);
      setShortlistedJobs(shortlisted);

      if (custom.length > 0) {
        const nextActive =
          active && custom.find((c: any) => c.id === active.id)
            ? custom.find((c: any) => c.id === active.id)
            : custom[0];
        setActive(nextActive);
        setEditSummary(nextActive.structured_data?.summary || "");
        setEditSkills((nextActive.structured_data?.skills || []).join(", "));
      } else {
        setActive(null);
      }
    } catch (err: any) {
      setError(err.message || "Failed to load customized resumes.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadData();
  }, []);

  const selectActive = (item: any) => {
    setActive(item);
    setEditSummary(item.structured_data?.summary || "");
    setEditSkills((item.structured_data?.skills || []).join(", "));
    if (item.job_id && typeof window !== "undefined") {
      localStorage.setItem("cp_active_job_id", item.job_id);
    }
  };

  const generateForSelectedJobs = async () => {
    if (!shortlistedJobs.length) {
      setError("Please shortlist at least one job first in Step 5.");
      return;
    }
    setGenerating(true);
    setError("");
    setMsg("");
    try {
      const res = await apiFetch("/api/resumes/customize", {
        method: "POST",
        body: JSON.stringify({ job_ids: shortlistedJobs.map((j) => j.id) }),
      });
      setMsg(
        `Generated ${(res.resumes || []).length} tailored resume version(s) preserving your original template.`
      );
      await loadData();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Failed to generate customized resumes.");
    } finally {
      setGenerating(false);
    }
  };

  const saveEdits = async () => {
    if (!active) return;
    setSaving(true);
    setError("");
    setMsg("");
    try {
      await apiFetch(`/api/resumes/${active.id}`, {
        method: "PUT",
        body: JSON.stringify({
          structured_data: {
            ...(active.structured_data || {}),
            summary: editSummary,
            skills: editSkills
              .split(",")
              .map((s) => s.trim())
              .filter(Boolean),
          },
          summary: editSummary,
          skills: editSkills
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean),
        }),
      });
      setMsg("Saved edits and regenerated PDF/DOCX.");
      await loadData();
    } catch (err: any) {
      setError(err.message || "Failed to update resume.");
    } finally {
      setSaving(false);
    }
  };

  const approveResume = async (id: string) => {
    setError("");
    setMsg("");
    try {
      await apiFetch(`/api/resumes/${id}/approve`, { method: "POST" });
      setMsg("Resume approved! Ready to attach in Step 8 Outreach.");
      await loadData();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Approval failed.");
    }
  };

  const deleteResume = async (id: string) => {
    setError("");
    try {
      await apiFetch(`/api/resumes/${id}`, { method: "DELETE" });
      if (active?.id === id) setActive(null);
      await loadData();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Delete failed.");
    }
  };

  const hasApproved = customizedList.some((r) => r.status === "approved");

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div>
          <span className="inline-block rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D]">
            Step 7 of 10
          </span>
          <h1 className="mt-1 text-2xl font-semibold text-[#F5F5F5]">Customized Resumes</h1>
          <p className="mt-1 text-sm text-[#A1A1AA]">
            Generate job-specific PDF & DOCX resumes preserving your original layout, section order, and verified facts only.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <PrimaryButton
            onClick={generateForSelectedJobs}
            disabled={generating || !originalResume || shortlistedJobs.length === 0}
          >
            {generating ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Sparkles className="h-4 w-4" />
            )}
            <span>
              {generating
                ? "Customizing..."
                : `Customize for Shortlisted (${shortlistedJobs.length})`}
            </span>
          </PrimaryButton>
          {hasApproved && (
            <PrimaryButton onClick={() => router.push("/outreach")}>
              <span>Generate Outreach</span>
              <ArrowRight className="h-4 w-4" />
            </PrimaryButton>
          )}
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-[#E28A8A]/40 bg-[#E28A8A]/10 px-4 py-3 text-sm text-[#E28A8A]">
          {error}
        </div>
      )}

      {msg && (
        <div className="rounded-xl border border-[#86B99A]/40 bg-[#86B99A]/10 px-4 py-3 text-sm text-[#86B99A]">
          {msg}
        </div>
      )}

      {!originalResume && !loading && (
        <Card className="p-5 text-sm text-[#A1A1AA]">
          Please upload your original resume first in{" "}
          <Link href="/resumes" className="text-[#E8D27D] underline">
            Step 1: My Resume
          </Link>
          .
        </Card>
      )}

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        {/* Left List of Versions */}
        <Card className="p-4">
          <h2 className="mb-3 text-sm font-semibold text-[#F5F5F5]">
            Job-Specific Versions ({customizedList.length})
          </h2>
          {loading ? (
            <p className="text-xs text-[#A1A1AA]">Loading...</p>
          ) : customizedList.length === 0 ? (
            <div className="rounded-xl border border-dashed border-[#292929] p-4 text-center text-xs text-[#A1A1AA]">
              No customized resumes yet. Shortlist jobs in Step 5 and click &ldquo;Customize for Shortlisted&rdquo;.
            </div>
          ) : (
            <div className="space-y-2">
              {customizedList.map((item) => {
                const job = item.job_id ? jobsMap[item.job_id] : null;
                const isActive = active?.id === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => selectActive(item)}
                    className={`w-full rounded-xl border p-3 text-left transition ${
                      isActive
                        ? "border-[#E8D27D]/60 bg-[#28230F]/50"
                        : "border-[#292929] bg-[#191919] hover:border-[#E8D27D]/30"
                    }`}
                  >
                    <div className="flex items-start justify-between gap-2">
                      <p className="text-xs font-semibold text-[#F5F5F5]">
                        {job ? job.title : item.title}
                      </p>
                      <StatusPill status={item.status || "customized"} />
                    </div>
                    <p className="mt-0.5 text-[11px] text-[#A1A1AA]">
                      {job ? job.company : "Custom version"} • v{item.version || 1}
                    </p>
                  </button>
                );
              })}
            </div>
          )}
        </Card>

        {/* Right Side-by-Side Comparison & Actions */}
        <div className="space-y-4 lg:col-span-2">
          {active ? (
            <Card className="space-y-4 p-5">
              <div className="flex flex-col gap-3 border-b border-[#292929] pb-4 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <div className="flex items-center gap-2">
                    <h2 className="text-base font-semibold text-[#F5F5F5]">{active.title}</h2>
                    <StatusPill status={active.status || "customized"} />
                  </div>
                  <p className="mt-0.5 text-xs text-[#A1A1AA]">
                    Template preserved from {originalResume?.file_name || "original resume"} • Created{" "}
                    {active.created_at ? new Date(active.created_at).toLocaleString() : ""}
                  </p>
                </div>

                <div className="flex flex-wrap gap-2">
                  <SecondaryButton
                    onClick={() =>
                      downloadProtectedFile(
                        `/api/resumes/${active.id}/download?fmt=pdf`,
                        `${active.title || "resume"}.pdf`
                      )
                    }
                    className="px-3 py-1.5 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>PDF</span>
                  </SecondaryButton>
                  <SecondaryButton
                    onClick={() =>
                      downloadProtectedFile(
                        `/api/resumes/${active.id}/download?fmt=docx`,
                        `${active.title || "resume"}.docx`
                      )
                    }
                    className="px-3 py-1.5 text-xs"
                  >
                    <Download className="h-3.5 w-3.5" />
                    <span>DOCX</span>
                  </SecondaryButton>
                  {active.status !== "approved" && (
                    <PrimaryButton
                      onClick={() => approveResume(active.id)}
                      className="px-3 py-1.5 text-xs"
                    >
                      <CheckCircle2 className="h-3.5 w-3.5" />
                      <span>Approve Resume</span>
                    </PrimaryButton>
                  )}
                  <SecondaryButton
                    onClick={() => deleteResume(active.id)}
                    className="px-2.5 py-1.5 text-xs text-[#E28A8A]"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </SecondaryButton>
                </div>
              </div>

              {/* What Changed */}
              {active.changes_summary && (
                <div className="rounded-xl border border-[#292929] bg-[#191919] p-3.5">
                  <p className="text-xs font-semibold text-[#E8D27D]">What Changed</p>
                  <p className="mt-1 whitespace-pre-wrap text-xs text-[#A1A1AA]">
                    {active.changes_summary}
                  </p>
                </div>
              )}

              {/* Original vs Customized Comparison */}
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                <div className="rounded-xl border border-[#292929] bg-[#191919]/60 p-3.5">
                  <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[#A1A1AA]">
                    <FileText className="h-3.5 w-3.5" />
                    <span>Original Summary & Skills</span>
                  </p>
                  <p className="text-xs text-[#71717A]">
                    {originalResume?.structured_data?.summary || "No original summary recorded."}
                  </p>
                  <p className="mt-2 text-[11px] text-[#71717A]">
                    Skills: {(originalResume?.structured_data?.skills || []).join(", ")}
                  </p>
                </div>

                <div className="rounded-xl border border-[#E8D27D]/30 bg-[#191919] p-3.5">
                  <p className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold text-[#E8D27D]">
                    <Edit3 className="h-3.5 w-3.5" />
                    <span>Tailored Summary & Skills (Editable)</span>
                  </p>
                  <textarea
                    rows={4}
                    value={editSummary}
                    onChange={(e) => setEditSummary(e.target.value)}
                    className="w-full rounded-lg border border-[#292929] bg-[#141414] p-2 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
                  />
                  <label className="mt-2 block text-[11px] text-[#A1A1AA]">
                    Reordered Verified Skills
                  </label>
                  <input
                    value={editSkills}
                    onChange={(e) => setEditSkills(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-[#292929] bg-[#141414] px-2.5 py-1.5 text-xs text-[#F5F5F5] focus:border-[#E8D27D] focus:outline-none"
                  />
                  <div className="mt-2.5 flex justify-end">
                    <SecondaryButton
                      onClick={saveEdits}
                      disabled={saving}
                      className="px-3 py-1.5 text-xs"
                    >
                      <Save className="h-3.5 w-3.5" />
                      <span>{saving ? "Saving..." : "Save & Rebuild PDF/DOCX"}</span>
                    </SecondaryButton>
                  </div>
                </div>
              </div>
            </Card>
          ) : (
            <Card className="p-8 text-center text-sm text-[#A1A1AA]">
              Select a customized resume version on the left or generate tailored resumes for your shortlisted jobs.
            </Card>
          )}

          {hasApproved && (
            <div className="flex flex-col items-start justify-between gap-3 rounded-xl border border-[#86B99A]/35 bg-[#86B99A]/10 p-4 sm:flex-row sm:items-center">
              <p className="text-sm font-medium text-[#F5F5F5]">
                Your resumes are ready. Generate personalized outreach.
              </p>
              <Link href="/outreach">
                <PrimaryButton>
                  <span>Go to Outreach (Step 8)</span>
                  <ArrowRight className="h-4 w-4" />
                </PrimaryButton>
              </Link>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

