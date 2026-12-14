"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { CheckCircle2, Download, ExternalLink, History, Kanban, Table2 } from "lucide-react";
import { apiFetch, downloadProtectedFile, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

const TRACKER_STATUSES = [
  "Shortlisted",
  "Company researched",
  "Contact approved",
  "Resume customized",
  "Application ready",
  "Applied",
  "Email sent",
  "Assessment",
  "Interview scheduled",
  "Interview completed",
  "Offer",
  "Rejected",
];

function normalizeTrackerStatus(raw: string): string {
  if (TRACKER_STATUSES.includes(raw)) return raw;
  if (raw === "Resume Ready") return "Resume customized";
  if (raw === "Contact Researched") return "Company researched";
  if (raw === "Outreach Drafted") return "Application ready";
  if (raw === "Interview") return "Interview scheduled";
  return "Shortlisted";
}

export default function TrackerPage() {
  const [jobs, setJobs] = useState<any[]>([]);
  const [packagesByJob, setPackagesByJob] = useState<Record<string, any>>({});
  const [resumesByJob, setResumesByJob] = useState<Record<string, any>>({});
  const [view, setView] = useState<"board" | "table">("board");
  const [expandedHistory, setExpandedHistory] = useState<string | null>(null);
  const [notesDraft, setNotesDraft] = useState<Record<string, string>>({});

  const loadJobs = async () => {
    const [res, rRes, readyRes] = await Promise.all([
      apiFetch("/api/jobs"),
      apiFetch("/api/resumes"),
      apiFetch("/api/applications/ready"),
    ]);
    const list = res.jobs || [];
    setJobs(list);
    const pMap: Record<string, any> = {};
    for (const pkg of readyRes.applications || []) {
      if (pkg.job?.id) pMap[pkg.job.id] = pkg;
    }
    setPackagesByJob(pMap);

    const rMap: Record<string, any> = {};
    for (const r of rRes.resumes || []) {
      if (r.job_id && !r.is_original && !rMap[r.job_id]) rMap[r.job_id] = r;
    }
    setResumesByJob(rMap);
    const nd: Record<string, string> = {};
    for (const j of list) nd[j.id] = j.notes || "";
    setNotesDraft(nd);
  };

  useEffect(() => {
    loadJobs();
  }, []);

  const updateStatus = async (jobId: string, status: string, notes?: string) => {
    await apiFetch(`/api/jobs/${jobId}/status`, {
      method: "PUT",
      body: JSON.stringify({ application_status: status, notes }),
    });
    await loadJobs();
    notifyWorkflowRefresh();
  };

  const getAppliedDate = (job: any) => {
    const hist = job.status_history || [];
    const appliedEntry = [...hist].reverse().find((h: any) => h.status === "Applied");
    if (appliedEntry?.changed_at) return appliedEntry.changed_at.slice(0, 10);
    return "—";
  };

  return (
    <div className="space-y-6">
      <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Application Tracker</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Opening an application link never marks a job as Applied — confirm submission explicitly after applying.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setView("board")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 border cursor-pointer ${
              view === "board"
                ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
                : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
            }`}
          >
            <Kanban className="w-3.5 h-3.5" />
            <span>Kanban Board</span>
          </button>
          <button
            type="button"
            onClick={() => setView("table")}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium flex items-center gap-1.5 border cursor-pointer ${
              view === "table"
                ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
                : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
            }`}
          >
            <Table2 className="w-3.5 h-3.5" />
            <span>Table</span>
          </button>
        </div>
      </Card>

      {view === "board" ? (
        <div className="flex gap-3 overflow-x-auto pb-4">
          {TRACKER_STATUSES.map((st) => {
            const colJobs = jobs.filter(
              (j) => normalizeTrackerStatus(j.application_status) === st
            );
            return (
              <div
                key={st}
                className="min-w-[265px] w-[265px] bg-[#141414] border border-[#292929] rounded-xl p-3 space-y-2.5 shrink-0"
              >
                <div className="flex items-center justify-between text-xs font-semibold text-[#F5F5F5] px-1">
                  <span>{st}</span>
                  <span className="px-2 py-0.5 rounded bg-[#191919] border border-[#292929] text-[#E8D27D]">
                    {colJobs.length}
                  </span>
                </div>
                <div className="space-y-2.5">
                  {colJobs.length === 0 ? (
                    <div className="p-3 rounded-lg border border-dashed border-[#292929] text-[11px] text-[#71717A] text-center">
                      No jobs
                    </div>
                  ) : (
                    colJobs.map((j) => {
                      const res = resumesByJob[j.id];
                      return (
                        <div
                          key={j.id}
                          className="p-3 rounded-xl bg-[#101010] border border-[#292929] space-y-2 text-xs"
                        >
                          <div className="flex items-start justify-between gap-2">
                            <div className="font-semibold text-[#F5F5F5] leading-snug">
                              {j.title}
                            </div>
                            <span className="text-[11px] font-semibold text-[#E8D27D] shrink-0">
                              {j.match_score}%
                            </span>
                          </div>
                          <div className="text-[#A1A1AA]">{j.company}</div>
                          <div className="text-[11px] text-[#71717A] flex flex-wrap gap-x-2">
                            <span>Resume: {res ? `v${res.version}` : "Original"}</span>
                            {j.application_status === "Applied" && (
                              <span>· Applied: {getAppliedDate(j)}</span>
                            )}
                          </div>
                          <select
                            value={normalizeTrackerStatus(j.application_status)}
                            onChange={(e) => updateStatus(j.id, e.target.value, notesDraft[j.id])}
                            className="w-full px-2 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[11px] text-[#F5F5F5]"
                          >
                            {TRACKER_STATUSES.map((opt) => (
                              <option key={opt} value={opt}>
                                {opt}
                              </option>
                            ))}
                          </select>
                          <div className="flex items-center justify-between gap-2 pt-1">
                            <a
                              href={j.application_url}
                              target="_blank"
                              rel="noreferrer"
                              className="text-[11px] text-[#E8D27D] hover:underline flex items-center gap-1"
                            >
                              <span>Open Link</span>
                              <ExternalLink className="w-3 h-3" />
                            </a>
                            {j.application_status !== "Applied" && (
                              <button
                                type="button"
                                onClick={() =>
                                  updateStatus(j.id, "Applied", notesDraft[j.id] || "Confirmed applied by user")
                                }
                                className="text-[11px] px-2 py-1 rounded bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30 hover:bg-[#342d13] cursor-pointer"
                              >
                                Confirm Applied
                              </button>
                            )}
                          </div>
                          {packagesByJob[j.id] && (
                            <div className="flex flex-wrap gap-2 pt-1.5 border-t border-[#292929] text-[10px] text-[#A1A1AA]">
                              <Link href="/application-ready" className="text-[#E8D27D] hover:underline">
                                Package
                              </Link>
                              <span>·</span>
                              <Link href={`/interview?job_id=${j.id}`} className="hover:text-[#F5F5F5]">
                                Prep ({packagesByJob[j.id].interview_sessions_count})
                              </Link>
                              <span>·</span>
                              <span>
                                {packagesByJob[j.id].approved_contacts?.length || 0} contacts
                              </span>
                            </div>
                          )}
                        </div>
                      );
                    })
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <Card className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-[#292929] text-[#A1A1AA] bg-[#0D0D0D]">
              <tr>
                <th className="p-4">Company &amp; Role</th>
                <th className="p-4">Match</th>
                <th className="p-4">Resume</th>
                <th className="p-4">Applied Date</th>
                <th className="p-4">Status</th>
                <th className="p-4">Notes</th>
                <th className="p-4">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[#292929]">
              {jobs.length === 0 ? (
                <tr>
                  <td colSpan={7} className="p-8 text-center text-[#71717A]">
                    No applications tracked yet. Find jobs first!
                  </td>
                </tr>
              ) : (
                jobs.map((j) => {
                  const res = resumesByJob[j.id];
                  return (
                    <React.Fragment key={j.id}>
                      <tr className="hover:bg-[#191919]/40">
                        <td className="p-4">
                          <div className="font-semibold text-[#F5F5F5]">{j.title}</div>
                          <div className="text-[#A1A1AA]">{j.company} · {j.location}</div>
                        </td>
                        <td className="p-4">
                          <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30 font-semibold">
                            {j.match_score}%
                          </span>
                        </td>
                        <td className="p-4">
                          {res ? (
                            <div className="flex items-center gap-2">
                              <StatusPill status={`v${res.version} (${res.status})`} />
                              <button
                                type="button"
                                onClick={() =>
                                  downloadProtectedFile(`/api/resumes/${res.id}/download?fmt=pdf`, `${res.file_name}.pdf`)
                                }
                                className="text-[#E8D27D] hover:underline flex items-center gap-1 cursor-pointer"
                              >
                                <Download className="w-3 h-3" />
                                <span>PDF</span>
                              </button>
                            </div>
                          ) : (
                            <Link href="/resumes" className="text-[#A1A1AA] hover:text-[#E8D27D] underline">
                              Customize
                            </Link>
                          )}
                        </td>
                        <td className="p-4 text-[#A1A1AA]">{getAppliedDate(j)}</td>
                        <td className="p-4">
                          <select
                            value={normalizeTrackerStatus(j.application_status)}
                            onChange={(e) => updateStatus(j.id, e.target.value, notesDraft[j.id])}
                            className="px-2.5 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                          >
                            {TRACKER_STATUSES.map((s) => (
                              <option key={s} value={s}>{s}</option>
                            ))}
                          </select>
                        </td>
                        <td className="p-4">
                          <div className="flex gap-1.5">
                            <input
                              value={notesDraft[j.id] || ""}
                              onChange={(e) => setNotesDraft({ ...notesDraft, [j.id]: e.target.value })}
                              placeholder="Notes..."
                              className="px-2.5 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] w-36"
                            />
                            <SecondaryButton
                              type="button"
                              onClick={() => updateStatus(j.id, j.application_status, notesDraft[j.id])}
                              className="!py-1 !px-2.5"
                            >
                              Save
                            </SecondaryButton>
                          </div>
                        </td>
                        <td className="p-4">
                          <div className="flex flex-wrap items-center gap-2">
                            <a
                              href={j.application_url}
                              target="_blank"
                              rel="noreferrer"
                              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[#E8D27D]"
                            >
                              <span>Open</span>
                              <ExternalLink className="w-3 h-3" />
                            </a>
                            {j.application_status !== "Applied" && (
                              <PrimaryButton
                                type="button"
                                onClick={() =>
                                  updateStatus(j.id, "Applied", notesDraft[j.id] || "Confirmed applied by user")
                                }
                                className="!py-1 !px-2.5"
                              >
                                <CheckCircle2 className="w-3 h-3" />
                                <span>Confirm Applied</span>
                              </PrimaryButton>
                            )}
                            <button
                              type="button"
                              onClick={() => setExpandedHistory(expandedHistory === j.id ? null : j.id)}
                              className="text-[#A1A1AA] hover:text-[#E8D27D] flex items-center gap-1 cursor-pointer"
                            >
                              <History className="w-3.5 h-3.5" />
                              <span>({(j.status_history || []).length})</span>
                            </button>
                          </div>
                        </td>
                      </tr>
                      {expandedHistory === j.id && (
                        <tr className="bg-[#0D0D0D]">
                          <td colSpan={7} className="p-4 space-y-1">
                            <div className="font-semibold text-[#E8D27D] mb-1">Timeline</div>
                            {(j.status_history || []).map((h: any, idx: number) => (
                              <div key={idx} className="text-[11px] text-[#A1A1AA]">
                                • <strong className="text-[#F5F5F5]">{h.status}</strong> — {h.changed_at?.slice(0, 16).replace("T", " ")} ({h.note})
                              </div>
                            ))}
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })
              )}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
