"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Loader2, ShieldCheck } from "lucide-react";
import { apiFetch, setAuthSession } from "@/lib/api";
import { initializeBackendConnection } from "@/lib/backendConnection";
import CareerPilotEmblem from "@/components/CareerPilotEmblem";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  // Silently wake up backend container on mount without altering login UI chrome
  useEffect(() => {
    initializeBackendConnection().catch(() => {});
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setNotice("");
    setLoading(true);
    try {
      const endpoint = mode === "login" ? "/api/auth/login" : "/api/auth/register";
      const res = await apiFetch(endpoint, {
        method: "POST",
        timeoutMs: 45000,
        body: JSON.stringify({
          email,
          password,
          full_name: mode === "register" ? fullName : undefined,
        }),
      });
      if (res.requires_email_confirmation) {
        setNotice("Account created. Please confirm your email before signing in.");
        setMode("login");
        return;
      }
      if (res.access_token && res.user) {
        setAuthSession(res.access_token, res.user);
        // Automatically verify backend connection and initialize services right after login
        initializeBackendConnection({ force: true }).catch(() => {});
        router.push("/");
      }
    } catch (err: any) {
      setError(err.message || "Authentication failed.");
    } finally {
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
      <div className="w-full max-w-[388px] mx-auto my-auto py-8 cp-msg-enter">
        <div className="rounded-2xl bg-[#141414]/95 border border-[#292929] cp-surface-sheen p-6 sm:p-7 space-y-6">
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
              <span>{loading ? "Signing in..." : mode === "login" ? "Continue" : "Create account"}</span>
              {!loading && <ArrowRight className="w-4 h-4" />}
            </button>
          </form>

          <div className="text-center text-xs text-[#A1A1AA] pt-1">
            {mode === "login" ? (
              <>
                Don&apos;t have an account?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setMode("register");
                    setError("");
                  }}
                  className="text-[#E8D27D] hover:underline font-medium cursor-pointer"
                >
                  Sign up
                </button>
              </>
            ) : (
              <>
                Already have an account?{" "}
                <button
                  type="button"
                  onClick={() => {
                    setMode("login");
                    setError("");
                  }}
                  className="text-[#E8D27D] hover:underline font-medium cursor-pointer"
                >
                  Sign in
                </button>
              </>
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
