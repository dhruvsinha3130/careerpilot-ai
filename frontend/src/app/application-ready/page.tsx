"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  Building2,
  Check,
  CheckCircle2,
  Download,
  ExternalLink,
  FileCheck2,
  Loader2,
  Mail,
  MessageSquareCode,
  Rocket,
  Send,
  ShieldCheck,
  X,
} from "lucide-react";
import { apiFetch, downloadProtectedFile, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function ApplicationReadyPage() {
  const [packages, setPackages] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [msg, setMsg] = useState("");
  const [error, setError] = useState("");

  // Single or Batch confirmation modal
  const [confirmDrafts, setConfirmDrafts] = useState<any[]>([]);
  const [selectedDraftIds, setSelectedDraftIds] = useState<string[]>([]);

  const loadReady = async () => {
    try {
      const res = await apiFetch("/api/applications/ready");
      setPackages(res.applications || []);
    } catch (err: any) {
      setError(err.message || "Failed to load application packages.");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadReady();
  }, []);

  const prepareMissing = async (jobId?: string) => {
    setBusyId(jobId || "all");
    setError("");
    setMsg("");
    try {
      await apiFetch("/api/applications/prepare", {
        method: "POST",
        body: JSON.stringify({ job_ids: jobId ? [jobId] : undefined }),
      });
      await loadReady();
      notifyWorkflowRefresh();
      setMsg("Application packages prepared with tailored resumes and company/HR research.");
    } catch (err: any) {
      setError(err.message || "Preparation failed.");
    } finally {
      setBusyId("");
    }
  };

  const approveResume = async (resumeId: string) => {
    setError("");
    await apiFetch(`/api/resumes/${resumeId}/approve`, { method: "POST" });
    await loadReady();
    notifyWorkflowRefresh();
  };

  const setContactApproval = async (contactId: string, approval_status: "approved" | "rejected") => {
    await apiFetch(`/api/contacts/${contactId}/approval`, {
      method: "PUT",
      body: JSON.stringify({ approval_status }),
    });
    await loadReady();
    notifyWorkflowRefresh();
  };

  const generateDraftForJob = async (contactIds: string[]) => {
    setBusyId("draft");
    setError("");
    try {
      await apiFetch("/api/outreach/generate", {
        method: "POST",
        body: JSON.stringify({ contact_ids: contactIds }),
      });
      await loadReady();
      notifyWorkflowRefresh();
      setMsg("Personalized cold/referral email drafted with job-specific resume attached.");
    } catch (err: any) {
      setError(err.message || "Could not draft email.");
    } finally {
      setBusyId("");
    }
  };

  const createGmailDraft = async (outreachId: string) => {
    setError("");
    setMsg("");
    try {
      await apiFetch(`/api/outreach/${outreachId}/gmail-draft`, { method: "POST" });
      await loadReady();
      setMsg("Gmail draft created with tailored resume attachment.");
    } catch (err: any) {
      setError(err.message);
    }
  };

  const confirmAndSendBatch = async () => {
    setBusyId("send-batch");
    setError("");
    let sentCount = 0;
    try {
      for (const d of confirmDrafts) {
        await apiFetch(`/api/outreach/${d.id}/send?confirm=true`, { method: "POST" });
        sentCount += 1;
      }
      setMsg(`Sent ${sentCount} approved email(s) via Gmail.`);
      setConfirmDrafts([]);
      setSelectedDraftIds([]);
      await loadReady();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Sending failed.");
    } finally {
      setBusyId("");
    }
  };

  const confirmApplied = async (jobId: string) => {
    await apiFetch(`/api/jobs/${jobId}/status`, {
      method: "PUT",
      body: JSON.stringify({ application_status: "Applied", notes: "Confirmed applied by user" }),
    });
    await loadReady();
    notifyWorkflowRefresh();
  };

  const allSendableDrafts = packages.flatMap((pkg) =>
    (pkg.outreach || [])
      .filter((o: any) => o.status !== "Sent")
      .map((o: any) => ({
        ...o,
        _job: pkg.job,
        _resume: pkg.customized_resume,
        _contact: (pkg.contacts || []).find((c: any) => c.id === o.contact_id),
      }))
  );

  return (
    <div className="space-y-6">
      <Card className="p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <span className="inline-block rounded-md border border-[#E8D27D]/30 bg-[#28230F] px-2 py-0.5 text-[11px] font-semibold text-[#E8D27D] mb-1">
            One-Click Application Review
          </span>
          <h1 className="text-xl font-semibold text-[#F5F5F5]">Application Ready ({packages.length})</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Review each job&apos;s route, official link, tailored resume, approved HR contact, and cold email before applying or sending.
          </p>
        </div>

        <div className="flex flex-wrap gap-2">
          <SecondaryButton onClick={() => prepareMissing()} disabled={busyId !== ""}>
            {busyId === "all" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Rocket className="w-3.5 h-3.5 text-[#E8D27D]" />}
            <span>Prepare Missing Packages</span>
          </SecondaryButton>

          {selectedDraftIds.length > 0 && (
            <PrimaryButton
              onClick={() => {
                const chosen = allSendableDrafts.filter((d) => selectedDraftIds.includes(d.id));
                setConfirmDrafts(chosen);
              }}
            >
              <Send className="w-3.5 h-3.5" />
              <span>Review &amp; Send Selected Emails ({selectedDraftIds.length})</span>
            </PrimaryButton>
          )}
        </div>
      </Card>

      {error && (
        <div className="p-3 rounded-xl bg-[#261616] border border-[#492727] text-xs text-[#E28A8A]">
          {error}
        </div>
      )}
      {msg && (
        <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D]">
          {msg}
        </div>
      )}

      {loading ? (
        <Card className="p-6 text-xs text-[#A1A1AA]">Loading prepared applications...</Card>
      ) : packages.length === 0 ? (
        <Card className="p-10 text-center space-y-3">
          <p className="text-sm text-[#A1A1AA]">
            No selected applications yet. Search and shortlist jobs inside{" "}
            <Link href="/" className="text-[#E8D27D] underline">
              CareerPilot Chat
            </Link>
            , then click &ldquo;Continue with Selected Jobs&rdquo;.
          </p>
        </Card>
      ) : (
        <div className="space-y-5">
          {packages.map((pkg) => {
            const job = pkg.job;
            const resume = pkg.customized_resume;
            const contacts = pkg.contacts || [];
            const approvedContacts = pkg.approved_contacts || [];
            const drafts = pkg.outreach || [];
            const route = pkg.route || {};

            return (
              <Card key={job.id} className="p-5 space-y-4">
                {/* Top Header */}
                <div className="flex flex-col md:flex-row md:items-start justify-between gap-3 border-b border-[#292929] pb-4">
                  <div className="space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-base font-semibold text-[#F5F5F5]">
                        {job.title} — {job.company}
                      </h2>
                      <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] text-[11px] font-semibold">
                        {job.match_score ?? 0}%
                      </span>
                      <StatusPill status={job.application_status || "Shortlisted"} />
                    </div>
                    <p className="text-xs text-[#A1A1AA]">
                      {job.location} {job.work_mode ? `· ${job.work_mode}` : ""} · Source: {job.source}
                    </p>
                    <p className="text-[11px] text-[#E8D27D] font-medium">
                      Route: {route.route_type}
                    </p>
                  </div>

                  <div className="flex flex-wrap gap-2 shrink-0">
                    <a
                      href={job.application_url}
                      target="_blank"
                      rel="noreferrer"
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909]"
                    >
                      <span>Open Official Application</span>
                      <ExternalLink className="w-3.5 h-3.5" />
                    </a>
                    {job.application_status !== "Applied" && (
                      <SecondaryButton onClick={() => confirmApplied(job.id)}>
                        <CheckCircle2 className="w-3.5 h-3.5 text-[#86B99A]" />
                        <span>Confirm Applied</span>
                      </SecondaryButton>
                    )}
                    <Link href={`/interview?job_id=${job.id}`}>
                      <SecondaryButton>
                        <MessageSquareCode className="w-3.5 h-3.5 text-[#E8D27D]" />
                        <span>Interview Prep ({pkg.interview_sessions_count})</span>
                      </SecondaryButton>
                    </Link>
                  </div>
                </div>

                {/* 3-Column Package Grid: Checklist/Resume | Contacts | Outreach */}
                <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 text-xs">
                  {/* Column 1: Customized Resume + Checklist */}
                  <div className="p-3.5 rounded-xl bg-[#191919] border border-[#292929] space-y-3">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                        <FileCheck2 className="w-3.5 h-3.5 text-[#E8D27D]" />
                        Customized Resume
                      </span>
                      {resume && <StatusPill status={resume.status} />}
                    </div>

                    {resume ? (
                      <div className="space-y-2">
                        <p className="text-[#A1A1AA]">{resume.title} (v{resume.version})</p>
                        <div className="flex flex-wrap gap-1.5">
                          <SecondaryButton
                            onClick={() =>
                              downloadProtectedFile(`/api/resumes/${resume.id}/download?fmt=pdf`, `${resume.title}.pdf`)
                            }
                            className="!py-1 !px-2.5 text-[11px]"
                          >
                            <Download className="w-3 h-3" /> PDF
                          </SecondaryButton>
                          <SecondaryButton
                            onClick={() =>
                              downloadProtectedFile(`/api/resumes/${resume.id}/download?fmt=docx`, `${resume.title}.docx`)
                            }
                            className="!py-1 !px-2.5 text-[11px]"
                          >
                            <Download className="w-3 h-3" /> DOCX
                          </SecondaryButton>
                          {resume.status !== "approved" && (
                            <PrimaryButton
                              onClick={() => approveResume(resume.id)}
                              className="!py-1 !px-2.5 text-[11px]"
                            >
                              Approve
                            </PrimaryButton>
                          )}
                        </div>
                      </div>
                    ) : (
                      <SecondaryButton
                        onClick={() => prepareMissing(job.id)}
                        disabled={busyId !== ""}
                        className="!py-1.5 !px-3 text-[11px]"
                      >
                        Generate Tailored Resume
                      </SecondaryButton>
                    )}

                    {(route.checklist || []).length > 0 && (
                      <ul className="pt-2 border-t border-[#292929] space-y-1 text-[11px] text-[#A1A1AA]">
                        {route.checklist.map((item: string, idx: number) => (
                          <li key={idx}>• {item}</li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {/* Column 2: Company & HR Contacts */}
                  <div className="p-3.5 rounded-xl bg-[#191919] border border-[#292929] space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                        <Building2 className="w-3.5 h-3.5 text-[#E8D27D]" />
                        HR &amp; Referral Contacts ({contacts.length})
                      </span>
                      {approvedContacts.length > 0 && drafts.length === 0 && (
                        <button
                          type="button"
                          onClick={() => generateDraftForJob(approvedContacts.map((c: any) => c.id))}
                          className="text-[11px] text-[#E8D27D] hover:underline cursor-pointer"
                        >
                          Draft Emails →
                        </button>
                      )}
                    </div>

                    {contacts.length === 0 ? (
                      <p className="text-[11px] text-[#71717A]">
                        No public contacts found yet. Click Prepare Missing Packages or review in{" "}
                        <Link href="/companies" className="text-[#E8D27D] underline">
                          Companies &amp; Referrals
                        </Link>
                        .
                      </p>
                    ) : (
                      <div className="space-y-2 max-h-44 overflow-y-auto pr-1">
                        {contacts.slice(0, 4).map((c: any) => (
                          <div
                            key={c.id}
                            className="p-2 rounded-lg bg-[#141414] border border-[#292929] space-y-1"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="font-medium text-[#F5F5F5] truncate">{c.name}</span>
                              <StatusPill status={c.approval_status} />
                            </div>
                            <p className="text-[11px] text-[#A1A1AA] truncate">
                              {c.designation} {c.email ? `· ${c.email}` : ""}
                            </p>
                            {c.approval_status !== "approved" && (
                              <div className="flex gap-1.5 pt-1">
                                <button
                                  type="button"
                                  onClick={() => setContactApproval(c.id, "approved")}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#16221b] text-[#86B99A] border border-[#2a3f32] text-[10px] cursor-pointer"
                                >
                                  <Check className="w-2.5 h-2.5" /> Approve
                                </button>
                                <button
                                  type="button"
                                  onClick={() => setContactApproval(c.id, "rejected")}
                                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#261616] text-[#E28A8A] border border-[#492727] text-[10px] cursor-pointer"
                                >
                                  <X className="w-2.5 h-2.5" /> Reject
                                </button>
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Column 3: Prepared Cold Email & Send Controls */}
                  <div className="p-3.5 rounded-xl bg-[#191919] border border-[#292929] space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                        <Mail className="w-3.5 h-3.5 text-[#E8D27D]" />
                        Prepared Emails ({drafts.length})
                      </span>
                      <Link href="/outreach" className="text-[11px] text-[#A1A1AA] hover:text-[#E8D27D]">
                        Edit All →
                      </Link>
                    </div>

                    {drafts.length === 0 ? (
                      <p className="text-[11px] text-[#71717A]">
                        Approve a contact first, then click &ldquo;Draft Emails&rdquo; to prepare a personalized email with your tailored resume attached.
                      </p>
                    ) : (
                      <div className="space-y-2">
                        {drafts.map((d: any) => {
                          const contact = contacts.find((c: any) => c.id === d.contact_id);
                          const isChecked = selectedDraftIds.includes(d.id);
                          return (
                            <div
                              key={d.id}
                              className="p-2.5 rounded-lg bg-[#141414] border border-[#292929] space-y-1.5"
                            >
                              <div className="flex items-start justify-between gap-2">
                                <label className="flex items-center gap-2 font-medium text-[#F5F5F5] cursor-pointer">
                                  {d.status !== "Sent" && (
                                    <input
                                      type="checkbox"
                                      checked={isChecked}
                                      onChange={(e) =>
                                        setSelectedDraftIds((prev) =>
                                          e.target.checked
                                            ? [...prev, d.id]
                                            : prev.filter((x) => x !== d.id)
                                        )
                                      }
                                      className="accent-[#E8D27D]"
                                    />
                                  )}
                                  <span className="truncate">{d.email_subject}</span>
                                </label>
                                <StatusPill status={d.status} />
                              </div>
                              <p className="text-[11px] text-[#A1A1AA]">
                                To: {contact?.email || "(Add public email in Contacts)"} · Resume:{" "}
                                {resume ? resume.title : "None"}
                              </p>
                              <div className="flex flex-wrap gap-1.5 pt-1">
                                <SecondaryButton
                                  onClick={() => createGmailDraft(d.id)}
                                  className="!py-1 !px-2 text-[11px]"
                                >
                                  Gmail Draft
                                </SecondaryButton>
                                {d.status !== "Sent" && (
                                  <PrimaryButton
                                    onClick={() =>
                                      setConfirmDrafts([
                                        { ...d, _job: job, _resume: resume, _contact: contact },
                                      ])
                                    }
                                    className="!py-1 !px-2 text-[11px]"
                                  >
                                    <Send className="w-3 h-3" /> Send Email
                                  </PrimaryButton>
                                )}
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                </div>
              </Card>
            );
          })}
        </div>
      )}

      {/* Batch / Single Explicit Send Confirmation Modal */}
      {confirmDrafts.length > 0 && (
        <div className="fixed inset-0 bg-black/80 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] rounded-2xl max-w-lg w-full p-6 space-y-4">
            <div className="flex items-center gap-2 text-[#E8D27D] font-semibold text-sm">
              <ShieldCheck className="w-5 h-5" />
              <span>Confirm Sending {confirmDrafts.length} Email(s) via Gmail</span>
            </div>
            <div className="space-y-2 max-h-60 overflow-y-auto text-xs">
              {confirmDrafts.map((d) => (
                <div key={d.id} className="p-3 rounded-xl bg-[#191919] border border-[#292929] space-y-1">
                  <p className="font-medium text-[#F5F5F5]">
                    To: {d._contact?.email || "(Missing email — will reject safely)"}
                  </p>
                  <p className="text-[#A1A1AA]">Subject: {d.email_subject}</p>
                  <p className="text-[11px] text-[#E8D27D]">
                    Attachment: {d._resume?.title || "Tailored Resume"}
                  </p>
                </div>
              ))}
            </div>
            <div className="flex justify-end gap-2">
              <SecondaryButton onClick={() => setConfirmDrafts([])}>Cancel</SecondaryButton>
              <PrimaryButton onClick={confirmAndSendBatch} disabled={busyId === "send-batch"}>
                {busyId === "send-batch" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Send className="w-3.5 h-3.5" />}
                <span>Yes, Send Approved Email(s)</span>
              </PrimaryButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

