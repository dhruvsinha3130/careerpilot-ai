"use client";

import React, { useEffect, useState } from "react";
import { Award, BookOpen, Loader2, MessageSquareCode, Play, Send } from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton } from "@/components/ui";

const PREP_SECTIONS = [
  { id: "technical", label: "Technical Interview", key: "technical_questions" },
  { id: "coding", label: "Coding Interview", key: "programming_questions" },
  { id: "dsa", label: "DSA Practice", key: "dsa_questions" },
  { id: "sql", label: "SQL & DBMS Practice", key: "sql_dbms_questions" },
  { id: "os_cn", label: "OS & Computer Networks", key: "os_cn_questions" },
  { id: "projects", label: "Project-Based Questions", key: "project_questions" },
  { id: "company", label: "Company-Specific Prep", key: "company_overview" },
  { id: "hr", label: "HR Interview", key: "hr_questions" },
  { id: "mock", label: "Mock Interview", key: "mock" },
] as const;

export default function InterviewPage() {
  const [jobs, setJobs] = useState<any[]>([]);
  const [selectedJobId, setSelectedJobId] = useState("");
  const [activePrep, setActivePrep] = useState<any>(null);
  const [mockSession, setMockSession] = useState<any>(null);
  const [pastMocks, setPastMocks] = useState<any[]>([]);
  const [allSessions, setAllSessions] = useState<any[]>([]);
  const [section, setSection] = useState<string>("technical");
  const [answer, setAnswer] = useState("");
  const [loading, setLoading] = useState(false);

  const applyJobScope = (sessionsList: any[], jobId: string) => {
    const forJob = sessionsList.filter((s: any) => s.job_id === jobId);
    const prep = forJob.find((s: any) => s.mode === "prep_kit") || null;
    setActivePrep(prep);
    const mocks = forJob.filter((s: any) => s.mode?.startsWith("mock_"));
    setPastMocks(mocks);
    setMockSession((prev: any) => (prev && prev.job_id === jobId ? prev : mocks[0] || null));
  };

  const loadData = async (overrideJobId?: string) => {
    const [jRes, sRes] = await Promise.all([
      apiFetch("/api/jobs"),
      apiFetch("/api/interview/sessions"),
    ]);
    const jList = jRes.jobs || [];
    setJobs(jList);
    const sList = sRes.sessions || [];
    setAllSessions(sList);

    let activeJid = overrideJobId || selectedJobId;
    if (!activeJid && jList.length > 0) {
      const storedJid =
        typeof window !== "undefined" ? localStorage.getItem("cp_active_job_id") : null;
      const sel =
        jList.find((j: any) => j.id === storedJid) ||
        jList.find((j: any) => j.selected) ||
        jList[0];
      activeJid = sel.id;
      setSelectedJobId(activeJid);
    }
    if (activeJid) {
      applyJobScope(sList, activeJid);
    }
  };

  useEffect(() => {
    let urlJid: string | undefined;
    if (typeof window !== "undefined") {
      const jid = new URLSearchParams(window.location.search).get("job_id");
      if (jid) {
        urlJid = jid;
        setSelectedJobId(jid);
      }
    }
    loadData(urlJid);
  }, []);

  useEffect(() => {
    if (selectedJobId && allSessions.length > 0) {
      applyJobScope(allSessions, selectedJobId);
    }
    if (selectedJobId && typeof window !== "undefined") {
      localStorage.setItem("cp_active_job_id", selectedJobId);
    }
  }, [selectedJobId, allSessions]);

  const generatePrepKit = async () => {
    if (!selectedJobId) return;
    setLoading(true);
    try {
      const res = await apiFetch("/api/interview/prep-kit", {
        method: "POST",
        body: JSON.stringify({ job_id: selectedJobId }),
      });
      setActivePrep(res.session);
      if (section === "mock") setSection("technical");
      await loadData(selectedJobId);
      notifyWorkflowRefresh();
    } finally {
      setLoading(false);
    }
  };

  const startMock = async (mode: "mock_technical" | "mock_hr") => {
    if (!selectedJobId) return;
    setLoading(true);
    try {
      const res = await apiFetch("/api/interview/mock/start", {
        method: "POST",
        body: JSON.stringify({ job_id: selectedJobId, mode }),
      });
      setMockSession(res.session);
      setSection("mock");
      await loadData();
      notifyWorkflowRefresh();
    } finally {
      setLoading(false);
    }
  };

  const submitAnswer = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!mockSession || !answer.trim() || loading) return;
    setLoading(true);
    try {
      const res = await apiFetch("/api/interview/mock/answer", {
        method: "POST",
        body: JSON.stringify({ session_id: mockSession.id, answer }),
      });
      setMockSession(res.session);
      setAnswer("");
      await loadData();
      notifyWorkflowRefresh();
    } finally {
      setLoading(false);
    }
  };

  const kit = activePrep?.prep_kit || {};
  const activeMeta = PREP_SECTIONS.find((s) => s.id === section);

  return (
    <div className="space-y-6">
      <Card className="p-5 space-y-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Interview Coach</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Role-specific prep kits and 1-question-at-a-time mock interviews powered by Gemini &amp; your actual resume.
          </p>
        </div>

        <div className="flex flex-col md:flex-row gap-3">
          <select
            value={selectedJobId}
            onChange={(e) => setSelectedJobId(e.target.value)}
            className="flex-1 px-3 py-2.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-sm text-[#F5F5F5]"
          >
            {jobs.length === 0 ? (
              <option value="">Find jobs first to personalize interview prep</option>
            ) : (
              jobs.map((j) => (
                <option key={j.id} value={j.id}>
                  {j.title} @ {j.company} ({j.match_score}%)
                </option>
              ))
            )}
          </select>
          <SecondaryButton disabled={!selectedJobId || loading} onClick={generatePrepKit}>
            {loading ? <Loader2 className="w-3.5 h-3.5 animate-spin text-[#E8D27D]" /> : <BookOpen className="w-3.5 h-3.5 text-[#E8D27D]" />}
            <span>Generate Prep Kit</span>
          </SecondaryButton>
          <PrimaryButton disabled={!selectedJobId || loading} onClick={() => startMock("mock_technical")}>
            <Play className="w-3.5 h-3.5" />
            <span>Technical Mock</span>
          </PrimaryButton>
          <SecondaryButton disabled={!selectedJobId || loading} onClick={() => startMock("mock_hr")}>
            <MessageSquareCode className="w-3.5 h-3.5 text-[#E8D27D]" />
            <span>HR Mock</span>
          </SecondaryButton>
        </div>
      </Card>

      {/* Section Navigation */}
      <div className="flex flex-wrap gap-2">
        {PREP_SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            onClick={() => setSection(s.id)}
            className={`px-3 py-1.5 rounded-lg text-xs font-medium border cursor-pointer transition-colors ${
              section === s.id
                ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
                : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
            }`}
          >
            {s.label}
          </button>
        ))}
      </div>

      {/* Content */}
      {section === "mock" ? (
        <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
          <Card className="lg:col-span-2 p-5 space-y-4">
            {!mockSession ? (
              <div className="text-center py-12 text-[#71717A] text-sm">
                Click <strong className="text-[#F5F5F5]">Technical Mock</strong> or <strong className="text-[#F5F5F5]">HR Mock</strong> above to practice one question at a time.
              </div>
            ) : (
              <>
                <div className="flex items-center justify-between border-b border-[#292929] pb-3">
                  <div className="text-sm font-semibold text-[#F5F5F5]">
                    {mockSession.mode === "mock_hr" ? "HR & Behavioral Mock" : "Technical Mock Interview"}
                  </div>
                  <div className="inline-flex items-center gap-1.5 text-xs px-3 py-1 rounded-full bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30">
                    <Award className="w-3.5 h-3.5" />
                    <span>Avg Score: {mockSession.average_score || 0} / 10</span>
                  </div>
                </div>

                <div className="space-y-3.5 max-h-[420px] overflow-y-auto pr-1">
                  {(mockSession.messages || []).map((m: any, i: number) =>
                    m.role === "interviewer" ? (
                      <div key={i} className="p-4 rounded-xl bg-[#101010] border border-[#E8D27D]/25 text-sm text-[#F5F5F5]">
                        <div className="text-[11px] font-semibold text-[#E8D27D] mb-1">Interviewer</div>
                        {m.question}
                      </div>
                    ) : (
                      <div key={i} className="p-4 rounded-xl bg-[#191919] border border-[#292929] space-y-2 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-[#F5F5F5]">Your Answer</span>
                          <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] font-semibold">
                            {m.score} / 10
                          </span>
                        </div>
                        <p className="text-[#A1A1AA]">{m.answer}</p>
                        <div className="pt-2 border-t border-[#292929] space-y-1">
                          <div className="text-[#86B99A]"><strong>Strengths / Feedback:</strong> {m.feedback}</div>
                          {(m.mistakes || []).length > 0 && (
                            <div className="text-[#DDBB72]"><strong>Improvement Areas:</strong> {m.mistakes.join(" ")}</div>
                          )}
                          <div className="text-[#F5F5F5]"><strong>Suggested Answer:</strong> {m.suggested_answer}</div>
                        </div>
                      </div>
                    )
                  )}
                </div>

                <form onSubmit={submitAnswer} className="flex gap-2 pt-2 border-t border-[#292929]">
                  <textarea
                    rows={2}
                    value={answer}
                    onChange={(e) => setAnswer(e.target.value)}
                    placeholder="Type your answer to the current question..."
                    className="flex-1 px-3.5 py-2 rounded-xl bg-[#1B1B1B] border border-[#292929] text-sm text-[#F5F5F5]"
                  />
                  <PrimaryButton type="submit" disabled={loading || !answer.trim()}>
                    {loading ? <Loader2 className="w-4 h-4 animate-spin" /> : <Send className="w-4 h-4" />}
                    <span>Submit</span>
                  </PrimaryButton>
                </form>
              </>
            )}
          </Card>

          <Card className="p-4 space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-[#A1A1AA]">
              Previous Mock Performance ({pastMocks.length})
            </h3>
            {pastMocks.length === 0 ? (
              <p className="text-xs text-[#71717A]">Complete mock questions to track score improvement.</p>
            ) : (
              pastMocks.map((pm) => (
                <button
                  key={pm.id}
                  type="button"
                  onClick={() => setMockSession(pm)}
                  className={`w-full text-left p-3 rounded-xl border text-xs cursor-pointer ${
                    mockSession?.id === pm.id
                      ? "bg-[#28230F] border-[#E8D27D]/40"
                      : "bg-[#101010] border-[#292929]"
                  }`}
                >
                  <div className="flex justify-between font-medium text-[#F5F5F5]">
                    <span>{pm.mode === "mock_hr" ? "HR Mock" : "Technical Mock"}</span>
                    <span className="text-[#E8D27D]">{pm.average_score || 0}/10</span>
                  </div>
                  <div className="text-[11px] text-[#71717A] mt-1">
                    {(pm.created_at || "").slice(0, 10)}
                  </div>
                </button>
              ))
            )}
          </Card>
        </div>
      ) : !activePrep ? (
        <Card className="p-10 text-center text-[#A1A1AA] text-sm">
          Select a job above and click <strong className="text-[#F5F5F5]">Generate Prep Kit</strong> to view tailored questions and sample answers.
        </Card>
      ) : section === "company" ? (
        <div className="space-y-4">
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <Card className="p-5 space-y-2">
              <h2 className="text-sm font-semibold text-[#E8D27D]">Company Overview</h2>
              <p className="text-xs text-[#A1A1AA] leading-relaxed">{kit.company_overview}</p>
            </Card>
            <Card className="p-5 space-y-2">
              <h2 className="text-sm font-semibold text-[#E8D27D]">Role Expectations</h2>
              <p className="text-xs text-[#A1A1AA] leading-relaxed">{kit.role_explanation}</p>
            </Card>
          </div>
          {(kit.company_questions || []).length > 0 && (
            <Card className="p-5 space-y-3">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">Company Research Questions</h2>
              <div className="space-y-3">
                {kit.company_questions.map((q: any, i: number) => (
                  <div key={i} className="p-3.5 rounded-xl bg-[#101010] border border-[#292929] space-y-1.5 text-xs">
                    <div className="font-semibold text-[#E8D27D]">Q{i + 1}: {q.question}</div>
                    <div className="text-[#A1A1AA] leading-relaxed">
                      <strong className="text-[#86B99A]">Sample Answer:</strong> {q.sample_answer}
                    </div>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      ) : (
        <Card className="p-5 space-y-3">
          <h2 className="text-sm font-semibold text-[#F5F5F5]">{activeMeta?.label}</h2>
          <div className="space-y-3">
            {[
              ...(kit[activeMeta?.key || ""] || []),
              ...(section === "technical" ? kit.oop_questions || [] : []),
              ...(section === "projects" ? kit.scenario_questions || [] : []),
              ...(section === "hr" ? kit.behavioral_questions || [] : []),
            ].map((q: any, i: number) => (
              <div key={i} className="p-3.5 rounded-xl bg-[#101010] border border-[#292929] space-y-1.5 text-xs">
                <div className="font-semibold text-[#E8D27D]">Q{i + 1}: {q.question}</div>
                <div className="text-[#A1A1AA] leading-relaxed">
                  <strong className="text-[#86B99A]">Sample Answer:</strong> {q.sample_answer}
                </div>
              </div>
            ))}
          </div>
        </Card>
      )}
    </div>
  );
}
