"use client";

import React, { useState } from "react";
import Link from "next/link";
import { ArrowRight, Check, ChevronDown, ChevronUp, CircleDot } from "lucide-react";

export function WorkflowStepper({ workflow }: { workflow: any }) {
  const [expanded, setExpanded] = useState(false);

  if (!workflow || !workflow.steps) return null;

  const {
    steps,
    progress_percent = 0,
    completed_count = 0,
    total_steps = 10,
    current_step,
    next_recommended_action,
  } = workflow;

  return (
    <div className="bg-[#141414] border border-[#292929] rounded-xl px-4 py-3 mb-5 space-y-2.5">
      {/* Slim Top Row */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2.5">
        <div className="flex flex-wrap items-center gap-2.5 text-xs min-w-0">
          {current_step && (
            <span className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30 text-[11px] font-medium">
              <CircleDot className="w-3 h-3" />
              Step {current_step.step_number}/{total_steps}: {current_step.title}
            </span>
          )}
          <span className="text-[#A1A1AA] truncate">
            {next_recommended_action?.message || `${completed_count} of ${total_steps} completed`}
          </span>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => setExpanded((v) => !v)}
            className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-[11px] text-[#A1A1AA] hover:text-[#F5F5F5] bg-[#191919] border border-[#292929] cursor-pointer"
          >
            <span>{progress_percent}% Roadmap</span>
            {expanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
          </button>

          {next_recommended_action?.route && (
            <Link
              href={next_recommended_action.route}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] transition-colors"
            >
              <span>{next_recommended_action.cta}</span>
              <ArrowRight className="w-3.5 h-3.5" />
            </Link>
          )}
        </div>
      </div>

      {/* Slim Progress Bar */}
      <div className="w-full h-1 bg-[#0D0D0D] rounded-full overflow-hidden">
        <div
          className="h-full bg-[#E8D27D] transition-all duration-300"
          style={{ width: `${progress_percent}%` }}
        />
      </div>

      {/* Expandable 10-Step Pills */}
      {expanded && (
        <div className="flex flex-wrap gap-1.5 pt-1">
          {steps.map((st: any) => {
            const isDone = st.status === "completed";
            const isCurrent = st.status === "current";
            return (
              <Link
                key={st.id}
                href={st.route}
                title={`${st.step_number}. ${st.title} — ${st.summary}`}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-medium border transition-colors ${
                  isCurrent
                    ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/45"
                    : isDone
                    ? "bg-[#16221b] text-[#86B99A] border-[#2a3f32]"
                    : "bg-[#101010] text-[#71717A] border-[#292929] hover:text-[#A1A1AA]"
                }`}
              >
                {isDone ? (
                  <Check className="w-3 h-3 shrink-0" />
                ) : (
                  <span className="text-[10px] opacity-80">{st.step_number}.</span>
                )}
                <span>{st.title}</span>
              </Link>
            );
          })}
        </div>
      )}
    </div>
  );
}
