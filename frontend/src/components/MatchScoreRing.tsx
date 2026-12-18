"use client";

import React from "react";

/**
 * Compact animated SVG circular match score gauge for job cards.
 */
export default function MatchScoreRing({
  score,
  size = 42,
}: {
  score: number;
  size?: number;
}) {
  const clamped = Math.max(0, Math.min(100, Math.round(score || 0)));
  const strokeWidth = 3.2;
  const radius = (size - strokeWidth) / 2;
  const circumference = 2 * Math.PI * radius;
  const dashOffset = circumference - (clamped / 100) * circumference;

  const strokeColor =
    clamped >= 80
      ? "#E8D27D"
      : clamped >= 65
      ? "#86B99A"
      : clamped >= 45
      ? "#DDBB72"
      : "#71717A";

  return (
    <div
      style={{ width: size, height: size }}
      className="relative inline-flex items-center justify-center shrink-0"
      title={`Resume Match Score: ${clamped}%`}
    >
      <svg width={size} height={size} className="-rotate-90">
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="rgba(16, 16, 16, 0.9)"
          stroke="#292929"
          strokeWidth={strokeWidth}
        />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={strokeColor}
          strokeWidth={strokeWidth}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={dashOffset}
          style={{
            transition: "stroke-dashoffset 600ms cubic-bezier(0.22, 1, 0.36, 1), stroke 250ms ease",
          }}
        />
      </svg>
      <span
        style={{ color: clamped >= 45 ? strokeColor : "#A1A1AA" }}
        className="absolute text-[10px] font-semibold tracking-tight tabular-nums"
      >
        {clamped}%
      </span>
    </div>
  );
}
