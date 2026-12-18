"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CheckCircle2, Loader2, ShieldAlert, ShieldCheck } from "lucide-react";
import { apiFetch, setAuthSession } from "@/lib/api";
import { initializeBackendConnection } from "@/lib/backendConnection";
import { getSupabaseBrowserClient } from "@/lib/supabaseClient";
import CareerPilotEmblem from "@/components/CareerPilotEmblem";
import ResendVerificationBox from "@/components/ResendVerificationBox";

type CallbackState = "verifying" | "verified" | "error";

export default function AuthCallbackPage() {
  const router = useRouter();
  const [state, setState] = useState<CallbackState>("verifying");
  const [message, setMessage] = useState("Verifying your email link...");
  const [emailHint, setEmailHint] = useState("");
  const handledRef = useRef(false);

  useEffect(() => {
    if (handledRef.current) return;
    handledRef.current = true;

    const runVerification = async () => {
      try {
        const searchParams = new URLSearchParams(window.location.search);
        const hashRaw = window.location.hash.startsWith("#") ? window.location.hash.slice(1) : "";
        const hashParams = new URLSearchParams(hashRaw);

        const errDesc =
          searchParams.get("error_description") ||
          hashParams.get("error_description") ||
          searchParams.get("error") ||
          hashParams.get("error");
        const errCode = searchParams.get("error_code") || hashParams.get("error_code") || "";

        const tokenHash = searchParams.get("token_hash") || "";
        const verifyType = searchParams.get("type") || hashParams.get("type") || "signup";
        const code = searchParams.get("code") || "";
        const accessToken = hashParams.get("access_token") || searchParams.get("access_token") || "";
        const refreshToken = hashParams.get("refresh_token") || searchParams.get("refresh_token") || "";
        const emailParam = searchParams.get("email") || "";
        if (emailParam) setEmailHint(emailParam);

        // Scrub tokens from address bar once parsed
        if (window.location.search || window.location.hash) {
          window.history.replaceState({}, document.title, "/auth/callback");
        }

        if (errDesc) {
          setState("error");
          if (errCode === "otp_expired" || /expired|invalid/i.test(errDesc)) {
            setMessage("This verification link has expired or was already used. Request a fresh link below.");
          } else {
            setMessage(errDesc);
          }
          return;
        }

        // Case 1: PKCE ?code= with Supabase JS SDK active in browser
        if (code) {
          const sb = getSupabaseBrowserClient();
          if (sb) {
            const { data, error } = await sb.auth.exchangeCodeForSession(code);
            if (!error && data?.session?.access_token) {
              const u = data.session.user;
              const sessionUser = {
                id: u.id,
                email: u.email || "",
                full_name: (u.user_metadata as any)?.full_name || "",
              };
              setAuthSession(data.session.access_token, sessionUser, {
                refresh_token: data.session.refresh_token,
                expires_in: data.session.expires_in,
                expires_at: data.session.expires_at,
              });
              // Ensure backend profile + preferences rows exist
              await apiFetch("/api/auth/verify", {
                method: "POST",
                retries: 0,
                body: JSON.stringify({
                  access_token: data.session.access_token,
                  refresh_token: data.session.refresh_token,
                }),
              }).catch(() => {});
              initializeBackendConnection({ force: true }).catch(() => {});
              setState("verified");
              setMessage("Email verified! Opening your CareerPilot AI workspace...");
              setTimeout(() => router.replace("/"), 1200);
              return;
            }
          }
        }

        // Case 2: Standard Supabase verification callback (#access_token=... or ?token_hash=...)
        if (!tokenHash && !accessToken && !code) {
          setState("error");
          setMessage("No verification token was found in this link. Please open the complete link from your email or request a new one below.");
          return;
        }

        const res = await apiFetch("/api/auth/verify", {
          method: "POST",
          retries: 0,
          timeoutMs: 30000,
          body: JSON.stringify({
            token_hash: tokenHash || undefined,
            type: verifyType || "signup",
            code: code || undefined,
            access_token: accessToken || undefined,
            refresh_token: refreshToken || undefined,
          }),
        });

        if (res.access_token && res.user) {
          setAuthSession(res.access_token, res.user, {
            refresh_token: res.refresh_token || refreshToken || undefined,
            expires_in: res.expires_in,
            expires_at: res.expires_at,
          });
          initializeBackendConnection({ force: true }).catch(() => {});
          setState("verified");
          setMessage("Email verified! Launching your CareerPilot AI workspace...");
          setTimeout(() => router.replace("/"), 1200);
          return;
        }

        setState("verified");
        setMessage("Your email is confirmed! Redirecting you to sign in...");
        setTimeout(() => router.replace("/login?verified=1"), 1500);
      } catch (err: any) {
        setState("error");
        setMessage(err?.message || "Verification link could not be completed. Request a new link below.");
      }
    };

    runVerification();
  }, [router]);

  return (
    <div className="min-h-screen bg-[#090909] cp-ambient-bg text-[#F5F5F5] flex flex-col justify-between p-6">
      <div className="flex items-center justify-between max-w-5xl w-full mx-auto">
        <div className="flex items-center gap-2.5">
          <CareerPilotEmblem size="xs" interactive={false} />
          <span className="text-sm font-semibold tracking-tight text-[#F5F5F5]">CareerPilot AI</span>
        </div>
      </div>

      <div className="w-full max-w-[420px] mx-auto my-auto py-8 cp-msg-enter">
        <div className="rounded-2xl bg-[#141414]/95 border border-[#292929] cp-surface-sheen p-6 sm:p-7 space-y-5">
          <div className="text-center space-y-3">
            <div className="flex justify-center">
              <CareerPilotEmblem size="md" active={state === "verifying"} />
            </div>
            <h1 className="text-xl font-semibold tracking-tight text-[#F5F5F5]">
              {state === "verifying"
                ? "Confirming your account"
                : state === "verified"
                ? "Email confirmed"
                : "Verification needs attention"}
            </h1>
          </div>

          {state === "verifying" && (
            <div className="p-4 rounded-xl bg-[#101010] border border-[#292929] flex items-center gap-3 text-sm text-[#A1A1AA]">
              <Loader2 className="w-4 h-4 text-[#E8D27D] animate-spin shrink-0" />
              <span>{message}</span>
            </div>
          )}

          {state === "verified" && (
            <div className="p-4 rounded-xl bg-[#121D16] border border-[#86B99A]/35 flex items-start gap-3 text-sm text-[#86B99A]">
              <CheckCircle2 className="w-5 h-5 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-medium text-[#F5F5F5]">Account verified</p>
                <p className="text-xs text-[#A1A1AA]">{message}</p>
              </div>
            </div>
          )}

          {state === "error" && (
            <div className="space-y-4">
              <div className="p-3.5 rounded-xl bg-[#261616] border border-[#492727] flex items-start gap-2.5 text-xs text-[#E28A8A] leading-relaxed">
                <ShieldAlert className="w-4 h-4 shrink-0 mt-0.5" />
                <span>{message}</span>
              </div>

              <ResendVerificationBox
                initialEmail={emailHint}
                allowEmailEdit
                headline="Need a new verification link?"
                description="Enter the email you registered with to request a fresh confirmation email (60s cooldown applies)."
              />
            </div>
          )}

          <div className="text-center pt-1">
            <Link
              href={state === "verified" ? "/login?verified=1" : "/login"}
              className="text-xs text-[#E8D27D] hover:underline font-medium"
            >
              Back to Sign in
            </Link>
          </div>
        </div>
      </div>

      <div className="flex items-center justify-center gap-2 text-[11px] text-[#71717A]">
        <ShieldCheck className="w-3.5 h-3.5 text-[#E8D27D]" />
        <span>Secure account verification · CareerPilot AI</span>
      </div>
    </div>
  );
}
