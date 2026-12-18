"use client";

import React from "react";
import Link from "next/link";
import {
  Briefcase,
  Building2,
  Cpu,
  ExternalLink,
  FileText,
  Mail,
  MessageSquareCode,
  Target,
} from "lucide-react";
import CareerPilotEmblem from "./CareerPilotEmblem";
import { Card, SecondaryButton, StatusPill } from "./ui";

export const AGENT_IDENTITY_META: Record<
  string,
  { icon: any; stage: string; tagline: string; accentBorder: string }
> = {
  orchestrator: {
    icon: Cpu,
    stage: "CORE",
    tagline: "Plans, delegates & tracks real-time progress",
    accentBorder: "border-[#E8D27D]/45",
  },
  job_hunter: {
    icon: Briefcase,
    stage: "01",
    tagline: "Multi-source India-first job discovery",
    accentBorder: "border-[#E8D27D]/30",
  },
  job_matcher: {
    icon: Target,
    stage: "02",
    tagline: "Two-stage eligibility & resume scoring",
    accentBorder: "border-[#86B99A]/30",
  },
  company_researcher: {
    icon: Building2,
    stage: "03",
    tagline: "Company intelligence, HR & referral graph",
    accentBorder: "border-[#DDBB72]/30",
  },
  resume_customizer: {
    icon: FileText,
    stage: "04",
    tagline: "Layout-preserving PDF/DOCX tailoring",
    accentBorder: "border-[#E8D27D]/30",
  },
  outreach_agent: {
    icon: Mail,
    stage: "05",
    tagline: "Cold emails, LinkedIn DMs & Gmail drafts",
    accentBorder: "border-[#86B99A]/30",
  },
  interview_coach: {
    icon: MessageSquareCode,
    stage: "06",
    tagline: "Role-specific prep & mock evaluation",
    accentBorder: "border-[#DDBB72]/30",
  },
};

function getAgentProgressPercent(agent: any): number {
  const st = (agent?.status || "").toLowerCase();
  if (st.includes("working") || st.includes("running") || st.includes("active")) return 65;
  if (st.includes("completed") || Number(agent?.output_count || 0) > 0) return 100;
  if (st.includes("awaiting") || st.includes("pending")) return 75;
  return 0;
}

/**
 * Interactive multi-agent architecture display for Master Orchestrator + 6 Specialized Agents.
 * Renders real statuses returned by /api/agents/status without inventing activity.
 */
export default function AgentConstellation({
  orchestrator,
  agents,
  workflow,
  liveWorkingLabel = "",
  onInspectAgent,
  compact = false,
}: {
  orchestrator: any;
  agents: any[];
  workflow?: any[];
  liveWorkingLabel?: string;
  onInspectAgent?: (ag: any) => void;
  compact?: boolean;
}) {
  const isOrchWorking =
    Boolean(liveWorkingLabel) ||
    ["working", "running", "active"].some((k) => (orchestrator?.status || "").toLowerCase().includes(k));

  return (
    <div className="space-y-4">
      {/* Master Orchestrator Command Node */}
      {orchestrator && (
        <Card className="p-4 sm:p-5 border-[#E8D27D]/35 bg-[#141414] cp-card-3d relative overflow-hidden">
          <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 relative z-10">
            <div className="flex items-start gap-3.5 min-w-0">
              <CareerPilotEmblem size={compact ? "sm" : "md"} active={isOrchWorking} />
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="px-1.5 py-0.5 rounded bg-[#28230F] border border-[#E8D27D]/30 text-[10px] font-semibold text-[#E8D27D] tracking-wider">
                    MASTER ORCHESTRATOR
                  </span>
                  <h2 className="text-sm sm:text-base font-semibold text-[#F5F5F5] truncate">
                    {orchestrator.name}
                  </h2>
                  <StatusPill status={liveWorkingLabel ? "Working" : orchestrator.status} />
                </div>
                <p className="text-xs text-[#A1A1AA] max-w-2xl">{orchestrator.description}</p>
                <div className="text-[11px] text-[#71717A] pt-0.5 flex flex-wrap gap-x-4 gap-y-1">
                  <span>
                    <strong className="text-[#A1A1AA]">Last Activity:</strong> {orchestrator.last_activity}
                  </span>
                  {(liveWorkingLabel || orchestrator.current_task) && (
                    <span className="text-[#E8D27D]">
                      <strong>Active Task:</strong> {liveWorkingLabel || orchestrator.current_task}
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex items-center gap-3 shrink-0">
              <div className="text-right px-3 py-1.5 rounded-lg bg-[#101010] border border-[#292929]">
                <div className="text-base font-semibold text-[#E8D27D] tabular-nums">
                  {orchestrator.output_count}
                </div>
                <div className="text-[10px] text-[#71717A]">{orchestrator.output_label}</div>
              </div>
              {onInspectAgent && (
                <SecondaryButton onClick={() => onInspectAgent(orchestrator)}>
                  Details
                </SecondaryButton>
              )}
            </div>
          </div>
        </Card>
      )}

      {/* Connected Signal Topology Bridge */}
      <div className="hidden lg:flex items-center justify-center h-6 -my-2 pointer-events-none" aria-hidden="true">
        <svg viewBox="0 0 900 32" className="w-full h-full">
          <line x1="450" y1="0" x2="450" y2="14" stroke="#E8D27D" strokeOpacity="0.45" strokeWidth="1.5" />
          <line x1="75" y1="14" x2="825" y2="14" stroke="#292929" strokeWidth="1.5" />
          <line
            x1="75"
            y1="14"
            x2="825"
            y2="14"
            stroke="#E8D27D"
            strokeOpacity={isOrchWorking ? "0.65" : "0.22"}
            strokeWidth="1.5"
            className={isOrchWorking ? "cp-signal-flow" : ""}
          />
          {[75, 225, 375, 525, 675, 825].map((x) => (
            <g key={x}>
              <line x1={x} y1="14" x2={x} y2="32" stroke="#E8D27D" strokeOpacity="0.35" strokeWidth="1.5" />
              <circle cx={x} cy="14" r="2.5" fill="#E8D27D" fillOpacity="0.7" />
            </g>
          ))}
        </svg>
      </div>

      {/* 6 Specialized Agents Grid */}
      <div className={`grid grid-cols-1 sm:grid-cols-2 ${compact ? "lg:grid-cols-3" : "lg:grid-cols-3"} gap-3.5`}>
        {agents.map((ag: any) => {
          const meta = AGENT_IDENTITY_META[ag.key] || {
            icon: Cpu,
            stage: "AI",
            tagline: "",
            accentBorder: "border-[#292929]",
          };
          const Icon = meta.icon;
          const isMatchedLive =
            Boolean(liveWorkingLabel) &&
            (ag.name.toLowerCase().includes(liveWorkingLabel.toLowerCase()) ||
              liveWorkingLabel.toLowerCase().includes(ag.key.replace("_", " ")));
          const effectiveStatus = isMatchedLive ? "Working" : ag.status;
          const isHighlighted =
            effectiveStatus === "Working" || effectiveStatus === "Awaiting User Approval";
          const pct = isMatchedLive ? 60 : getAgentProgressPercent(ag);

          return (
            <Card
              key={ag.key}
              className={`p-4 flex flex-col justify-between space-y-3 cp-card-3d ${
                isHighlighted ? "border-[#E8D27D]/45 bg-[#161511]" : ""
              }`}
            >
              <div className="space-y-2.5">
                <div className="flex items-start justify-between gap-2">
                  <div className="flex items-center gap-2.5">
                    <div
                      className={`w-9 h-9 rounded-xl bg-[#191919] border ${
                        isHighlighted ? "border-[#E8D27D]/50 bg-[#28230F]/60" : meta.accentBorder
                      } flex items-center justify-center shadow-[inset_0_1px_0_rgba(240,223,160,0.08)]`}
                    >
                      <Icon className={`w-4 h-4 ${isHighlighted ? "text-[#E8D27D]" : "text-[#A1A1AA]"}`} />
                    </div>
                    <span className="text-[10px] font-semibold tracking-wider text-[#71717A]">
                      AGENT {meta.stage}
                    </span>
                  </div>
                  <StatusPill status={effectiveStatus} />
                </div>

                <div>
                  <h3 className="text-sm font-semibold text-[#F5F5F5]">{ag.name}</h3>
                  {!compact && (
                    <p className="text-xs text-[#A1A1AA] mt-1 leading-relaxed">{ag.description}</p>
                  )}
                  {compact && meta.tagline && (
                    <p className="text-[11px] text-[#71717A] mt-0.5">{meta.tagline}</p>
                  )}
                </div>

                {/* Real Operational Status Box + Progress Bar */}
                <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] space-y-1.5 text-[11px]">
                  {(isMatchedLive || ag.current_task) && (
                    <div className="text-[#E8D27D] truncate">
                      <strong>Task:</strong> {isMatchedLive ? liveWorkingLabel : ag.current_task}
                    </div>
                  )}
                  <div className="text-[#A1A1AA] line-clamp-2">
                    <strong className="text-[#71717A]">Recent:</strong> {ag.last_activity}
                  </div>
                  <div className="h-1 w-full rounded-full bg-[#1C1C1C] overflow-hidden">
                    <div
                      style={{ width: `${pct}%` }}
                      className={`h-full rounded-full transition-all duration-500 ${
                        isHighlighted
                          ? "bg-[#E8D27D]"
                          : pct === 100
                          ? "bg-[#86B99A]"
                          : "bg-[#3F3F46]"
                      }`}
                    />
                  </div>
                </div>
              </div>

              <div className="flex items-center justify-between pt-2.5 border-t border-[#292929]">
                <div className="text-xs">
                  <span className="font-semibold text-[#F5F5F5] tabular-nums">{ag.output_count}</span>{" "}
                  <span className="text-[#71717A]">{ag.output_label}</span>
                </div>
                <div className="flex items-center gap-1.5">
                  {onInspectAgent && (
                    <SecondaryButton
                      onClick={() => onInspectAgent(ag)}
                      className="!px-2.5 !py-1 !text-[11px]"
                    >
                      Details
                    </SecondaryButton>
                  )}
                  {ag.route && (
                    <Link
                      href={ag.route}
                      className="p-1.5 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] hover:border-[#E8D27D]/35 text-[#E8D27D] transition-colors"
                      title={`Open ${ag.name}`}
                    >
                      <ExternalLink className="w-3.5 h-3.5" />
                    </Link>
                  )}
                </div>
              </div>
            </Card>
          );
        })}
      </div>

      {/* Connected End-to-End Orchestration Pipeline */}
      {workflow && workflow.length > 0 && (
        <Card className="p-4 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-[#E8D27D]">
                Connected Pipeline Flow
              </h3>
              <p className="text-[11px] text-[#71717A]">
                Each stage transitions cleanly upon real completion or user approval.
              </p>
            </div>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-2">
            {workflow.map((node: any, idx: number) => {
              const activeNode = (node.status || "").toLowerCase().includes("working") || (node.status || "").toLowerCase().includes("awaiting");
              return (
                <div
                  key={node.id}
                  className={`relative flex flex-col justify-between p-3 rounded-xl bg-[#101010] border transition-colors space-y-2 ${
                    activeNode ? "border-[#E8D27D]/45" : "border-[#292929]"
                  }`}
                >
                  <div className="flex items-center justify-between gap-1 text-[10px] text-[#71717A]">
                    <span>STEP 0{idx + 1}</span>
                    {idx < workflow.length - 1 && <span className="text-[#E8D27D]/50">→</span>}
                  </div>
                  <div className="text-xs font-semibold text-[#F5F5F5] leading-snug">
                    {node.label}
                  </div>
                  <div>
                    <StatusPill status={node.status} />
                  </div>
                </div>
              );
            })}
          </div>
        </Card>
      )}
    </div>
  );
}
