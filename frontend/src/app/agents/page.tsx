"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowDown,
  ArrowRight,
  Bot,
  Briefcase,
  Building2,
  Cpu,
  ExternalLink,
  FileText,
  Mail,
  MessageSquareCode,
  RefreshCw,
  Target,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { Card, SecondaryButton, StatusPill } from "@/components/ui";

const AGENT_ICONS: Record<string, any> = {
  orchestrator: Cpu,
  job_hunter: Briefcase,
  job_matcher: Target,
  company_researcher: Building2,
  resume_customizer: FileText,
  outreach_agent: Mail,
  interview_coach: MessageSquareCode,
};

export default function AgentCenterPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [selectedAgent, setSelectedAgent] = useState<any>(null);

  const loadStatus = async () => {
    setLoading(true);
    try {
      const res = await apiFetch("/api/agents/status");
      setData(res);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadStatus();
  }, []);

  const orch = data?.orchestrator;
  const agents = data?.agents || [];
  const workflow = data?.workflow || [];
  const activities = data?.recent_activities || [];

  const getAgentHistory = (agentName: string) => {
    const map: Record<string, string[]> = {
      "CareerPilot Master Orchestrator": ["CareerPilot"],
      "Job Hunter": ["Job Hunter"],
      "Job Matcher": ["Job Matcher"],
      "Company & Referral Researcher": ["Company Researcher"],
      "Resume Customizer": ["Resume Studio"],
      "Email & LinkedIn Outreach Agent": ["Outreach Agent"],
      "Interview Coach": ["Interview Coach"],
    };
    const aliases = map[agentName] || [agentName];
    return activities.filter((a: any) => aliases.includes(a.agent_name));
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">AI Agent Control Center</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Real-time coordination status across the Master Orchestrator and six specialized agents.
          </p>
        </div>
        <SecondaryButton onClick={loadStatus} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-[#E8D27D]" : ""}`} />
          <span>Refresh Live Status</span>
        </SecondaryButton>
      </Card>

      {/* Master Orchestrator Card */}
      {orch && (
        <Card className="p-5 border-[#E8D27D]/30 bg-[#141414]">
          <div className="flex flex-col md:flex-row md:items-start justify-between gap-4">
            <div className="flex items-start gap-3.5">
              <div className="w-10 h-10 rounded-xl bg-[#28230F] border border-[#E8D27D]/40 flex items-center justify-center shrink-0">
                <Bot className="w-5 h-5 text-[#E8D27D]" />
              </div>
              <div className="space-y-1">
                <div className="flex flex-wrap items-center gap-2.5">
                  <h2 className="text-base font-semibold text-[#F5F5F5]">{orch.name}</h2>
                  <StatusPill status={orch.status} />
                </div>
                <p className="text-xs text-[#A1A1AA] max-w-2xl">{orch.description}</p>
                <div className="text-xs text-[#71717A] pt-1 flex flex-wrap gap-x-4 gap-y-1">
                  <span>
                    <strong className="text-[#A1A1AA]">Last Activity:</strong> {orch.last_activity}
                  </span>
                  {orch.current_task && (
                    <span className="text-[#E8D27D]">
                      <strong>Current Task:</strong> {orch.current_task}
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-3 shrink-0">
              <div className="text-right">
                <div className="text-lg font-semibold text-[#E8D27D]">{orch.output_count}</div>
                <div className="text-[11px] text-[#71717A]">{orch.output_label}</div>
              </div>
              <SecondaryButton onClick={() => setSelectedAgent(orch)}>
                View Details
              </SecondaryButton>
            </div>
          </div>
        </Card>
      )}

      {/* 6 Specialized Agents Grid */}
      <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
        {agents.map((ag: any) => {
          const Icon = AGENT_ICONS[ag.key] || Cpu;
          const isHighlighted = ag.status === "Working" || ag.status === "Awaiting User Approval";
          return (
            <Card
              key={ag.key}
              className={`p-5 flex flex-col justify-between space-y-4 ${
                isHighlighted ? "border-[#E8D27D]/35" : ""
              }`}
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="w-9 h-9 rounded-lg bg-[#191919] border border-[#292929] flex items-center justify-center">
                    <Icon className={`w-4 h-4 ${isHighlighted ? "text-[#E8D27D]" : "text-[#A1A1AA]"}`} />
                  </div>
                  <StatusPill status={ag.status} />
                </div>

                <div>
                  <h3 className="text-sm font-semibold text-[#F5F5F5]">{ag.name}</h3>
                  <p className="text-xs text-[#A1A1AA] mt-1 leading-relaxed">{ag.description}</p>
                </div>

                <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] space-y-1 text-[11px]">
                  {ag.current_task && (
                    <div className="text-[#E8D27D] truncate">
                      <strong>Task:</strong> {ag.current_task}
                    </div>
                  )}
                  <div className="text-[#A1A1AA] line-clamp-2">
                    <strong className="text-[#71717A]">Last:</strong> {ag.last_activity}
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between pt-3 border-t border-[#292929]">
                <div className="text-xs">
                  <span className="font-semibold text-[#F5F5F5]">{ag.output_count}</span>{" "}
                  <span className="text-[#71717A]">{ag.output_label}</span>
                </div>
                <div className="flex items-center gap-2">
                  <SecondaryButton
                    onClick={() => setSelectedAgent(ag)}
                    className="!px-2.5 !py-1 !text-[11px]"
                  >
                    View Details
                  </SecondaryButton>
                  <Link
                    href={ag.route}
                    className="p-1.5 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] text-[#E8D27D]"
                    title={`Open ${ag.name}`}
                  >
                    <ExternalLink className="w-3.5 h-3.5" />
                  </Link>
                </div>
              </div>
            </Card>
          );
        })}
      </div>

      {/* Visual Agent Workflow */}
      <Card className="p-5 space-y-4">
        <div>
          <h2 className="text-sm font-semibold text-[#F5F5F5]">Visual Agent Workflow</h2>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Live orchestration pipeline — conditional stages wait for your selection or approval before running.
          </p>
        </div>

        <div className="flex flex-col gap-2">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2.5">
            {workflow.map((node: any, idx: number) => (
              <div
                key={node.id}
                className="relative flex flex-col justify-between p-3 rounded-xl bg-[#101010] border border-[#292929] space-y-2"
              >
                <div className="flex items-center justify-between gap-1 text-[10px] text-[#71717A]">
                  <span>STEP {idx + 1}</span>
                  {idx < workflow.length - 1 && (
                    <ArrowRight className="hidden lg:block w-3 h-3 text-[#71717A]" />
                  )}
                  {idx < workflow.length - 1 && (
                    <ArrowDown className="lg:hidden w-3 h-3 text-[#71717A]" />
                  )}
                </div>
                <div className="text-xs font-semibold text-[#F5F5F5] leading-snug">
                  {node.label}
                </div>
                <div>
                  <StatusPill status={node.status} />
                </div>
              </div>
            ))}
          </div>
        </div>
      </Card>

      {/* Agent Details Modal */}
      {selectedAgent && (
        <div className="fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] rounded-2xl max-w-lg w-full p-6 space-y-4">
            <div className="flex items-start justify-between gap-3">
              <div>
                <h3 className="text-base font-semibold text-[#F5F5F5]">{selectedAgent.name}</h3>
                <p className="text-xs text-[#A1A1AA] mt-0.5">{selectedAgent.description}</p>
              </div>
              <button
                type="button"
                onClick={() => setSelectedAgent(null)}
                className="text-[#71717A] hover:text-[#F5F5F5] cursor-pointer"
              >
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="flex items-center justify-between p-3 rounded-xl bg-[#101010] border border-[#292929] text-xs">
              <span className="text-[#A1A1AA]">
                Output: <strong className="text-[#F5F5F5]">{selectedAgent.output_count}</strong> {selectedAgent.output_label}
              </span>
              <StatusPill status={selectedAgent.status} />
            </div>

            <div className="space-y-2 max-h-60 overflow-y-auto">
              <div className="text-xs font-medium text-[#A1A1AA]">Recent Backend Executions</div>
              {getAgentHistory(selectedAgent.name).length === 0 ? (
                <div className="text-xs text-[#71717A] py-3">No execution records yet.</div>
              ) : (
                getAgentHistory(selectedAgent.name).map((act: any) => (
                  <div
                    key={act.id}
                    className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] text-xs space-y-1"
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[#E8D27D] font-medium">{act.status}</span>
                      <span className="text-[11px] text-[#71717A]">
                        {(act.completed_at || act.started_at || "").slice(0, 16).replace("T", " ")}
                      </span>
                    </div>
                    <div className="text-[#F5F5F5]">{act.summary || act.command}</div>
                  </div>
                ))
              )}
            </div>

            <div className="flex justify-end gap-2 pt-2 border-t border-[#292929]">
              <SecondaryButton onClick={() => setSelectedAgent(null)}>Close</SecondaryButton>
              <Link
                href={selectedAgent.route}
                onClick={() => setSelectedAgent(null)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909]"
              >
                <span>Open Workspace</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </Link>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

