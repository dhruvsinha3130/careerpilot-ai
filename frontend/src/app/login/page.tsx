"use client";

import React, { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Bot, RefreshCw, ShieldCheck } from "lucide-react";
import { apiFetch, checkBackendHealth, setAuthSession } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [backendStatus, setBackendStatus] = useState<"checking" | "online" | "offline">("checking");
  const [dbMode, setDbMode] = useState("");

  const probeBackend = async () => {
    setBackendStatus("checking");
    const h = await checkBackendHealth();
    if (h.ok) {
      setBackendStatus("online");
      setDbMode(h.detail?.database_mode || "");
    } else {
      setBackendStatus("offline");
    }
  };

  useEffect(() => {
    probeBackend();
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
        body: JSON.stringify({
          email,
          password,
          full_name: mode === "register" ? fullName : undefined,
        }),
      });
      if (res.requires_email_confirmation) {
        setNotice("Account created. Please confirm your email via Supabase before signing in.");
        setMode("login");
        return;
      }
      if (res.access_token && res.user) {
        setAuthSession(res.access_token, res.user);
        router.push("/");
      }
    } catch (err: any) {
      setError(err.message || "Authentication failed.");
      if ((err.message || "").toLowerCase().includes("connect")) {
        setBackendStatus("offline");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#090909] text-[#F5F5F5] flex flex-col justify-between p-6">
      {/* Top minimal ChatGPT-like brand header */}
      <div className="flex items-center justify-between max-w-5xl w-full mx-auto">
        <div className="flex items-center gap-2.5">
          <div className="w-8 h-8 rounded-lg bg-[#28230F] border border-[#E8D27D]/40 flex items-center justify-center">
            <Bot className="w-4 h-4 text-[#E8D27D]" />
          </div>
          <span className="text-sm font-semibold tracking-tight text-[#F5F5F5]">
            CareerPilot AI
          </span>
        </div>

        <button
          type="button"
          onClick={probeBackend}
          className="inline-flex items-center gap-2 rounded-full border border-[#292929] bg-[#141414] px-3 py-1 text-[11px] text-[#A1A1AA] hover:border-[#E8D27D]/40 cursor-pointer"
          title="Recheck backend API connection"
        >
          <span
            className={`w-2 h-2 rounded-full ${
              backendStatus === "online"
                ? "bg-[#86B99A]"
                : backendStatus === "offline"
                  ? "bg-[#E28A8A]"
                  : "bg-[#E8D27D] animate-pulse"
            }`}
          />
          <span>
            {backendStatus === "online"
              ? `Connected${dbMode ? ` · ${dbMode}` : ""}`
              : backendStatus === "offline"
                ? "Backend offline · Retry"
                : "Connecting..."}
          </span>
          {backendStatus === "offline" && <RefreshCw className="w-3 h-3 text-[#E8D27D]" />}
        </button>
      </div>

      {/* Centered ChatGPT-inspired Auth Form */}
      <div className="w-full max-w-[360px] mx-auto my-auto py-10 space-y-6">
        <div className="text-center space-y-2">
          <h1 className="text-2xl font-semibold tracking-tight text-[#F5F5F5]">
            {mode === "login" ? "Welcome back" : "Create your account"}
          </h1>
          <p className="text-sm text-[#A1A1AA]">
            {mode === "login"
              ? "Sign in to continue your AI job search."
              : "Start your guided multi-agent career workspace."}
          </p>
        </div>

        {error && (
          <div className="p-3 rounded-xl bg-[#261616] border border-[#492727] text-[#E28A8A] text-xs leading-relaxed">
            {error}
          </div>
        )}
        {notice && (
          <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-[#E8D27D] text-xs leading-relaxed">
            {notice}
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-3.5">
          {mode === "register" && (
            <div>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="Full name"
                className="w-full px-4 py-3 rounded-xl bg-[#141414] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none"
              />
            </div>
          )}

          <div>
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="Email address"
              className="w-full px-4 py-3 rounded-xl bg-[#141414] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>

          <div>
            <input
              type="password"
              required
              minLength={6}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Password (min. 6 characters)"
              className="w-full px-4 py-3 rounded-xl bg-[#141414] border border-[#292929] text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>

          <button
            type="submit"
            disabled={loading}
            className="w-full py-3 px-4 rounded-xl bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] font-semibold text-sm flex items-center justify-center gap-2 transition-colors disabled:opacity-60 cursor-pointer"
          >
            <span>{loading ? "Please wait..." : mode === "login" ? "Continue" : "Create account"}</span>
            <ArrowRight className="w-4 h-4" />
          </button>
        </form>

        <div className="text-center text-xs text-[#A1A1AA]">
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

      {/* Subtle footer */}
      <div className="flex items-center justify-center gap-2 text-[11px] text-[#71717A]">
        <ShieldCheck className="w-3.5 h-3.5 text-[#E8D27D]" />
        <span>Human-approved outreach & applications · Protected Supabase session</span>
      </div>
    </div>
  );
}
