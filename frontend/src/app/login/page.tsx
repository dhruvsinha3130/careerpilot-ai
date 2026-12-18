"use client";

import React, { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Loader2, ShieldCheck } from "lucide-react";
import { ApiError, apiFetch, setAuthSession } from "@/lib/api";
import { initializeBackendConnection } from "@/lib/backendConnection";
import CareerPilotEmblem from "@/components/CareerPilotEmblem";
import ResendVerificationBox, {
  getStoredCooldownRemaining,
  setStoredCooldown,
} from "@/components/ResendVerificationBox";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [pendingVerifyEmail, setPendingVerifyEmail] = useState("");
  const [pendingCooldown, setPendingCooldown] = useState(0);
  const submittingRef = useRef(false);

  // Silently wake up backend container and check redirect status notices
  useEffect(() => {
    initializeBackendConnection().catch(() => {});
    if (typeof window !== "undefined") {
      const sp = new URLSearchParams(window.location.search);
      if (sp.get("verified") === "1") {
        setNotice("Your email is confirmed! Sign in below to launch CareerPilot AI.");
        window.history.replaceState({}, document.title, "/login");
      } else if (sp.get("reason") === "session_expired") {
        setNotice("Your session expired. Please sign in again to continue.");
        window.history.replaceState({}, document.title, "/login");
      }
    }
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (submittingRef.current) return;

    const cleanEmail = email.trim().toLowerCase();
    if (mode === "register") {
      const rem = getStoredCooldownRemaining(cleanEmail);
      if (rem > 0) {
        setPendingVerifyEmail(cleanEmail);
        setPendingCooldown(rem);
        setError(`A verification email was recently sent to ${cleanEmail}. Please wait ${rem}s or use the verification box below.`);
        return;
      }
    }

    submittingRef.current = true;
    setError("");
    setNotice("");
    setLoading(true);
    try {
      const endpoint = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const res = await apiFetch(endpoint, {
        method: "POST",
        timeoutMs: 45000,
        retries: mode === "login" ? 1 : 0,
        body: JSON.stringify({
          email: cleanEmail,
          password,
          full_name: mode === "register" ? fullName : undefined,
        }),
      });

      if (res.requires_email_confirmation) {
        const cd = Number(res.cooldown_seconds || 60);
        if (cd > 0) setStoredCooldown(cleanEmail, cd);
        setPendingVerifyEmail(cleanEmail);
        setPendingCooldown(cd);
        setNotice(res.message || "Account created. Please confirm your email before signing in.");
        setMode("login");
        return;
      }

      if (res.access_token && res.user) {
        setAuthSession(res.access_token, res.user, {
          refresh_token: res.refresh_token,
          expires_in: res.expires_in,
          expires_at: res.expires_at,
        });
        // Automatically verify backend connection and initialize services right after login
        initializeBackendConnection({ force: true }).catch(() => {});
        router.push("/");
      }
    } catch (err: any) {
      if (err instanceof ApiError) {
        if (err.code === "email_not_confirmed" || err.status === 403) {
          setPendingVerifyEmail(cleanEmail);
          setPendingCooldown(getStoredCooldownRemaining(cleanEmail));
          setError(err.message);
          return;
        }
        if (
          err.code === "email_rate_limit_exceeded" ||
          err.code === "cooldown_active" ||
          err.status === 429
        ) {
          const waitSec = err.retryAfterSeconds || 60;
          setStoredCooldown(cleanEmail, waitSec);
          setPendingVerifyEmail(cleanEmail);
          setPendingCooldown(waitSec);
          setError(err.message);
          return;
        }
      }
      setError(err?.message || "Authentication failed.");
    } finally {
      submittingRef.current = false;
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#090909] cp-ambient-bg text-[#F5F5F5] flex flex-col justify-between p-6 transition-opacity duration-300">
      {/* Top minimal brand header */}
      <div className="flex items-center justify-between max-w-5xl w-full mx-auto">
        <div className="flex items-center gap-2.5">
          <CareerPilotEmblem size="xs" interactive={false} />
          <span className="text-sm font-semibold tracking-tight text-[#F5F5F5]">
            CareerPilot AI
          </span>
        </div>
      </div>

      {/* Centered Futuristic 3D Emblem & Obsidian Auth Card */}
      <div className="w-full max-w-[404px] mx-auto my-auto py-8 cp-msg-enter">
        <div className="rounded-2xl bg-[#141414]/95 border border-[#292929] cp-surface-sheen p-6 sm:p-7 space-y-5">
          <div className="text-center space-y-2.5">
            <div className="flex justify-center">
              <CareerPilotEmblem size="md" active={loading} />
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-[#F5F5F5]">
              {mode === "login" ? "Welcome back" : "Create your account"}
            </h1>
            <p className="text-xs text-[#A1A1AA]">
              {mode === "login"
                ? "Sign in to launch your autonomous AI career team."
                : "Start your guided multi-agent career workspace."}
            </p>
          </div>

          {error && (
            <div className="p-3 rounded-xl bg-[#261616] border border-[#492727] text-[#E28A8A] text-xs leading-relaxed cp-toast-enter">
              {error}
            </div>
          )}
          {notice && (
            <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-[#E8D27D] text-xs leading-relaxed cp-toast-enter">
              {notice}
            </div>
          )}

          {pendingVerifyEmail && (
            <ResendVerificationBox
              initialEmail={pendingVerifyEmail}
              initialCooldownSeconds={pendingCooldown}
              headline={`Verification pending for ${pendingVerifyEmail}`}
              description="Open the confirmation link sent to your inbox (check Spam/Promotions too). Once verified, sign in with your password below."
            />
          )}

          <form onSubmit={handleSubmit} className="space-y-3.5">
            {mode === "register" && (
              <div>
                <input
                  type="text"
                  required
                  disabled={loading}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Full name"
                  className="w-full px-4 py-3 rounded-xl bg-[#101010] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none disabled:opacity-60 transition-colors"
                />
              </div>
            )}

            <div>
              <input
                type="email"
                required
                disabled={loading}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="Email address"
                className="w-full px-4 py-3 rounded-xl bg-[#101010] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none disabled:opacity-60 transition-colors"
              />
            </div>

            <div>
              <input
                type="password"
                required
                disabled={loading}
                minLength={6}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Password (min. 6 characters)"
                className="w-full px-4 py-3 rounded-xl bg-[#101010] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none disabled:opacity-60 transition-colors"
              />
            </div>

            <button
              type="submit"
              disabled={loading}
              className="w-full py-3 px-4 rounded-xl bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] font-semibold text-sm flex items-center justify-center gap-2 shadow-[inset_0_1px_0_rgba(255,255,255,0.35),0_8px_20px_-8px_rgba(232,210,125,0.4)] transition-all duration-150 active:scale-[0.98] disabled:opacity-60 cursor-pointer"
            >
              {loading && <Loader2 className="w-4 h-4 animate-spin" />}
              <span>
                {loading
                  ? mode === "login"
                    ? "Signing in..."
                    : "Creating account..."
                  : mode === "login"
                  ? "Continue"
                  : "Create account"}
              </span>
              {!loading && <ArrowRight className="w-4 h-4" />}
            </button>
          </form>

          <div className="text-center text-xs text-[#A1A1AA] pt-1 space-y-1.5">
            {mode === "login" ? (
              <div>
                Don&apos;t have an account?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setMode("register");
                    setError("");
                    setNotice("");
                  }}
                  className="text-[#E8D27D] hover:underline font-medium cursor-pointer"
                >
                  Sign up
                </button>
              </div>
            ) : (
              <div>
                Already have an account?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setMode("login");
                    setError("");
                    setNotice("");
                  }}
                  className="text-[#E8D27D] hover:underline font-medium cursor-pointer"
                >
                  Sign in
                </button>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Subtle footer */}
      <div className="flex items-center justify-center gap-2 text-[11px] text-[#71717A]">
        <ShieldCheck className="w-3.5 h-3.5 text-[#E8D27D]" />
        <span>Human-approved outreach & applications · Protected session</span>
      </div>
    </div>
  );
}
