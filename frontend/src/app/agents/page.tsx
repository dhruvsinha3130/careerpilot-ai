"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  ExternalLink,
  RefreshCw,
  X,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { Card, SecondaryButton, StatusPill } from "@/components/ui";
import AgentConstellation from "@/components/AgentConstellation";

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
    <div className="space-y-6 py-4 cp-msg-enter">
      {/* Header */}
      <Card className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-[#292929]">
        <div>
          <div className="text-[10px] font-semibold uppercase tracking-widest text-[#E8D27D]">
            Multi-Agent Neural Architecture
          </div>
          <h1 className="text-lg font-semibold text-[#F5F5F5] mt-0.5">AI Agent Control Center</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Live coordination telemetry across CareerPilot Master Orchestrator and your six specialized agents.
          </p>
        </div>
        <SecondaryButton onClick={loadStatus} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-[#E8D27D]" : ""}`} />
          <span>Refresh Live Status</span>
        </SecondaryButton>
      </Card>

      {/* Connected Interactive Agent Topology */}
      <AgentConstellation
        orchestrator={orch}
        agents={agents}
        workflow={workflow}
        onInspectAgent={setSelectedAgent}
      />

      {/* Agent Details Modal */}
      {selectedAgent && (
        <div className="fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] cp-surface-sheen cp-modal-enter rounded-2xl max-w-lg w-full p-6 space-y-4">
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
                href={selectedAgent.route || "/"}
                onClick={() => setSelectedAgent(null)}
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-lg text-xs font-semibold bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] transition-all active:scale-[0.98]"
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

