"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Building2,
  ExternalLink,
  FileText,
  Loader2,
  MapPin,
  MessageSquareCode,
  Rocket,
  Trash2,
} from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function ShortlistPage() {
  const router = useRouter();
  const [jobs, setJobs] = useState<any[]>([]);
  const [resumes, setResumes] = useState<any[]>([]);
  const [companies, setCompanies] = useState<any[]>([]);
  const [checkedIds, setCheckedIds] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState("");
  const [msg, setMsg] = useState("");

  const loadShortlist = async () => {
    try {
      const [jRes, rRes, cRes] = await Promise.all([
        apiFetch("/api/jobs?selected_only=true"),
        apiFetch("/api/resumes"),
        apiFetch("/api/companies"),
      ]);
      const jList = jRes.jobs || [];
      setJobs(jList);
      setResumes(rRes.resumes || []);
      setCompanies(cRes.companies || []);
      setCheckedIds(jList.map((j: any) => j.id));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadShortlist();
  }, []);

  const targetIds = checkedIds.length > 0 ? checkedIds : jobs.map((j) => j.id);

  const startApplicationPrep = async () => {
    if (!targetIds.length) return;
    setBusy("prep");
    setMsg("");
    try {
      await apiFetch("/api/companies/research", {
        method: "POST",
        body: JSON.stringify({ job_ids: targetIds }),
      });
      await apiFetch("/api/resumes/customize", {
        method: "POST",
        body: JSON.stringify({ job_ids: targetIds }),
      });
      setMsg("Company research and tailored resume drafts generated for your selected jobs. Review and approve them before outreach.");
      await loadShortlist();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setBusy("");
    }
  };

  const removeFromShortlist = async (jobId: string) => {
    await apiFetch("/api/jobs/bulk-select", {
      method: "POST",
      body: JSON.stringify({ job_ids: [jobId], selected: false }),
    });
    await loadShortlist();
    notifyWorkflowRefresh();
  };

  return (
    <div className="space-y-6">
      <Card className="p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Shortlist ({jobs.length})</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Select one or multiple shortlisted jobs to prepare company research and customized resumes. Outreach never sends automatically.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <PrimaryButton
            disabled={targetIds.length === 0 || busy !== ""}
            onClick={startApplicationPrep}
          >
            {busy === "prep" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Rocket className="w-3.5 h-3.5" />}
            <span>Start Application Preparation ({targetIds.length})</span>
          </PrimaryButton>
          <SecondaryButton
            disabled={targetIds.length === 0 || busy !== ""}
            onClick={async () => {
              setBusy("research");
              try {
                await apiFetch("/api/companies/research", {
                  method: "POST",
                  body: JSON.stringify({ job_ids: targetIds }),
                });
                notifyWorkflowRefresh();
                router.push("/companies");
              } finally {
                setBusy("");
              }
            }}
          >
            <Building2 className="w-3.5 h-3.5 text-[#E8D27D]" />
            <span>Research Companies</span>
          </SecondaryButton>
          <SecondaryButton
            disabled={targetIds.length === 0 || busy !== ""}
            onClick={async () => {
              setBusy("resume");
              try {
                await apiFetch("/api/resumes/customize", {
                  method: "POST",
                  body: JSON.stringify({ job_ids: targetIds }),
                });
                notifyWorkflowRefresh();
                router.push("/customized-resumes");
              } finally {
                setBusy("");
              }
            }}
          >
            <FileText className="w-3.5 h-3.5 text-[#E8D27D]" />
            <span>Customize Resumes</span>
          </SecondaryButton>
        </div>
      </Card>

      {msg && (
        <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D]">
          {msg}
        </div>
      )}

      {loading ? (
        <div className="text-sm text-[#A1A1AA]">Loading shortlist...</div>
      ) : jobs.length === 0 ? (
        <Card className="p-10 text-center text-[#A1A1AA] text-sm">
          No jobs shortlisted yet. Select jobs on <strong className="text-[#F5F5F5]">Find Jobs</strong> or from CareerPilot chat results.
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {jobs.map((job) => {
            const jobResume = resumes.find((r) => r.job_id === job.id);
            const compResearched = companies.some(
              (c) => (c.name || "").toLowerCase() === (job.company || "").toLowerCase()
            );
            const isChecked = checkedIds.includes(job.id);
            return (
              <Card key={job.id} className="p-5 space-y-3.5">
                <div className="flex items-start justify-between gap-3">
                  <div className="flex items-start gap-3">
                    <input
                      type="checkbox"
                      checked={isChecked}
                      onChange={(e) =>
                        setCheckedIds((prev) =>
                          e.target.checked
                            ? [...prev, job.id]
                            : prev.filter((id) => id !== job.id)
                        )
                      }
                      className="mt-1 w-4 h-4 accent-[#E8D27D] cursor-pointer"
                    />
                    <div>
                      <h3 className="text-base font-semibold text-[#F5F5F5]">{job.title}</h3>
                      <div className="text-xs text-[#A1A1AA] flex items-center gap-1.5 mt-0.5">
                        <span className="text-[#F5F5F5]">{job.company}</span>
                        <span>·</span>
                        <MapPin className="w-3 h-3 text-[#71717A]" />
                        <span>{job.location}</span>
                      </div>
                      <div className="text-[11px] text-[#71717A] mt-0.5">
                        Added: {(job.updated_at || job.discovered_at || "").slice(0, 10) || "Recent"}
                      </div>
                    </div>
                  </div>
                  <span className="text-xs font-semibold px-2.5 py-0.5 rounded-md bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30">
                    {job.match_score}%
                  </span>
                </div>

                <div className="flex flex-wrap gap-2 text-xs">
                  <StatusPill
                    status={jobResume ? `Resume: ${jobResume.status}` : "Resume: Not Customized"}
                  />
                  <StatusPill
                    status={compResearched ? "Company: Researched" : "Company: Pending"}
                  />
                </div>

                <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-[#292929]">
                  <SecondaryButton
                    type="button"
                    onClick={() => router.push(`/interview?job_id=${job.id}`)}
                    className="!py-1.5 !px-3"
                  >
                    <MessageSquareCode className="w-3.5 h-3.5 text-[#E8D27D]" />
                    <span>Interview Prep</span>
                  </SecondaryButton>
                  <a
                    href={job.application_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] text-xs text-[#E8D27D]"
                  >
                    <span>Official Link</span>
                    <ExternalLink className="w-3 h-3" />
                  </a>
                  <button
                    type="button"
                    onClick={() => removeFromShortlist(job.id)}
                    className="ml-auto text-xs px-2.5 py-1.5 rounded-lg text-[#E28A8A] hover:bg-[#261616] flex items-center gap-1 cursor-pointer"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                    <span>Remove</span>
                  </button>
                </div>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
