"use client";

import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, Clock, Loader2, Mail, RefreshCw } from "lucide-react";
import { ApiError, apiFetch } from "@/lib/api";

const COOLDOWN_PREFIX = "cp_verify_cooldown:";

export function getStoredCooldownRemaining(email: string): number {
  if (typeof window === "undefined") return 0;
  const key = `${COOLDOWN_PREFIX}${email.trim().toLowerCase()}`;
  const raw = localStorage.getItem(key);
  if (!raw) return 0;
  const untilMs = Number(raw);
  if (!Number.isFinite(untilMs)) return 0;
  const rem = Math.ceil((untilMs - Date.now()) / 1000);
  if (rem <= 0) {
    localStorage.removeItem(key);
    return 0;
  }
  return rem;
}

export function setStoredCooldown(email: string, seconds: number): void {
  if (typeof window === "undefined" || !email.trim() || seconds <= 0) return;
  const key = `${COOLDOWN_PREFIX}${email.trim().toLowerCase()}`;
  localStorage.setItem(key, String(Date.now() + seconds * 1000));
}

export function clearStoredCooldown(email: string): void {
  if (typeof window === "undefined" || !email.trim()) return;
  const key = `${COOLDOWN_PREFIX}${email.trim().toLowerCase()}`;
  localStorage.removeItem(key);
}

interface ResendVerificationBoxProps {
  initialEmail?: string;
  initialCooldownSeconds?: number;
  allowEmailEdit?: boolean;
  headline?: string;
  description?: string;
}

export default function ResendVerificationBox({
  initialEmail = "",
  initialCooldownSeconds = 0,
  allowEmailEdit = false,
  headline = "Verification email sent. Please check your inbox.",
  description = "Click the confirmation link in your email before signing in. If it doesn't arrive within a minute, check Spam or request a new link below.",
}: ResendVerificationBoxProps) {
  const [email, setEmail] = useState(initialEmail);
  const [cooldown, setCooldown] = useState<number>(() => {
    const stored = initialEmail ? getStoredCooldownRemaining(initialEmail) : 0;
    return initialCooldownSeconds > 0 ? Math.max(stored, initialCooldownSeconds) : stored;
  });
  const [sending, setSending] = useState(false);
  const [statusMsg, setStatusMsg] = useState("");
  const [errMsg, setErrMsg] = useState("");
  const inFlightRef = useRef(false);

  useEffect(() => {
    if (initialEmail) {
      setEmail(initialEmail);
      const stored = getStoredCooldownRemaining(initialEmail);
      setCooldown(initialCooldownSeconds > 0 ? Math.max(stored, initialCooldownSeconds) : stored);
    }
  }, [initialEmail, initialCooldownSeconds]);

  useEffect(() => {
    if (cooldown <= 0) return;
    const timer = setInterval(() => {
      setCooldown((prev) => (prev <= 1 ? 0 : prev - 1));
    }, 1000);
    return () => clearInterval(timer);
  }, [cooldown]);

  const handleResend = async () => {
    const cleanEmail = email.trim().toLowerCase();
    if (!cleanEmail || !cleanEmail.includes("@")) {
      setErrMsg("Please enter a valid email address first.");
      return;
    }
    const existingCd = Math.max(cooldown, getStoredCooldownRemaining(cleanEmail));
    if (existingCd > 0) {
      setCooldown(existingCd);
      setErrMsg(`Please wait ${existingCd}s before requesting another verification email.`);
      return;
    }
    if (inFlightRef.current) return;

    inFlightRef.current = true;
    setSending(true);
    setErrMsg("");
    setStatusMsg("");
    try {
      const res = await apiFetch("/api/auth/resend", {
        method: "POST",
        retries: 0,
        timeoutMs: 30000,
        body: JSON.stringify({ email: cleanEmail }),
      });
      const waitSec = Number(res.cooldown_seconds || 0);
      if (waitSec > 0) {
        setStoredCooldown(cleanEmail, waitSec);
        setCooldown(waitSec);
      }
      setStatusMsg(res.message || `Verification email sent to ${cleanEmail}.`);
    } catch (err: any) {
      const retryAfter = err instanceof ApiError && err.retryAfterSeconds ? err.retryAfterSeconds : 0;
      if (retryAfter > 0) {
        setStoredCooldown(cleanEmail, retryAfter);
        setCooldown(retryAfter);
      }
      setErrMsg(err?.message || "Could not resend verification email right now. Please try again later.");
    } finally {
      inFlightRef.current = false;
      setSending(false);
    }
  };

  return (
    <div className="p-3.5 rounded-xl bg-[#18160E] border border-[#E8D27D]/30 space-y-2.5 text-xs cp-toast-enter">
      <div className="flex items-start gap-2">
        <Mail className="w-4 h-4 text-[#E8D27D] shrink-0 mt-0.5" />
        <div className="space-y-1">
          <p className="font-medium text-[#F5F5F5]">{headline}</p>
          <p className="text-[#A1A1AA] leading-relaxed">{description}</p>
        </div>
      </div>

      {allowEmailEdit && (
        <input
          type="email"
          value={email}
          disabled={sending}
          onChange={(e) => {
            setEmail(e.target.value);
            setCooldown(getStoredCooldownRemaining(e.target.value));
          }}
          placeholder="Your registered email address"
          className="w-full px-3 py-2 rounded-lg bg-[#101010] border border-[#292929] text-xs text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none"
        />
      )}

      {statusMsg && (
        <div className="flex items-start gap-1.5 text-[#86B99A] leading-relaxed">
          <CheckCircle2 className="w-3.5 h-3.5 shrink-0 mt-0.5" />
          <span>{statusMsg}</span>
        </div>
      )}

      {errMsg && <p className="text-[#E28A8A] leading-relaxed">{errMsg}</p>}

      <button
        type="button"
        onClick={handleResend}
        disabled={sending || cooldown > 0}
        className="w-full py-2 px-3 rounded-lg bg-[#28230F] hover:bg-[#352E14] border border-[#E8D27D]/35 text-[#E8D27D] font-medium flex items-center justify-center gap-2 transition-colors disabled:opacity-55 disabled:cursor-not-allowed cursor-pointer"
      >
        {sending ? (
          <>
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            <span>Sending verification link...</span>
          </>
        ) : cooldown > 0 ? (
          <>
            <Clock className="w-3.5 h-3.5" />
            <span>Resend available in {cooldown}s</span>
          </>
        ) : (
          <>
            <RefreshCw className="w-3.5 h-3.5" />
            <span>Resend verification email</span>
          </>
        )}
      </button>
    </div>
  );
}
