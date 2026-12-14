"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Building2,
  Check,
  ExternalLink,
  Loader2,
  Mail,
  ShieldAlert,
  Sparkles,
  Users,
  X,
} from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function CompaniesAndReferralsPage() {
  const router = useRouter();
  const [tab, setTab] = useState<"companies" | "contacts">("companies");
  const [companies, setCompanies] = useState<any[]>([]);
  const [contacts, setContacts] = useState<any[]>([]);
  const [jobs, setJobs] = useState<any[]>([]);
  const [emailInputs, setEmailInputs] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [generating, setGenerating] = useState(false);
  const [msg, setMsg] = useState("");

  const loadAll = async () => {
    try {
      const [cRes, ctRes, jRes] = await Promise.all([
        apiFetch("/api/companies"),
        apiFetch("/api/contacts"),
        apiFetch("/api/jobs"),
      ]);
      setCompanies(cRes.companies || []);
      setContacts(ctRes.contacts || []);
      setJobs(jRes.jobs || []);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleResearchShortlisted = async () => {
    setRunning(true);
    setMsg("");
    try {
      await apiFetch("/api/companies/research", {
        method: "POST",
        body: JSON.stringify({}),
      });
      await loadAll();
      notifyWorkflowRefresh();
      setMsg("Company and public referral contact research completed. Next, review and approve contacts, then customize resumes.");
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setRunning(false);
    }
  };

  const setApproval = async (id: string, status: "approved" | "rejected") => {
    await apiFetch(`/api/contacts/${id}/approval`, {
      method: "PUT",
      body: JSON.stringify({ approval_status: status }),
    });
    await loadAll();
    notifyWorkflowRefresh();
  };

  const saveEmail = async (id: string) => {
    const email = (emailInputs[id] || "").trim();
    await apiFetch(`/api/contacts/${id}/email`, {
      method: "PUT",
      body: JSON.stringify({ email }),
    });
    setMsg("Saved contact email.");
    await loadAll();
    notifyWorkflowRefresh();
  };

  const generateOutreach = async () => {
    setGenerating(true);
    setMsg("");
    try {
      await apiFetch("/api/outreach/generate", {
        method: "POST",
        body: JSON.stringify({}),
      });
      notifyWorkflowRefresh();
      router.push("/outreach");
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setGenerating(false);
    }
  };

  const approvedCount = contacts.filter((c) => c.approval_status === "approved").length;

  return (
    <div className="space-y-6">
      <Card className="p-5 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Companies &amp; Referrals</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Public company intelligence and discovered employees/recruiters. Emails are never fabricated; approve contacts before outreach.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <PrimaryButton onClick={handleResearchShortlisted} disabled={running}>
            {running ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5" />}
            <span>{running ? "Researching..." : "Research Shortlisted Companies"}</span>
          </PrimaryButton>
          <SecondaryButton disabled={approvedCount === 0 || generating} onClick={generateOutreach}>
            {generating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Mail className="w-3.5 h-3.5 text-[#E8D27D]" />}
            <span>Draft Outreach ({approvedCount} Approved)</span>
          </SecondaryButton>
          <PrimaryButton onClick={() => router.push("/customized-resumes")}>
            <span>Customize Resumes Next →</span>
          </PrimaryButton>
        </div>
      </Card>

      {/* Tabs */}
      <div className="flex gap-2">
        <button
          type="button"
          onClick={() => setTab("companies")}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-medium border cursor-pointer ${
            tab === "companies"
              ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
              : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
          }`}
        >
          <Building2 className="w-3.5 h-3.5" />
          <span>Companies ({companies.length})</span>
        </button>
        <button
          type="button"
          onClick={() => setTab("contacts")}
          className={`inline-flex items-center gap-2 px-4 py-2 rounded-lg text-xs font-medium border cursor-pointer ${
            tab === "contacts"
              ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
              : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
          }`}
        >
          <Users className="w-3.5 h-3.5" />
          <span>Referral Contacts ({contacts.length})</span>
        </button>
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D]">
          {msg}
        </div>
      )}

      {loading ? (
        <div className="text-sm text-[#A1A1AA]">Loading research data...</div>
      ) : tab === "companies" ? (
        companies.length === 0 ? (
          <Card className="p-10 text-center text-[#A1A1AA] text-sm">
            No companies researched yet. Shortlist jobs and click <strong className="text-[#F5F5F5]">Research Shortlisted Companies</strong>.
          </Card>
        ) : (
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {companies.map((c) => {
              const relatedJobs = jobs.filter(
                (j) => (j.company || "").toLowerCase() === (c.name || "").toLowerCase()
              );
              const companyContacts = contacts.filter(
                (ct) => (ct.company || "").toLowerCase() === (c.name || "").toLowerCase()
              );
              return (
                <Card key={c.id} className="p-5 space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div className="flex items-center gap-3">
                      <div className="w-9 h-9 rounded-lg bg-[#28230F] border border-[#E8D27D]/30 flex items-center justify-center">
                        <Building2 className="w-4 h-4 text-[#E8D27D]" />
                      </div>
                      <div>
                        <h2 className="text-base font-semibold text-[#F5F5F5]">{c.name}</h2>
                        <div className="text-xs text-[#A1A1AA]">
                          {c.industry || "Technology"} · {companyContacts.length} public contact(s)
                        </div>
                      </div>
                    </div>
                    {c.website && (
                      <a
                        href={c.website}
                        target="_blank"
                        rel="noreferrer"
                        className="text-xs text-[#E8D27D] hover:underline flex items-center gap-1"
                      >
                        <span>Website</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>

                  <div className="space-y-2 text-xs text-[#A1A1AA]">
                    <p><strong className="text-[#F5F5F5]">Overview:</strong> {c.overview || "N/A"}</p>
                    {c.products_services && (
                      <p><strong className="text-[#F5F5F5]">Products:</strong> {c.products_services}</p>
                    )}
                    {c.engineering_team_info && (
                      <p><strong className="text-[#F5F5F5]">Engineering:</strong> {c.engineering_team_info}</p>
                    )}
                  </div>

                  {(c.tech_stack || []).length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {c.tech_stack.map((t: string) => (
                        <span key={t} className="text-[11px] px-2 py-0.5 rounded bg-[#101010] border border-[#292929] text-[#E8D27D]">
                          {t}
                        </span>
                      ))}
                    </div>
                  )}

                  {relatedJobs.length > 0 && (
                    <div className="text-xs space-y-1 pt-2 border-t border-[#292929]">
                      <div className="font-medium text-[#F5F5F5]">Open Roles Tracked:</div>
                      {relatedJobs.map((rj) => (
                        <div key={rj.id} className="text-[#A1A1AA] flex items-center justify-between">
                          <span>{rj.title} ({rj.location})</span>
                          <span className="text-[#E8D27D]">{rj.match_score}%</span>
                        </div>
                      ))}
                    </div>
                  )}

                  {(c.source_urls || []).length > 0 && (
                    <div className="pt-2 border-t border-[#292929] flex flex-wrap gap-2">
                      {c.source_urls.slice(0, 3).map((u: string, i: number) => (
                        <a
                          key={i}
                          href={u}
                          target="_blank"
                          rel="noreferrer"
                          className="text-[11px] text-[#71717A] hover:text-[#E8D27D] underline truncate max-w-[220px]"
                        >
                          {u}
                        </a>
                      ))}
                    </div>
                  )}
                </Card>
              );
            })}
          </div>
        )
      ) : contacts.length === 0 ? (
        <Card className="p-10 text-center text-[#A1A1AA] text-sm">
          No referral contacts discovered yet. Research shortlisted companies first.
        </Card>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {contacts.map((c) => (
            <Card key={c.id} className="p-5 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h3 className="text-base font-semibold text-[#F5F5F5]">{c.name}</h3>
                  <p className="text-xs text-[#A1A1AA]">{c.designation}</p>
                  <p className="text-xs text-[#E8D27D]">{c.company} · {c.department}</p>
                </div>
                <StatusPill status={c.approval_status} />
              </div>

              <p className="text-xs text-[#A1A1AA]">{c.relevance_reason}</p>

              <div className="text-xs space-y-2">
                {c.email ? (
                  <span className="text-[#86B99A] block">
                    Email: {c.email} ({c.email_verification_status})
                  </span>
                ) : (
                  <span className="text-[#71717A] flex items-center gap-1">
                    <ShieldAlert className="w-3.5 h-3.5" />
                    Public email not listed (never fabricated)
                  </span>
                )}
                <div className="flex gap-2">
                  <input
                    type="email"
                    value={emailInputs[c.id] ?? c.email ?? ""}
                    onChange={(e) => setEmailInputs({ ...emailInputs, [c.id]: e.target.value })}
                    placeholder="Add verified email if known..."
                    className="flex-1 px-2.5 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] text-xs"
                  />
                  <SecondaryButton type="button" onClick={() => saveEmail(c.id)} className="!py-1 !px-2.5">
                    Save
                  </SecondaryButton>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 pt-3 border-t border-[#292929]">
                <div className="flex gap-3 text-xs">
                  {c.linkedin_url && (
                    <a href={c.linkedin_url} target="_blank" rel="noreferrer" className="text-[#E8D27D] hover:underline flex items-center gap-1">
                      <span>LinkedIn</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                  {c.source_url && (
                    <a href={c.source_url} target="_blank" rel="noreferrer" className="text-[#A1A1AA] hover:underline flex items-center gap-1">
                      <span>Source</span>
                      <ExternalLink className="w-3 h-3" />
                    </a>
                  )}
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={() => setApproval(c.id, "approved")}
                    className="px-3 py-1.5 rounded-lg bg-[#16221b] hover:bg-[#1e3025] text-[#86B99A] border border-[#2a3f32] text-xs flex items-center gap-1 cursor-pointer"
                  >
                    <Check className="w-3.5 h-3.5" />
                    <span>Approve</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setApproval(c.id, "rejected")}
                    className="px-3 py-1.5 rounded-lg bg-[#261616] hover:bg-[#341d1d] text-[#E28A8A] border border-[#492727] text-xs flex items-center gap-1 cursor-pointer"
                  >
                    <X className="w-3.5 h-3.5" />
                    <span>Reject</span>
                  </button>
                </div>
              </div>
            </Card>
          ))}
        </div>
      )}
    </div>
  );
}
