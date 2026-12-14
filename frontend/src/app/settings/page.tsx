"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle,
  Bell,
  Briefcase,
  CheckCircle2,
  Database,
  ExternalLink,
  KeyRound,
  Loader2,
  Mail,
  Play,
  Radio,
  RefreshCw,
  Save,
  ShieldCheck,
  Trash2,
  User,
} from "lucide-react";
import { apiFetch } from "@/lib/api";
import { Card, PrimaryButton, SecondaryButton, StatusPill } from "@/components/ui";

export default function SettingsPage() {
  const [activeTab, setActiveTab] = useState<"ai" | "db" | "gmail" | "sources" | "notifications" | "profile">("ai");
  const [status, setStatus] = useState<any>(null);
  const [profile, setProfile] = useState<any>({});
  const [prefs, setPrefs] = useState<any>({});
  const [jobSources, setJobSources] = useState<any[]>([]);
  const [lastSearch, setLastSearch] = useState<any>(null);
  const [checkingSources, setCheckingSources] = useState(false);

  const [gmailLabels, setGmailLabels] = useState<any[]>([]);
  const [syncingAlerts, setSyncingAlerts] = useState(false);
  const [alertSyncResult, setAlertSyncResult] = useState<any>(null);

  const [notifPrefs, setNotifPrefs] = useState<any>({
    notify_mode: "high_match",
    high_match_threshold: 70,
    in_app_enabled: true,
    browser_enabled: true,
    email_enabled: false,
    telegram_enabled: false,
    telegram_chat_id: "",
    gmail_alert_label: "INBOX",
  });
  const [telegramToken, setTelegramToken] = useState("");
  const [monitors, setMonitors] = useState<any[]>([]);
  const [busyMonitorId, setBusyMonitorId] = useState("");
  const [browserPerm, setBrowserPerm] = useState<string>("default");

  const [geminiKey, setGeminiKey] = useState("");
  const [geminiModel, setGeminiModel] = useState("");
  const [availableGeminiModels, setAvailableGeminiModels] = useState<any[]>([]);
  const [groqKey, setGroqKey] = useState("");
  const [groqModel, setGroqModel] = useState("llama-3.3-70b-versatile");
  const [googleId, setGoogleId] = useState("");
  const [googleSecret, setGoogleSecret] = useState("");
  const [linkedinId, setLinkedinId] = useState("");
  const [linkedinSecret, setLinkedinSecret] = useState("");
  const [linkedinStatus, setLinkedinStatus] = useState<any>(null);
  const [savedSearchUrlsText, setSavedSearchUrlsText] = useState("");

  const [testResults, setTestResults] = useState<Record<string, any>>({});
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");

  const loadAll = async () => {
    const [sRes, pRes, jRes, nRes, mRes, liRes] = await Promise.all([
      apiFetch("/api/settings"),
      apiFetch("/api/profile"),
      apiFetch("/api/jobs"),
      apiFetch("/api/notifications/preferences").catch(() => ({ preferences: null })),
      apiFetch("/api/monitors").catch(() => ({ monitors: [] })),
      apiFetch("/api/integrations/linkedin").catch(() => ({ linkedin: null })),
    ]);
    setStatus(sRes);
    setLinkedinStatus(liRes?.linkedin || null);
    setSavedSearchUrlsText(((liRes?.linkedin?.saved_search_urls) || []).join("\n"));
    setProfile(pRes.profile || {});
    setPrefs(pRes.preferences || {});
    if (jRes.saved_searches?.length) setLastSearch(jRes.saved_searches[0]);
    if (sRes.gemini?.model) setGeminiModel(sRes.gemini.model);
    if (sRes.groq?.model) setGroqModel(sRes.groq.model);
    if (nRes?.preferences) setNotifPrefs(nRes.preferences);
    setMonitors(mRes?.monitors || []);
    if (typeof window !== "undefined" && "Notification" in window) {
      setBrowserPerm(Notification.permission);
    }
    if (sRes?.gmail?.connected) {
      apiFetch("/api/gmail/labels")
        .then((r) => setGmailLabels(r.labels || []))
        .catch(() => setGmailLabels([]));
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMsg("");
    try {
      const res = await apiFetch("/api/settings", {
        method: "PUT",
        body: JSON.stringify({
          gemini_api_key: geminiKey || undefined,
          gemini_model: geminiModel || undefined,
          groq_api_key: groqKey || undefined,
          groq_model: groqModel || undefined,
          google_client_id: googleId || undefined,
          google_client_secret: googleSecret || undefined,
        }),
      });
      setStatus(res);
      setGeminiKey("");
      setGroqKey("");
      setGoogleSecret("");
      setMsg("Saved securely on server. Secret keys are never exposed in browser code.");
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setSaving(false);
    }
  };

  const runTest = async (provider: "gemini" | "groq" | "supabase" | "gmail") => {
    const res = await apiFetch(`/api/settings/test-${provider}`, { method: "POST" });
    setTestResults((prev) => ({ ...prev, [provider]: res }));
    if (provider === "gemini" && res.ok && res.available_models) {
      setAvailableGeminiModels(res.available_models);
      if (!geminiModel && res.selected_model) setGeminiModel(res.selected_model);
    }
  };

  const handleDisconnect = async (provider: "gemini" | "groq" | "gmail") => {
    const res = await apiFetch("/api/settings/disconnect", {
      method: "POST",
      body: JSON.stringify({ provider }),
    });
    setStatus(res);
    setTestResults((prev) => ({ ...prev, [provider]: undefined }));
    setMsg(`Disconnected ${provider}.`);
  };

  const connectGmail = async () => {
    try {
      const res = await apiFetch("/api/gmail/auth-url");
      if (res.url) window.location.href = res.url;
    } catch (err: any) {
      setMsg(err.message);
    }
  };

  const checkSources = async () => {
    setCheckingSources(true);
    try {
      const res = await apiFetch("/api/integrations/sources");
      setJobSources(res.sources || []);
      if (res.linkedin_connectivity) setLinkedinStatus(res.linkedin_connectivity);
    } finally {
      setCheckingSources(false);
    }
  };

  const connectLinkedIn = async () => {
    setMsg("");
    try {
      if (linkedinId || linkedinSecret) {
        await apiFetch("/api/linkedin/config", {
          method: "PUT",
          body: JSON.stringify({ client_id: linkedinId, client_secret: linkedinSecret }),
        });
      }
      const res = await apiFetch("/api/linkedin/auth-url");
      if (res.url) window.location.href = res.url;
    } catch (err: any) {
      setMsg(err.message);
    }
  };

  const testLinkedIn = async () => {
    const res = await apiFetch("/api/linkedin/test", { method: "POST" });
    setTestResults((prev) => ({ ...prev, linkedin: res }));
  };

  const disconnectLinkedIn = async () => {
    const res = await apiFetch("/api/linkedin/disconnect", { method: "POST" });
    setLinkedinStatus(res.linkedin);
    setMsg("Disconnected LinkedIn OAuth session.");
  };

  const saveLinkedInUrls = async () => {
    setMsg("");
    try {
      const urls = savedSearchUrlsText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean);
      const res = await apiFetch("/api/linkedin/saved-searches", {
        method: "PUT",
        body: JSON.stringify({ urls }),
      });
      setLinkedinStatus(res.linkedin);
      setMsg(`Saved ${urls.length} public/RSS saved search URL(s) for monitoring.`);
    } catch (err: any) {
      setMsg(err.message);
    }
  };

  const syncGmailAlertsNow = async () => {
    setSyncingAlerts(true);
    setAlertSyncResult(null);
    setMsg("");
    try {
      const res = await apiFetch("/api/alerts/ingest-gmail", {
        method: "POST",
        body: JSON.stringify({ label_id: notifPrefs.gmail_alert_label || undefined, max_emails: 12 }),
      });
      setAlertSyncResult(res);
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setSyncingAlerts(false);
    }
  };

  const saveNotifSettings = async () => {
    setSaving(true);
    setMsg("");
    try {
      const res = await apiFetch("/api/notifications/preferences", {
        method: "PUT",
        body: JSON.stringify({
          ...notifPrefs,
          telegram_bot_token: telegramToken || undefined,
        }),
      });
      setNotifPrefs(res.preferences);
      setTelegramToken("");
      setMsg("Saved notification & job alert settings.");
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setSaving(false);
    }
  };

  const requestBrowserPerm = async () => {
    if (typeof window === "undefined" || !("Notification" in window)) return;
    const res = await Notification.requestPermission();
    setBrowserPerm(res);
  };

  const runMonitorNow = async (id: string) => {
    setBusyMonitorId(id);
    setMsg("");
    try {
      const res = await apiFetch(`/api/monitors/${id}/run`, { method: "POST" });
      await loadAll();
      setMsg(`Monitor completed: ${res.new_jobs_count} new job(s) found, ${res.auto_prepared_ids?.length || 0} auto-prepared.`);
    } catch (err: any) {
      setMsg(err.message);
    } finally {
      setBusyMonitorId("");
    }
  };

  const toggleMonitor = async (m: any) => {
    await apiFetch(`/api/monitors/${m.id}`, {
      method: "PUT",
      body: JSON.stringify({ ...m, enabled: !m.enabled }),
    });
    await loadAll();
  };

  const deleteMonitor = async (id: string) => {
    await apiFetch(`/api/monitors/${id}`, { method: "DELETE" });
    await loadAll();
  };

  const tabs = [
    { id: "ai", label: "AI Settings", icon: KeyRound },
    { id: "db", label: "Database & Storage", icon: Database },
    { id: "gmail", label: "Gmail & Job Alerts", icon: Mail },
    { id: "sources", label: "Job Sources", icon: Briefcase },
    { id: "notifications", label: "Alerts & Monitors", icon: Bell },
    { id: "profile", label: "My Profile", icon: User },
  ] as const;

  return (
    <form onSubmit={handleSave} className="space-y-6">
      <Card className="p-5 flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Settings</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Server-side configuration for AI models, Supabase persistence, Gmail OAuth, job sources, and your profile.
          </p>
        </div>
        <PrimaryButton type="submit" disabled={saving}>
          <Save className="w-3.5 h-3.5" />
          <span>{saving ? "Saving..." : "Save Changes"}</span>
        </PrimaryButton>
      </Card>

      <div className="flex flex-wrap gap-2">
        {tabs.map((t) => {
          const Icon = t.icon;
          const active = activeTab === t.id;
          return (
            <button
              key={t.id}
              type="button"
              onClick={() => setActiveTab(t.id)}
              className={`px-3.5 py-2 rounded-lg text-xs font-medium flex items-center gap-2 border cursor-pointer transition-colors ${
                active
                  ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/30"
                  : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
              }`}
            >
              <Icon className="w-3.5 h-3.5" />
              <span>{t.label}</span>
            </button>
          );
        })}
      </div>

      {msg && (
        <div className="p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D] flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 shrink-0" />
          <span>{msg}</span>
        </div>
      )}

      {/* AI Settings */}
      {activeTab === "ai" && (
        <div className="space-y-4 text-xs">
          <Card className="p-5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-[#F5F5F5]">Google Gemini API (Free-Tier Primary)</div>
              <StatusPill status={status?.gemini?.connected ? `Connected (${status.gemini.masked_key})` : "Disconnected"} />
            </div>
            <p className="text-[#A1A1AA]">
              Paste your free Google AI Studio API key once, save changes, and click Test Connection to discover available Flash models.
            </p>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <input
                type="password"
                value={geminiKey}
                onChange={(e) => setGeminiKey(e.target.value)}
                placeholder="Paste Gemini API key (leave blank to keep current)"
                className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
              {availableGeminiModels.length > 0 ? (
                <select
                  value={geminiModel}
                  onChange={(e) => setGeminiModel(e.target.value)}
                  className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                >
                  {availableGeminiModels.map((m) => (
                    <option key={m.id} value={m.id}>{m.id} — {m.display_name}</option>
                  ))}
                </select>
              ) : (
                <input
                  value={geminiModel}
                  onChange={(e) => setGeminiModel(e.target.value)}
                  placeholder="Model ID (auto-selected via live API if blank)"
                  className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                />
              )}
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <SecondaryButton type="button" onClick={() => runTest("gemini")}>
                Test Connection &amp; Discover Models
              </SecondaryButton>
              {status?.gemini?.connected && (
                <button
                  type="button"
                  onClick={() => handleDisconnect("gemini")}
                  className="px-3 py-1.5 rounded-lg bg-[#261616] text-[#E28A8A] border border-[#492727] flex items-center gap-1 cursor-pointer"
                >
                  <Trash2 className="w-3 h-3" />
                  <span>Disconnect</span>
                </button>
              )}
              {testResults.gemini && (
                <span className={testResults.gemini.ok ? "text-[#86B99A]" : "text-[#E28A8A]"}>
                  {testResults.gemini.ok ? testResults.gemini.message : testResults.gemini.error}
                </span>
              )}
            </div>
          </Card>

          <Card className="p-5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-[#F5F5F5]">Groq API (Optional Free Backup)</div>
              <StatusPill status={status?.groq?.connected ? `Connected (${status.groq.masked_key})` : "Disconnected"} />
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <input
                type="password"
                value={groqKey}
                onChange={(e) => setGroqKey(e.target.value)}
                placeholder="Paste Groq API key (optional)"
                className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
              <input
                value={groqModel}
                onChange={(e) => setGroqModel(e.target.value)}
                placeholder="llama-3.3-70b-versatile"
                className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2.5">
              <SecondaryButton type="button" onClick={() => runTest("groq")}>
                Test Groq Connection
              </SecondaryButton>
              {status?.groq?.connected && (
                <button
                  type="button"
                  onClick={() => handleDisconnect("groq")}
                  className="px-3 py-1.5 rounded-lg bg-[#261616] text-[#E28A8A] border border-[#492727] flex items-center gap-1 cursor-pointer"
                >
                  <Trash2 className="w-3 h-3" />
                  <span>Disconnect</span>
                </button>
              )}
              {testResults.groq && (
                <span className={testResults.groq.ok ? "text-[#86B99A]" : "text-[#E28A8A]"}>
                  {testResults.groq.ok ? testResults.groq.message : testResults.groq.error}
                </span>
              )}
            </div>
          </Card>
        </div>
      )}

      {/* Database & Storage */}
      {activeTab === "db" && (
        <Card className="p-5 space-y-4 text-xs">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-[#F5F5F5]">Database &amp; Private Resume Storage</div>
            <StatusPill status={status?.supabase?.mode === "supabase" ? "Connected (Supabase)" : "Local SQLite Mode"} />
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div className="p-3 rounded-xl bg-[#101010] border border-[#292929]">
              <div className="text-[#71717A]">Database Mode</div>
              <div className="text-[#F5F5F5] font-semibold mt-1">{status?.supabase?.mode || "checking"}</div>
            </div>
            <div className="p-3 rounded-xl bg-[#101010] border border-[#292929]">
              <div className="text-[#71717A]">Auth &amp; Tables</div>
              <div className="text-[#F5F5F5] font-semibold mt-1">
                {status?.supabase?.connected ? "Supabase Auth + 13 Tables" : "Local Dev Auth"}
              </div>
            </div>
            <div className="p-3 rounded-xl bg-[#101010] border border-[#292929]">
              <div className="text-[#71717A]">Resume Storage</div>
              <div className="text-[#F5F5F5] font-semibold mt-1">
                {status?.supabase?.has_service_role ? "Private 'resumes' Bucket" : "Local Disk (Dev)"}
              </div>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <SecondaryButton type="button" onClick={() => runTest("supabase")}>
              Test Connection (Auth, Tables &amp; Storage)
            </SecondaryButton>
            {testResults.supabase && (
              <span className={testResults.supabase.ok ? "text-[#86B99A]" : "text-[#E28A8A]"}>
                {testResults.supabase.ok ? testResults.supabase.message : testResults.supabase.error}
              </span>
            )}
          </div>
        </Card>
      )}

      {/* Gmail Connection */}
      {activeTab === "gmail" && (
        <Card className="p-5 space-y-4 text-xs">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-[#F5F5F5]">Gmail OAuth2 Integration</div>
            <StatusPill status={status?.gmail?.connected ? `Connected (${status.gmail.email})` : "Disconnected"} />
          </div>
          <p className="text-[#A1A1AA]">
            Authorized Redirect URI: <code className="text-[#E8D27D]">http://localhost:8000/api/gmail/callback</code> (or your Render URL + <code className="text-[#E8D27D]">/api/gmail/callback</code>).
          </p>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <input
              value={googleId}
              onChange={(e) => setGoogleId(e.target.value)}
              placeholder="Google OAuth Client ID"
              className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
            />
            <input
              type="password"
              value={googleSecret}
              onChange={(e) => setGoogleSecret(e.target.value)}
              placeholder="Google OAuth Client Secret"
              className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
            />
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <PrimaryButton type="button" onClick={connectGmail}>
              Connect Gmail
            </PrimaryButton>
            <SecondaryButton type="button" onClick={() => runTest("gmail")}>
              Test Connection
            </SecondaryButton>
            {status?.gmail?.connected && (
              <button
                type="button"
                onClick={() => handleDisconnect("gmail")}
                className="px-3 py-2 rounded-lg bg-[#261616] text-[#E28A8A] border border-[#492727] flex items-center gap-1 cursor-pointer"
              >
                <Trash2 className="w-3.5 h-3.5" />
                <span>Disconnect Gmail</span>
              </button>
            )}
            {testResults.gmail && (
              <span className={testResults.gmail.ok ? "text-[#86B99A]" : "text-[#E28A8A]"}>
                {testResults.gmail.ok ? testResults.gmail.message : testResults.gmail.error}
              </span>
            )}
          </div>

          <div className="pt-3 border-t border-[#292929] space-y-3">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
              <div>
                <div className="font-semibold text-[#F5F5F5]">Job Alert Email Agent (LinkedIn, Naukri, Indeed, Internshala)</div>
                <p className="text-[#A1A1AA]">
                  Monitors only job-alert emails in your chosen label/folder. Unrelated personal emails are ignored. Reconnect Gmail if you upgraded from an older version to grant read-only alert scope.
                </p>
              </div>
              <SecondaryButton type="button" onClick={syncGmailAlertsNow} disabled={syncingAlerts || !status?.gmail?.connected}>
                {syncingAlerts ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5 text-[#E8D27D]" />}
                <span>Sync Job Alerts Now</span>
              </SecondaryButton>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-center">
              <div>
                <label className="block text-[11px] text-[#71717A] mb-1">Gmail Folder / Label to Monitor</label>
                {gmailLabels.length > 0 ? (
                  <select
                    value={notifPrefs.gmail_alert_label || "INBOX"}
                    onChange={(e) => setNotifPrefs((p: any) => ({ ...p, gmail_alert_label: e.target.value }))}
                    className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                  >
                    <option value="ALL">All Mail (Job alert query filter only)</option>
                    {gmailLabels.map((lbl: any) => (
                      <option key={lbl.id} value={lbl.id}>{lbl.name}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    value={notifPrefs.gmail_alert_label || "INBOX"}
                    onChange={(e) => setNotifPrefs((p: any) => ({ ...p, gmail_alert_label: e.target.value }))}
                    placeholder="INBOX or JobAlerts"
                    className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                  />
                )}
              </div>
              <div className="pt-4">
                <SecondaryButton type="button" onClick={saveNotifSettings}>Save Label Setting</SecondaryButton>
              </div>
            </div>
            {alertSyncResult && (
              <div className="p-3 rounded-xl bg-[#101010] border border-[#292929] text-[#86B99A]">
                Scanned {alertSyncResult.emails_scanned} email(s): {alertSyncResult.ingested_emails} alert(s) processed,{" "}
                {alertSyncResult.ignored_personal_emails} personal email(s) ignored,{" "}
                <strong className="text-[#E8D27D]">{alertSyncResult.discovered_count}</strong> new job(s) added ({alertSyncResult.duplicate_count} duplicates skipped).
              </div>
            )}
          </div>
        </Card>
      )}

      {/* Job Sources */}
      {activeTab === "sources" && (
        <Card className="p-5 space-y-4 text-xs">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <div className="text-sm font-semibold text-[#F5F5F5]">Job Platform Integrations</div>
              <p className="text-[#A1A1AA]">
                {lastSearch
                  ? `Last search: "${lastSearch.query}" (${lastSearch.results_count} jobs found on ${lastSearch.created_at?.slice(0, 10)})`
                  : "Transparent connection status for every supported job source and Gmail Job Alert ingestion."}
              </p>
            </div>
            <SecondaryButton type="button" onClick={checkSources} disabled={checkingSources}>
              {checkingSources ? <Loader2 className="w-3.5 h-3.5 animate-spin text-[#E8D27D]" /> : <RefreshCw className="w-3.5 h-3.5" />}
              <span>Check Live Integration Status</span>
            </SecondaryButton>
          </div>

          {jobSources.length > 0 && (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {jobSources.map((s, i) => {
                const st = s.connection_status || s.status || "";
                const ok = st.toLowerCase().includes("connected");
                return (
                  <div key={i} className="p-3.5 rounded-xl bg-[#101010] border border-[#292929] space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-semibold text-[#F5F5F5] flex items-center gap-1.5">
                        {ok ? (
                          <CheckCircle2 className="w-3.5 h-3.5 text-[#86B99A]" />
                        ) : (
                          <AlertTriangle className="w-3.5 h-3.5 text-[#DDBB72]" />
                        )}
                        <span>{s.source}</span>
                      </div>
                      <StatusPill status={st} />
                    </div>
                    <div className="text-[11px] text-[#71717A]">
                      Method: {s.access_method || "Public Feed"}
                      {s.last_sync_at ? ` · Last Sync: ${s.last_sync_at.slice(0, 16).replace("T", " ")}` : ""}
                    </div>
                    {s.error_details && <div className="text-[#A1A1AA]">{s.error_details}</div>}
                  </div>
                );
              })}
            </div>
          )}

          {/* Granular Realistic LinkedIn Connectivity Matrix */}
          <div className="pt-4 border-t border-[#292929] space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <div className="text-sm font-semibold text-[#F5F5F5]">Realistic LinkedIn Connectivity &amp; Permission Status</div>
                <p className="text-[11px] text-[#A1A1AA]">
                  Official LinkedIn OAuth2 grants identity (<code className="text-[#E8D27D]">openid profile email</code>) only. Job search &amp; member post APIs require Partner agreements and are never faked or password-scraped.
                </p>
              </div>
              <StatusPill status={linkedinStatus?.linkedin_account_authenticated ? `Authenticated (${linkedinStatus.linkedin_member_name || "Profile"})` : "Identity Not Authenticated"} />
            </div>

            {linkedinStatus && (
              <div className="space-y-2.5 text-[11px]">
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                  {[
                    ["1. Account Connected", linkedinStatus.account_connected ? "Yes" : "No"],
                    ["2. Authentication Status", linkedinStatus.authentication_status],
                    ["3. Profile Access", linkedinStatus.profile_access],
                    ["4. Job Discovery Access", linkedinStatus.job_discovery_access],
                    ["5. Public Post Discovery Access", linkedinStatus.public_post_discovery_access],
                    ["6. Feed Access Permission", linkedinStatus.feed_access_permission],
                    ["7. Last Successful Sync", linkedinStatus.last_successful_sync ? String(linkedinStatus.last_successful_sync).slice(0, 19).replace("T", " ") : "Never synced yet"],
                    ["8. Job-Alert Email (Gmail)", linkedinStatus.job_alert_email_connected ? "Connected" : "Disconnected"],
                    ["9. Automated Search Providers", `${(linkedinStatus.search_provider_connected || []).length} Active Sources`],
                  ].map(([k, v]) => (
                    <div key={String(k)} className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#71717A]">{k}</div>
                      <div className="text-[#F5F5F5] font-medium mt-0.5">{String(v || "")}</div>
                    </div>
                  ))}
                </div>
                {(linkedinStatus.permission_restrictions?.length > 0 || linkedinStatus.connection_errors?.length > 0) && (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                    {linkedinStatus.permission_restrictions?.length > 0 && (
                      <div className="p-2.5 rounded-lg bg-[#101010] border border-[#DDBB72]/30">
                        <div className="text-[#DDBB72] font-semibold">Permission Restrictions</div>
                        <ul className="mt-1 space-y-0.5 text-[#A1A1AA] list-disc list-inside">
                          {linkedinStatus.permission_restrictions.map((pr: string, idx: number) => (
                            <li key={idx}>{pr}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#A1A1AA] font-semibold">Connection Errors</div>
                      {linkedinStatus.connection_errors?.length ? (
                        <ul className="mt-1 space-y-0.5 text-[#E28A8A] list-disc list-inside">
                          {linkedinStatus.connection_errors.map((ce: string, idx: number) => (
                            <li key={idx}>{ce}</li>
                          ))}
                        </ul>
                      ) : (
                        <p className="mt-1 text-[#86B99A]">None recorded.</p>
                      )}
                    </div>
                  </div>
                )}
              </div>
            )}

            <div className="p-3 rounded-lg bg-[#101010] border border-[#292929] space-y-2 text-[11px]">
              <div className="font-semibold text-[#F5F5F5]">User-Configured Public Saved Search &amp; Alert Feed URLs</div>
              <p className="text-[#A1A1AA]">
                Paste authorized RSS feeds or public career/search alert URLs (one per line) to monitor automatically alongside Remotive, HN Hiring, GitHub &amp; Gmail alerts.
              </p>
              <textarea
                rows={2}
                value={savedSearchUrlsText}
                onChange={(e) => setSavedSearchUrlsText(e.target.value)}
                placeholder="https://remotive.com/remote-jobs/feed/software-dev"
                className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
              <SecondaryButton type="button" onClick={saveLinkedInUrls}>Save Saved Search URLs</SecondaryButton>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <input
                value={linkedinId}
                onChange={(e) => setLinkedinId(e.target.value)}
                placeholder="LinkedIn App Client ID (optional official OAuth)"
                className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
              <input
                type="password"
                value={linkedinSecret}
                onChange={(e) => setLinkedinSecret(e.target.value)}
                placeholder="LinkedIn App Client Secret"
                className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
              />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <PrimaryButton type="button" onClick={connectLinkedIn}>Authenticate LinkedIn Profile (OAuth)</PrimaryButton>
              <SecondaryButton type="button" onClick={testLinkedIn}>Test LinkedIn Token</SecondaryButton>
              {linkedinStatus?.linkedin_account_authenticated && (
                <SecondaryButton type="button" onClick={disconnectLinkedIn}>Disconnect LinkedIn</SecondaryButton>
              )}
              {testResults.linkedin && (
                <span className={testResults.linkedin.ok ? "text-[#86B99A]" : "text-[#E28A8A]"}>
                  {testResults.linkedin.ok ? testResults.linkedin.message : testResults.linkedin.error}
                </span>
              )}
            </div>
          </div>
        </Card>
      )}

      {/* Alerts & Continuous Monitors */}
      {activeTab === "notifications" && (
        <div className="space-y-4 text-xs">
          <Card className="p-5 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <div className="text-sm font-semibold text-[#F5F5F5]">Instant Job Notification Channels</div>
                <p className="text-[#A1A1AA]">Configure how CareerPilot alerts you when high-match opportunities are discovered. Duplicate alerts are blocked automatically.</p>
              </div>
              <PrimaryButton type="button" onClick={saveNotifSettings} disabled={saving}>
                <Save className="w-3.5 h-3.5" /> Save Alert Preferences
              </PrimaryButton>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              <div>
                <label className="block text-[11px] text-[#71717A] mb-1">Notification Mode</label>
                <select
                  value={notifPrefs.notify_mode}
                  onChange={(e) => setNotifPrefs((p: any) => ({ ...p, notify_mode: e.target.value }))}
                  className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                >
                  <option value="high_match">High-Match Jobs Only (Recommended)</option>
                  <option value="all">Every Matching Job</option>
                  <option value="daily_digest">Daily Digest Batch</option>
                </select>
              </div>
              <div>
                <label className="block text-[11px] text-[#71717A] mb-1">High-Match Score Threshold (%)</label>
                <input
                  type="number"
                  min={30}
                  max={95}
                  value={notifPrefs.high_match_threshold}
                  onChange={(e) => setNotifPrefs((p: any) => ({ ...p, high_match_threshold: Number(e.target.value) || 70 }))}
                  className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                />
              </div>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <label className="flex items-center gap-2 p-2.5 rounded-lg bg-[#101010] border border-[#292929] cursor-pointer">
                <input type="checkbox" checked={!!notifPrefs.in_app_enabled} onChange={(e) => setNotifPrefs((p: any) => ({ ...p, in_app_enabled: e.target.checked }))} />
                <span className="text-[#F5F5F5]">In-App Notification Feed</span>
              </label>
              <div className="flex items-center justify-between p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                <label className="flex items-center gap-2 cursor-pointer">
                  <input type="checkbox" checked={!!notifPrefs.browser_enabled} onChange={(e) => setNotifPrefs((p: any) => ({ ...p, browser_enabled: e.target.checked }))} />
                  <span className="text-[#F5F5F5]">Browser Notifications</span>
                </label>
                {browserPerm !== "granted" ? (
                  <button type="button" onClick={requestBrowserPerm} className="text-[11px] text-[#E8D27D] hover:underline cursor-pointer">Enable</button>
                ) : (
                  <span className="text-[11px] text-[#86B99A]">Allowed</span>
                )}
              </div>
              <label className="flex items-center gap-2 p-2.5 rounded-lg bg-[#101010] border border-[#292929] cursor-pointer">
                <input type="checkbox" checked={!!notifPrefs.email_enabled} onChange={(e) => setNotifPrefs((p: any) => ({ ...p, email_enabled: e.target.checked }))} />
                <span className="text-[#F5F5F5]">Email Alerts (via Connected Gmail)</span>
              </label>
              <label className="flex items-center gap-2 p-2.5 rounded-lg bg-[#101010] border border-[#292929] cursor-pointer">
                <input type="checkbox" checked={!!notifPrefs.telegram_enabled} onChange={(e) => setNotifPrefs((p: any) => ({ ...p, telegram_enabled: e.target.checked }))} />
                <span className="text-[#F5F5F5]">Telegram Bot Alerts (Optional)</span>
              </label>
            </div>
            {notifPrefs.telegram_enabled && (
              <div className="grid grid-cols-1 md:grid-cols-2 gap-3 pt-1">
                <input
                  type="password"
                  value={telegramToken}
                  onChange={(e) => setTelegramToken(e.target.value)}
                  placeholder={notifPrefs.has_telegram_token ? `Saved (${notifPrefs.telegram_bot_token_masked}) — leave blank to keep` : "Telegram Bot Token"}
                  className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                />
                <input
                  value={notifPrefs.telegram_chat_id || ""}
                  onChange={(e) => setNotifPrefs((p: any) => ({ ...p, telegram_chat_id: e.target.value }))}
                  placeholder="Telegram Chat ID"
                  className="px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                />
              </div>
            )}
          </Card>

          <Card className="p-5 space-y-3">
            <div className="flex items-center justify-between">
              <div className="text-sm font-semibold text-[#F5F5F5] flex items-center gap-2">
                <Radio className="w-4 h-4 text-[#E8D27D]" />
                <span>Saved Background Job Monitors ({monitors.length})</span>
              </div>
            </div>
            {monitors.length === 0 ? (
              <p className="text-[#71717A]">No background monitors configured yet. Enable Auto-Monitor directly inside any conversation workspace.</p>
            ) : (
              monitors.map((m) => (
                <div key={m.id} className="p-3.5 rounded-xl bg-[#101010] border border-[#292929] flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-[#F5F5F5]">{m.name}</span>
                      <StatusPill status={m.enabled ? `Active · every ${m.interval_minutes}m` : "Paused"} />
                    </div>
                    <div className="text-[11px] text-[#A1A1AA] mt-0.5">
                      {m.role} · {m.location} · Auto-prepare ≥ {m.high_match_threshold}% · Last run: {m.last_run_at ? m.last_run_at.slice(0, 16).replace("T", " ") : "Never"} ({m.last_new_count} new)
                    </div>
                  </div>
                  <div className="flex items-center gap-2">
                    <SecondaryButton type="button" onClick={() => runMonitorNow(m.id)} disabled={busyMonitorId === m.id} className="!py-1.5 !px-2.5">
                      {busyMonitorId === m.id ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3 h-3 text-[#E8D27D]" />}
                      <span>Run Now</span>
                    </SecondaryButton>
                    <SecondaryButton type="button" onClick={() => toggleMonitor(m)} className="!py-1.5 !px-2.5">
                      {m.enabled ? "Pause" : "Resume"}
                    </SecondaryButton>
                    <button type="button" onClick={() => deleteMonitor(m.id)} className="p-1.5 rounded-lg bg-[#261616] text-[#E28A8A] border border-[#492727] cursor-pointer">
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>
              ))
            )}
          </Card>
        </div>
      )}

      {/* My Profile */}
      {activeTab === "profile" && (
        <Card className="p-5 space-y-3 text-xs">
          <div className="flex items-center justify-between">
            <div className="text-sm font-semibold text-[#F5F5F5]">My Profile</div>
            <Link href="/resumes" className="text-[#E8D27D] hover:underline">
              Edit Profile &amp; Preferences →
            </Link>
          </div>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-[#A1A1AA]">
            <div><strong className="text-[#F5F5F5]">Name:</strong> {profile?.full_name || "Not set"}</div>
            <div><strong className="text-[#F5F5F5]">Email:</strong> {profile?.email || "Not set"}</div>
            <div><strong className="text-[#F5F5F5]">Preferred Roles:</strong> {(prefs?.target_roles || []).join(", ") || "Not set"}</div>
            <div><strong className="text-[#F5F5F5]">Preferred Locations:</strong> {(prefs?.preferred_locations || []).join(", ") || "Not set"}</div>
            <div><strong className="text-[#F5F5F5]">Experience Level:</strong> {prefs?.experience_level || "entry"}</div>
            <div><strong className="text-[#F5F5F5]">Work Mode:</strong> {prefs?.work_mode || "any"}</div>
          </div>
          {(profile?.skills || []).length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-2">
              {profile.skills.map((s: string) => (
                <span key={s} className="px-2 py-0.5 rounded bg-[#101010] border border-[#292929] text-[#E8D27D]">
                  {s}
                </span>
              ))}
            </div>
          )}
        </Card>
      )}
    </form>
  );
}
