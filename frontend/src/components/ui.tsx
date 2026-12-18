"use client";

import React from "react";

export function Card({
  children,
  className = "",
}: {
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <div
      className={`bg-[#141414] border border-[#292929] rounded-xl cp-surface-sheen transition-colors duration-200 ${className}`}
    >
      {children}
    </div>
  );
}

export function PrimaryButton({
  children,
  className = "",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 px-4 py-2 rounded-lg text-xs font-semibold bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] shadow-[inset_0_1px_0_rgba(255,255,255,0.35),0_4px_14px_-6px_rgba(232,210,125,0.35)] transition-all duration-150 active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer ${className}`}
    >
      {children}
    </button>
  );
}

export function SecondaryButton({
  children,
  className = "",
  ...props
}: React.ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      {...props}
      className={`inline-flex items-center justify-center gap-2 px-3.5 py-2 rounded-lg text-xs font-medium bg-[#191919] hover:bg-[#222222] hover:border-[#E8D27D]/35 text-[#F5F5F5] border border-[#292929] transition-all duration-150 active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer ${className}`}
    >
      {children}
    </button>
  );
}

export function StatusPill({ status }: { status: string }) {
  const s = (status || "").toLowerCase();
  let cls = "bg-[#191919] text-[#A1A1AA] border-[#292929]";
  const isWorking = ["working", "running", "active"].some((k) => s.includes(k));
  if (["completed", "connected", "approved", "sent", "offer", "excellent match"].some((k) => s.includes(k))) {
    cls = "bg-[#16221b] text-[#86B99A] border-[#2a3f32]";
  } else if (isWorking) {
    cls = "bg-[#28230F] text-[#E8D27D] border-[#4b411c]";
  } else if (["awaiting", "pending", "warning", "protected", "drafted", "browser_only", "access restricted", "rate limited"].some((k) => s.includes(k))) {
    cls = "bg-[#241f12] text-[#DDBB72] border-[#463b1e]";
  } else if (["failed", "error", "rejected", "disconnected"].some((k) => s.includes(k))) {
    cls = "bg-[#261616] text-[#E28A8A] border-[#492727]";
  }

  return (
    <span className={`inline-flex items-center gap-1.5 text-[11px] font-medium px-2.5 py-0.5 rounded-full border ${cls}`}>
      <span className="relative flex h-1.5 w-1.5">
        {isWorking && (
          <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#E8D27D] opacity-75" />
        )}
        <span
          className={`relative inline-flex w-1.5 h-1.5 rounded-full ${
            cls.includes("#E8D27D")
              ? "bg-[#E8D27D]"
              : cls.includes("#86B99A")
              ? "bg-[#86B99A]"
              : cls.includes("#DDBB72")
              ? "bg-[#DDBB72]"
              : cls.includes("#E28A8A")
              ? "bg-[#E28A8A]"
              : "bg-[#71717A]"
          }`}
        />
      </span>
      <span>{status}</span>
    </span>
  );
}

export function SimpleMarkdown({ text }: { text: string }) {
  const lines = (text || "").split("\n");
  return (
    <div className="space-y-1.5 text-sm leading-relaxed text-[#F5F5F5]">
      {lines.map((line, idx) => {
        const trimmed = line.trim();
        if (!trimmed) return <div key={idx} className="h-1" />;

        // Render **bold** and `code` cleanly
        const renderInline = (str: string) => {
          const parts = str.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
          return parts.map((part, pIdx) => {
            if (part.startsWith("**") && part.endsWith("**")) {
              return (
                <strong key={pIdx} className="font-semibold text-[#F5F5F5]">
                  {part.slice(2, -2)}
                </strong>
              );
            }
            if (part.startsWith("`") && part.endsWith("`")) {
              return (
                <code
                  key={pIdx}
                  className="px-1.5 py-0.5 rounded bg-[#191919] border border-[#292929] text-[#E8D27D] text-xs"
                >
                  {part.slice(1, -1)}
                </code>
              );
            }
            return <React.Fragment key={pIdx}>{part}</React.Fragment>;
          });
        };

        if (trimmed.startsWith("- ") || trimmed.startsWith("* ")) {
          return (
            <div key={idx} className="flex items-start gap-2 pl-1">
              <span className="text-[#E8D27D] mt-1.5 text-[10px]">●</span>
              <span className="text-[#E4E4E7]">{renderInline(trimmed.slice(2))}</span>
            </div>
          );
        }
        return <p key={idx} className="text-[#E4E4E7]">{renderInline(line)}</p>;
      })}
    </div>
  );
}

