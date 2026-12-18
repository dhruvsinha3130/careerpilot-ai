"use client";

import React, { useState } from "react";

type EmblemSize = "xs" | "sm" | "md" | "lg";

const SIZE_MAP: Record<EmblemSize, { box: number; core: number; icon: number }> = {
  xs: { box: 28, core: 18, icon: 10 },
  sm: { box: 36, core: 22, icon: 12 },
  md: { box: 56, core: 32, icon: 16 },
  lg: { box: 84, core: 46, icon: 22 },
};

/**
 * Interactive 3D orbital gyroscope emblem in Obsidian & Champagne Yellow.
 * Uses GPU-accelerated CSS 3D transforms with subtle pointer tilt on larger hero sizes.
 */
export default function CareerPilotEmblem({
  size = "lg",
  active = false,
  interactive = true,
  className = "",
}: {
  size?: EmblemSize;
  active?: boolean;
  interactive?: boolean;
  className?: string;
}) {
  const [tilt, setTilt] = useState({ x: 0, y: 0 });
  const dims = SIZE_MAP[size];
  const allowTilt = interactive && (size === "md" || size === "lg");

  const handleMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!allowTilt) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const nx = (e.clientX - rect.left) / rect.width - 0.5;
    const ny = (e.clientY - rect.top) / rect.height - 0.5;
    setTilt({ x: Number((-ny * 14).toFixed(2)), y: Number((nx * 14).toFixed(2)) });
  };

  return (
    <div
      onMouseMove={handleMove}
      onMouseLeave={() => allowTilt && setTilt({ x: 0, y: 0 })}
      style={{
        width: dims.box,
        height: dims.box,
        perspective: "680px",
      }}
      className={`relative inline-flex items-center justify-center select-none shrink-0 ${className}`}
      aria-hidden="true"
    >
      {/* Subtle champagne ambient aura */}
      <div
        className={`absolute inset-0 rounded-full transition-opacity duration-300 ${
          active ? "opacity-100" : "opacity-65"
        }`}
        style={{
          background:
            "radial-gradient(circle, rgba(232,210,125,0.22) 0%, rgba(232,210,125,0.05) 52%, transparent 74%)",
        }}
      />

      {/* Interactive 3D gyroscope container */}
      <div
        style={{
          transformStyle: "preserve-3d",
          transform: `rotateX(${tilt.x}deg) rotateY(${tilt.y}deg)`,
          transition: "transform 180ms cubic-bezier(0.22, 1, 0.36, 1)",
        }}
        className="relative w-full h-full flex items-center justify-center"
      >
        {/* Outer 3D orbital champagne ring */}
        <div
          className={`absolute inset-[3%] rounded-full border border-[#E8D27D]/55 ${
            active ? "cp-orbit-fast" : "cp-orbit-outer"
          }`}
          style={{
            boxShadow: "0 0 12px rgba(232, 210, 125, 0.14)",
          }}
        >
          <span className="absolute -top-1 left-1/2 -translate-x-1/2 w-1.5 h-1.5 rounded-full bg-[#F0DFA0]" />
        </div>

        {/* Counter-tilted inner orbital ring */}
        <div
          className="absolute inset-[11%] rounded-full border border-dashed border-[#E8D27D]/35 cp-orbit-inner"
        />

        {/* Recessed obsidian 3D core with pilot compass mark */}
        <div
          style={{ width: dims.core, height: dims.core }}
          className={`relative rounded-xl bg-[#111111] border border-[#E8D27D]/50 flex items-center justify-center shadow-[inset_0_1px_1px_rgba(240,223,160,0.25),0_8px_18px_-8px_rgba(0,0,0,0.95)] ${
            size === "lg" || size === "md" ? "cp-core-float" : ""
          }`}
        >
          <svg
            width={dims.icon}
            height={dims.icon}
            viewBox="0 0 24 24"
            fill="none"
            className="text-[#E8D27D]"
          >
            <path
              d="M12 2.5L20.5 19.5L12 15.8L3.5 19.5L12 2.5Z"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinejoin="round"
              fill="rgba(232, 210, 125, 0.14)"
            />
            <circle cx="12" cy="11.5" r="1.4" fill="#F0DFA0" />
          </svg>
        </div>
      </div>
    </div>
  );
}
