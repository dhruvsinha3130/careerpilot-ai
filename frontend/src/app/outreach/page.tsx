"use client";

import React, { useEffect, useState } from "react";
import { CheckCircle2, Copy, ExternalLink, Loader2, Mail, Save, Send, ShieldCheck } from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

type OutreachSection = "referral_email" | "recruiter_email" | "linkedin_conn" | "linkedin_msg" | "follow_up";

export default function OutreachPage() {
  const [items, setItems] = useState<any[]>([]);
  const [section, setSection] = useState<OutreachSection>("referral_email");
  const [loading, setLoading] = useState(true);
  const [generating, setGenerating] = useState(false);
  const [confirmSendItem, setConfirmSendItem] = useState<any>(null);
  const [msg, setMsg] = useState("");
  const [copiedId, setCopiedId] = useState("");

  const loadOutreach = async () => {
    try {
      const res = await apiFetch("/api/outreach");
      setItems(res.outreach || []);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadOutreach();
  }, []);

  const handleGenerate = async () => {
    setGenerating(true);
    setMsg("");
    try {
      await apiFetch("/api/outreach/generate", { method: "POST", body: JSON.stringify({}) });
      await loadOutreach();
      notifyWorkflowRefresh();
      setMsg("Generated referral emails, recruiter drafts, and LinkedIn messages. Next, prepare for interviews in Interview Coach.");
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setGenerating(false);
    }
  };

  const handleSave = async (item: any) => {
    await apiFetch(`/api/outreach/${item.id}`, {
      method: "PUT",
      body: JSON.stringify({
        email_subject: item.email_subject,
        email_body: item.email_body,
        linkedin_connection_note: item.linkedin_connection_note,
        linkedin_referral_message: item.linkedin_referral_message,
        follow_up_message: item.follow_up_message,
        status: item.status,
      }),
    });
    setMsg("Draft saved.");
    await loadOutreach();
    notifyWorkflowRefresh();
  };

  const handleCreateGmailDraft = async (id: string) => {
    setMsg("");
    try {
      await apiFetch(`/api/outreach/${id}/gmail-draft`, { method: "POST" });
      setMsg("Gmail draft created with tailored resume attachment.");
      await loadOutreach();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setMsg(err.message);
    }
  };

  const handleConfirmSend = async () => {
    if (!confirmSendItem) return;
    try {
      await apiFetch(`/api/outreach/${confirmSendItem.id}/send?confirm=true`, { method: "POST" });
      setMsg("Email sent via Gmail.");
      setConfirmSendItem(null);
      await loadOutreach();
      notifyWorkflowRefresh();
    } catch (err: any) {
      setMsg(err.message);
      setConfirmSendItem(null);
    }
  };

  const copyText = (key: string, text: string) => {
    navigator.clipboard.writeText(text || "");
    setCopiedId(key);
    setTimeout(() => setCopiedId(""), 1500);
  };

  const isRecruiter = (c: any) => {
    const d = `${c?.department || ""} ${c?.designation || ""}`.toLowerCase();
    return d.includes("recruit") || d.includes("talent") || d.includes("hr");
  };

  const visibleItems = items.filter((it) => {
    if (section === "referral_email") return !isRecruiter(it.contact);
    if (section === "recruiter_email") return isRecruiter(it.contact);
    return true;
  });

  const sections: { id: OutreachSection; label: string }[] = [
    { id: "referral_email", label: "Referral Emails" },
    { id: "recruiter_email", label: "Recruiter Emails" },
    { id: "linkedin_conn", label: "LinkedIn Connection Requests" },
    { id: "linkedin_msg", label: "LinkedIn Messages" },
    { id: "follow_up", label: "Follow-ups" },
  ];

  return (
    <div className="space-y-6">
      <Card className="p-5 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Outreach</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Review, edit, create Gmail drafts, and send only after explicit confirmation.
          </p>
        </div>
        <PrimaryButton onClick={handleGenerate} disabled={generating}>
          {generating ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Mail className="w-3.5 h-3.5" />}
          <span>Generate Drafts for Approved Contacts</span>
        </PrimaryButton>
      </Card>

      {/* Section Tabs */}
      <div className="flex flex-wrap gap-2">
        {sections.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setSection(s.id)}
            className={`px-3.5 py-2 rounded-lg text-xs font-medium border cursor-pointer transition-colors ${
              section === s.id
                ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
                : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D]">
          {msg}
        </div>
      )}

      {loading ? (
        <div className="text-sm text-[#A1A1AA]">Loading outreach drafts...</div>
      ) : visibleItems.length === 0 ? (
        <Card className="p-10 text-center text-[#A1A1AA] text-sm">
          No drafts in this section yet. Approve contacts in <strong className="text-[#F5F5F5]">Companies &amp; Referrals</strong> and click Generate.
        </Card>
      ) : (
        <div className="space-y-4">
          {visibleItems.map((item) => {
            const idx = items.findIndex((x) => x.id === item.id);
            const showEmail = section === "referral_email" || section === "recruiter_email";
            const activeLinkedInField =
              section === "linkedin_conn"
                ? "linkedin_connection_note"
                : section === "linkedin_msg"
                ? "linkedin_referral_message"
                : "follow_up_message";

            return (
              <Card key={item.id} className="p-5 space-y-4 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#292929] pb-3">
                  <div>
                    <h2 className="text-sm font-semibold text-[#F5F5F5]">
                      {item.contact?.name || "Contact"} · {item.job?.title || "Role"} @ {item.job?.company || ""}
                    </h2>
                    <div className="text-[#A1A1AA] mt-0.5">
                      {item.contact?.designation}
                      {item.contact?.email ? ` · ${item.contact.email}` : " · No public email found"}
                      {item.resume ? ` · Attached Resume: ${item.resume.title} (v${item.resume.version})` : ""}
                      {item.follow_up_date ? ` · Follow-up: ${item.follow_up_date}` : ""}
                      {item.gmail_draft_id ? ` · Draft ID: ${item.gmail_draft_id}` : ""}
                      {item.gmail_message_id ? ` · Message ID: ${item.gmail_message_id}` : ""}
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <StatusPill status={item.status} />
                    {item.contact?.linkedin_url && (
                      <a
                        href={item.contact.linkedin_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[#E8D27D] hover:underline"
                      >
                        <span>LinkedIn</span>
                        <ExternalLink className="w-3 h-3" />
                      </a>
                    )}
                  </div>
                </div>

                {showEmail ? (
                  <div className="space-y-3">
                    <input
                      value={item.email_subject}
                      onChange={(e) => {
                        const next = [...items];
                        next[idx] = { ...item, email_subject: e.target.value };
                        setItems(next);
                      }}
                      className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                    />
                    <textarea
                      rows={7}
                      value={item.email_body}
                      onChange={(e) => {
                        const next = [...items];
                        next[idx] = { ...item, email_body: e.target.value };
                        setItems(next);
                      }}
                      className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                    />
                    <div className="flex flex-wrap gap-2">
                      <SecondaryButton type="button" onClick={() => handleSave(item)}>
                        <Save className="w-3.5 h-3.5 text-[#E8D27D]" />
                        <span>Save</span>
                      </SecondaryButton>
                      <SecondaryButton
                        type="button"
                        onClick={() => copyText(`em-${item.id}`, `${item.email_subject}\n\n${item.email_body}`)}
                      >
                        <Copy className="w-3.5 h-3.5" />
                        <span>{copiedId === `em-${item.id}` ? "Copied" : "Copy"}</span>
                      </SecondaryButton>
                      <SecondaryButton type="button" onClick={() => handleCreateGmailDraft(item.id)}>
                        <CheckCircle2 className="w-3.5 h-3.5 text-[#E8D27D]" />
                        <span>Create Gmail Draft</span>
                      </SecondaryButton>
                      <PrimaryButton type="button" onClick={() => setConfirmSendItem(item)}>
                        <Send className="w-3.5 h-3.5" />
                        <span>Approve &amp; Send</span>
                      </PrimaryButton>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-3">
                    <textarea
                      rows={4}
                      value={item[activeLinkedInField] || ""}
                      onChange={(e) => {
                        const next = [...items];
                        next[idx] = { ...item, [activeLinkedInField]: e.target.value };
                        setItems(next);
                      }}
                      className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                    />
                    <div className="flex flex-wrap gap-2">
                      <SecondaryButton type="button" onClick={() => handleSave(item)}>
                        <Save className="w-3.5 h-3.5 text-[#E8D27D]" />
                        <span>Save</span>
                      </SecondaryButton>
                      <PrimaryButton
                        type="button"
                        onClick={() => copyText(`${section}-${item.id}`, item[activeLinkedInField])}
                      >
                        <Copy className="w-3.5 h-3.5" />
                        <span>{copiedId === `${section}-${item.id}` ? "Copied!" : "Copy Message"}</span>
                      </PrimaryButton>
                    </div>
                  </div>
                )}
              </Card>
            );
          })}
        </div>
      )}

      {confirmSendItem && (
        <div className="fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] rounded-2xl max-w-md w-full p-6 space-y-4">
            <div className="flex items-center gap-2 text-[#E8D27D] font-semibold text-sm">
              <ShieldCheck className="w-5 h-5" />
              <span>Confirm Email Send</span>
            </div>
            <p className="text-xs text-[#A1A1AA] leading-relaxed">
              Send this email via Gmail to{" "}
              <strong className="text-[#F5F5F5]">{confirmSendItem.contact?.email || "(no email set)"}</strong> with subject{" "}
              <strong className="text-[#F5F5F5]">{confirmSendItem.email_subject}</strong>
              {confirmSendItem.resume ? (
                <>
                  {" "}and customized resume{" "}
                  <strong className="text-[#E8D27D]">{confirmSendItem.resume.title}</strong>
                </>
              ) : null}
              ?
            </p>
            <div className="flex justify-end gap-2">
              <SecondaryButton onClick={() => setConfirmSendItem(null)}>Cancel</SecondaryButton>
              <PrimaryButton onClick={handleConfirmSend}>Yes, Approve &amp; Send</PrimaryButton>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
