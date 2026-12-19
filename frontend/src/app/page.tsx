"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  ArrowUp,
  Award,
  Bell,
  Bot,
  Briefcase,
  Building2,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Clock,
  Copy,
  Cpu,
  Download,
  Edit3,
  ExternalLink,
  FileCheck2,
  FileText,
  Filter,
  Kanban,
  Loader2,
  Mail,
  MapPin,
  MessageSquareCode,
  Paperclip,
  Play,
  Radio,
  RefreshCw,
  Rocket,
  Save,
  Search,
  Send,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  Users,
  X,
} from "lucide-react";
import {
  apiFetch,
  downloadProtectedFile,
  notifyWorkflowRefresh,
  uploadResumeWithProgress,
} from "@/lib/api";
import {
  BackendConnectionSnapshot,
  getConnectionSnapshot,
  initializeBackendConnection,
  subscribeConnectionState,
} from "@/lib/backendConnection";
import {
  ALL_PRESET_ROLES,
  EMPLOYMENT_TYPE_OPTIONS,
  EXPERIENCE_OPTIONS,
  formatSavedPreferencesBadges,
  INDUSTRY_OPTIONS,
  LOCATION_OPTIONS,
  QUICK_PROMPT_SUGGESTIONS,
  WORK_MODE_OPTIONS,
} from "@/lib/preferencesCatalog";
import { ACTIVE_CONV_KEY, dispatchActiveConversation } from "@/components/AppShell";
import { PrimaryButton, SecondaryButton, SimpleMarkdown, StatusPill } from "@/components/ui";
import CareerPilotEmblem from "@/components/CareerPilotEmblem";
import MatchScoreRing from "@/components/MatchScoreRing";

const AgentConstellation = dynamic(() => import("@/components/AgentConstellation"), {
  ssr: false,
});
const TRACKER_STAGES = [
  "Shortlisted",
  "Company researched",
  "Contact approved",
  "Resume customized",
  "Application ready",
  "Applied",
  "Email sent",
  "Assessment",
  "Interview scheduled",
  "Interview completed",
  "Offer",
  "Rejected",
];

type WorkspaceTab =
  | "chat"
  | "agents"
  | "resume"
  | "jobs"
  | "hr_radar"
  | "contacts"
  | "customized"
  | "outreach"
  | "tracker"
  | "interview";

const EXTENDED_OUTREACH_STATUSES = [
  "Drafted",
  "Connection request sent",
  "Connection accepted",
  "Message sent",
  "Email draft created",
  "Email sent",
  "HR replied",
  "Resume requested",
  "Interview invited",
  "Application submitted",
  "Rejected",
  "No response",
];

function formatBytes(bytes?: number | null) {
  if (!bytes || bytes <= 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export default function IndependentProjectChatWorkspace() {
  const fileRef = useRef<HTMLInputElement | null>(null);
  const cancelUploadRef = useRef<(() => void) | null>(null);
  const endRef = useRef<HTMLDivElement | null>(null);
  const chatScrollRef = useRef<HTMLDivElement | null>(null);
  const loadedConvIdRef = useRef<string>("");
  const abortCtrlRef = useRef<AbortController | null>(null);
  const chatAbortRef = useRef<AbortController | null>(null);
  const sendingRef = useRef<boolean>(false);
  const [connSnap, setConnSnap] = useState<BackendConnectionSnapshot>(() => getConnectionSnapshot());

  const [convId, setConvId] = useState<string>("");
  const [conversation, setConversation] = useState<any>(null);
  const [messages, setMessages] = useState<any[]>([]);
  const [hasMoreMessages, setHasMoreMessages] = useState(false);
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [activeAgentLabel, setActiveAgentLabel] = useState("CareerPilot Orchestrator");
  const [lastFailedCmd, setLastFailedCmd] = useState<string>("");
  const [resume, setResume] = useState<any>(null);
  const [preferences, setPreferences] = useState<any>({});
  const [analysis, setAnalysis] = useState<any>(null);
  const [jobs, setJobs] = useState<any[]>([]);
  const [companies, setCompanies] = useState<any[]>([]);
  const [contacts, setContacts] = useState<any[]>([]);
  const [customizedResumes, setCustomizedResumes] = useState<any[]>([]);
  const [outreachList, setOutreachList] = useState<any[]>([]);
  const [interviews, setInterviews] = useState<any[]>([]);
  const [sourceStatuses, setSourceStatuses] = useState<any[]>([]);
  const [agentTelemetry, setAgentTelemetry] = useState<any>(null);
  const [loadingAgents, setLoadingAgents] = useState(false);

  const [tab, setTab] = useState<WorkspaceTab>("chat");
  const [restoringHistory, setRestoringHistory] = useState(false);
  const [restoreDismissed, setRestoreDismissed] = useState(false);
  const [restoreError, setRestoreError] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const requestSeqRef = useRef(0);
  const convCacheRef = useRef<Map<string, any>>(new Map());
  const messagesLenRef = useRef(0);
  const [accountPrefs, setAccountPrefs] = useState<any>({});
  const accountPrefsRef = useRef<any>({});
  const [accountHasResume, setAccountHasResume] = useState(false);
  const [accountResumeName, setAccountResumeName] = useState("");

  // Simple empty chat composer (saved preferences applied automatically by CareerPilot)
  const [command, setCommand] = useState("");
  const [sending, setSending] = useState(false);
  const [liveActivities, setLiveActivities] = useState<any[]>([]);
  const [searchRun, setSearchRun] = useState<any | null>(null);
  const sendStartRef = useRef<number>(0);
  const [lastSearchCmd, setLastSearchCmd] = useState("");
  const [lastSearchMeta, setLastSearchMeta] = useState<{
    requestedLimit: number;
    excludedCount: number;
    zeroResults: boolean;
  } | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadingFile, setUploadingFile] = useState<File | null>(null);
  const [uploadConfirmed, setUploadConfirmed] = useState<any>(null);
  const [preparing, setPreparing] = useState(false);
  const [busyKey, setBusyKey] = useState("");

  // Preferences state
  const [showPrefCard, setShowPrefCard] = useState(false);
  const [prefSearch, setPrefSearch] = useState("");
  const [selRoles, setSelRoles] = useState<string[]>([]);
  const [customRole, setCustomRole] = useState("");
  const [selExp, setSelExp] = useState("entry");
  const [selLocs, setSelLocs] = useState<string[]>([]);
  const [customLoc, setCustomLoc] = useState("");
  const [selIndustries, setSelIndustries] = useState<string[]>([]);
  const [customIndustry, setCustomIndustry] = useState("");
  const [selWorkModes, setSelWorkModes] = useState<string[]>([]);
  const [selEmpTypes, setSelEmpTypes] = useState<string[]>(["Full-time"]);
  const [salaryMin, setSalaryMin] = useState("");
  const [salaryMax, setSalaryMax] = useState("");
  const [customKeywords, setCustomKeywords] = useState("");

  // Jobs filter state
  const [jobFilter, setJobFilter] = useState<"all" | "suitable" | "remote">("all");
  const [jobSearchText, setJobSearchText] = useState("");
  const [expandedJobId, setExpandedJobId] = useState<string | null>(null);
  const [showSourcesTable, setShowSourcesTable] = useState(false);

  // Contacts inline email entry
  const [emailInputs, setEmailInputs] = useState<Record<string, string>>({});

  // Customized resume inline editor
  const [activeCustId, setActiveCustId] = useState<string>("");
  const [custSummaryDraft, setCustSummaryDraft] = useState("");
  const [custSkillsDraft, setCustSkillsDraft] = useState("");

  // Outreach confirmation modal
  const [confirmSendDrafts, setConfirmSendDrafts] = useState<any[]>([]);

  // Monitoring, Notifications & Assisted Application Modal
  const [monitor, setMonitor] = useState<any>(null);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [showNotifPanel, setShowNotifPanel] = useState(false);
  const [activeApplyJob, setActiveApplyJob] = useState<any>(null);
  const [userProfile, setUserProfile] = useState<any>({});
  const seenBrowserNotifIdsRef = useRef<Set<string>>(new Set());

  // V2/V3 HR Radar, Batch Priority, Role Readiness & Reply Analyzer
  const [hrRadarPosts, setHrRadarPosts] = useState<any[]>([]);
  const [batchSummary, setBatchSummary] = useState<any>(null);
  const [roleReadiness, setRoleReadiness] = useState<any[]>([]);
  const [linkedinMonitoring, setLinkedinMonitoring] = useState<any>(null);
  const [hrPostInput, setHrPostInput] = useState("");
  const [hrPostUrlInput, setHrPostUrlInput] = useState("");
  const [showManualHrPaste, setShowManualHrPaste] = useState(false);
  const [hrFilter, setHrFilter] = useState<"all" | "hiring" | "fresher" | "networking" | "referral" | "high" | "24h" | "3d" | "7d" | "dev_hiring">("all");
  const [freshFilter, setFreshFilter] = useState<"all" | "unfiltered" | "24h" | "3d" | "7d" | "fresher" | "0_2yr" | "hybrid" | "high_match" | "applied" | "skipped">("all");
  const [jobSort, setJobSort] = useState<"relevance" | "freshness" | "eligibility">("relevance");
  const [replyInputs, setReplyInputs] = useState<Record<string, string>>({});
  const [replyAnalysisMap, setReplyAnalysisMap] = useState<Record<string, any>>({});

  // Interview coach state scoped by job
  const [ivJobId, setIvJobId] = useState<string>("");
  const [ivSection, setIvSection] = useState<string>("company_questions");
  const [mockAnswer, setMockAnswer] = useState("");

  useEffect(() => {
    messagesLenRef.current = messages.length;
  }, [messages.length]);

  const resetEmptyState = useCallback(() => {
    chatAbortRef.current?.abort();
    chatAbortRef.current = null;
    sendingRef.current = false;
    setSending(false);
    setLiveActivities([]);
    setPreparing(false);
    setBusyKey("");
    loadedConvIdRef.current = "";
    setConversation(null);
    setMessages([]);
    setHasMoreMessages(false);
    setLastFailedCmd("");
    setLastSearchCmd("");
    setLastSearchMeta(null);
    setResume(null);
    setPreferences({});
    setAnalysis(null);
    setJobs([]);
    setCompanies([]);
    setContacts([]);
    setCustomizedResumes([]);
    setOutreachList([]);
    setInterviews([]);
    setSourceStatuses([]);
    setSearchRun(null);
    setMonitor(null);
    setHrRadarPosts([]);
    setBatchSummary(null);
    setRoleReadiness([]);
    setLinkedinMonitoring(null);
    const acc = accountPrefsRef.current || {};
    setSelRoles(acc?.target_roles || []);
    setSelLocs(acc?.preferred_locations || []);
    setSelIndustries(acc?.preferred_industries || []);
    setSelExp(acc?.experience_level || "entry");
    const accWms: string[] = Array.isArray(acc?.work_modes) && acc.work_modes.length
      ? acc.work_modes.map((w: any) => String(w).trim()).filter((w: string) => w && w.toLowerCase() !== "any")
      : acc?.work_mode && String(acc.work_mode).toLowerCase() !== "any"
      ? [String(acc.work_mode)]
      : [];
    setSelWorkModes(accWms);
    setSelEmpTypes(
      Array.isArray(acc?.employment_types) && acc.employment_types.length
        ? acc.employment_types
        : acc?.employment_type
        ? [String(acc.employment_type)]
        : ["Full-time"]
    );
    setSalaryMin(acc?.salary_min || "");
    setSalaryMax(acc?.salary_max || "");
    setCustomKeywords(acc?.additional_requirements || "");
    setCommand("");
    setUploadConfirmed(null);
    setShowPrefCard(false);
    setTab("chat");
  }, []);

  const applySnapshot = useCallback((snap: any) => {
    const c = snap?.conversation || null;
    if (c?.id) {
      loadedConvIdRef.current = c.id;
      convCacheRef.current.set(c.id, snap);
    }
    setConversation(c);
    const snapMsgsRaw: any[] = snap?.messages || [];
    const seenMsgIds = new Set<string>();
    const snapMsgs = snapMsgsRaw.filter((m) => {
      const mid = m?.id;
      if (!mid) return true;
      if (seenMsgIds.has(mid)) return false;
      seenMsgIds.add(mid);
      return true;
    });
    setMessages(snapMsgs);
    setHasMoreMessages(Boolean(snap?.has_more_messages));
    setResume(snap?.resume || null);
    const accPr = accountPrefsRef.current || {};
    const snapPr = snap?.preferences || {};
    const pr =
      String(snapPr.updated_at || "") > String(accPr.updated_at || "")
        ? snapPr
        : Object.keys(accPr).length
        ? accPr
        : snapPr;
    setPreferences(pr);
    setAnalysis(snap?.analysis || null);
    const jList = snap?.jobs || [];
    setJobs(jList);
    setCompanies(snap?.companies || []);
    setContacts(snap?.contacts || []);
    const crList = snap?.customized_resumes || [];
    setCustomizedResumes(crList);
    setOutreachList(snap?.outreach || []);
    setInterviews(snap?.interviews || []);
    setSourceStatuses(snap?.latest_source_statuses || []);
    setSearchRun(snap?.latest_search_run || null);
    const lastSearch = Array.isArray(snap?.search_history) && snap.search_history.length ? snap.search_history[0] : null;
    if (lastSearch) {
      setLastSearchMeta({
        requestedLimit: Number(lastSearch.filters?.requested_limit || 20),
        excludedCount: 0,
        zeroResults: Number(lastSearch.results_count || 0) === 0,
      });
    }
    setMonitor(snap?.monitor || null);
    setHrRadarPosts(snap?.hr_radar_posts || []);
    setBatchSummary(snap?.batch_summary || null);
    setRoleReadiness(snap?.role_readiness || []);
    setLinkedinMonitoring(snap?.linkedin_monitoring_summary || null);

    setSelRoles(pr.target_roles || []);
    setSelLocs(pr.preferred_locations || []);
    setSelIndustries(pr.preferred_industries || []);
    setSelExp(pr.experience_level || "entry");
    const prWms: string[] = Array.isArray(pr.work_modes) && pr.work_modes.length
      ? pr.work_modes.map((w: any) => String(w).trim()).filter((w: string) => w && w.toLowerCase() !== "any")
      : pr.work_mode && String(pr.work_mode).toLowerCase() !== "any"
      ? [String(pr.work_mode)]
      : [];
    setSelWorkModes(prWms);
    setSelEmpTypes(
      Array.isArray(pr.employment_types) && pr.employment_types.length
        ? pr.employment_types
        : pr.employment_type
        ? [String(pr.employment_type)]
        : ["Full-time"]
    );
    setSalaryMin(pr.salary_min || "");
    setSalaryMax(pr.salary_max || "");
    setCustomKeywords(pr.additional_requirements || "");

    setActiveCustId((prev) => {
      if (crList.length > 0 && !crList.some((r: any) => r.id === prev)) {
        setCustSummaryDraft(crList[0].structured_data?.summary || "");
        setCustSkillsDraft((crList[0].structured_data?.skills || []).join(", "));
        return crList[0].id;
      }
      return prev;
    });
    const shortJ = jList.filter((j: any) => j.selected);
    setIvJobId((prev) => {
      if (!prev && (shortJ.length > 0 || jList.length > 0)) {
        return (shortJ[0] || jList[0]).id;
      }
      return prev;
    });
  }, []);

  const loadConversation = useCallback(async (targetId?: string, silent = false): Promise<any | null> => {
    const seq = ++requestSeqRef.current;
    abortCtrlRef.current?.abort();
    const ctrl = new AbortController();
    abortCtrlRef.current = ctrl;

    const idToLoad = targetId ?? (typeof window !== "undefined" ? localStorage.getItem(ACTIVE_CONV_KEY) || "" : "");
    if (!idToLoad) {
      setRestoringHistory(false);
      setRestoreDismissed(false);
      setRestoreError("");
      setConvId("");
      return null;
    }

    const cached = convCacheRef.current.get(idToLoad);
    const usedCache = Boolean(cached && !silent);
    if (usedCache) {
      // Stale-while-revalidate: render cached snapshot immediately while refreshing fresh server state in background
      setConvId(idToLoad);
      applySnapshot(cached);
      setRestoringHistory(false);
      setRestoreError("");
    } else if (!silent) {
      setRestoringHistory(true);
      setRestoreDismissed(false);
      setRestoreError("");
    }
    setError("");
    try {
      setConvId(idToLoad);
      loadedConvIdRef.current = idToLoad;
      const snap = await apiFetch(`/api/conversations/${idToLoad}?msg_limit=50&msg_offset=0`, {
        signal: ctrl.signal,
        timeoutMs: 35000,
        retries: 1,
      });
      if (seq !== requestSeqRef.current) return null;
      applySnapshot(snap);
      return snap;
    } catch (err: any) {
      if (err?.name === "AbortError" || seq !== requestSeqRef.current) return null;
      if ((err.message || "").includes("404") || (err.message || "").includes("not found")) {
        if (typeof window !== "undefined") localStorage.removeItem(ACTIVE_CONV_KEY);
        convCacheRef.current.delete(idToLoad);
        setConvId("");
        resetEmptyState();
      } else {
        const msg = err.message || "Could not restore previous conversation.";
        if (!silent && !usedCache) {
          setRestoreError(msg);
          setRestoreDismissed(false);
        }
      }
      return usedCache ? cached : null;
    } finally {
      if (seq === requestSeqRef.current) {
        setRestoringHistory(false);
      }
    }
  }, [applySnapshot, resetEmptyState]);

  const ensureConversation = async (initialTitle = "New Job Search", signal?: AbortSignal): Promise<string> => {
    if (convId) return convId;
    const res = await apiFetch("/api/conversations", {
      method: "POST",
      body: JSON.stringify({ title: initialTitle }),
      signal,
      timeoutMs: 30000,
    });
    const newId = res.conversation.id;
    loadedConvIdRef.current = newId;
    setConvId(newId);
    dispatchActiveConversation(newId);
    return newId;
  };

  useEffect(() => {
    let prevConnState = getConnectionSnapshot().state;
    const unsub = subscribeConnectionState((snap) => {
      setConnSnap(snap);
      if (prevConnState !== "connected" && snap.state === "connected") {
        setError((cur) => (cur.toLowerCase().includes("cannot connect") || cur.toLowerCase().includes("timed out") ? "" : cur));
      }
      prevConnState = snap.state;
    });
    return unsub;
  }, []);

  // Bounded automatic polling when an interrupted/reloaded conversation still has a running search_run
  useEffect(() => {
    if (!convId || sending || searchRun?.status !== "running") return;
    let cancelled = false;
    let attempts = 0;
    const MAX_POLLS = 28;
    const timer = setInterval(async () => {
      if (cancelled) return;
      attempts += 1;
      if (attempts > MAX_POLLS) {
        clearInterval(timer);
        return;
      }
      try {
        const res = await apiFetch(`/api/conversations/${convId}/search-run`, { timeoutMs: 8000, retries: 0 });
        if (cancelled || !res?.search_run) return;
        const nextRun = res.search_run;
        setSearchRun(nextRun);
        if (nextRun.status && nextRun.status !== "running") {
          clearInterval(timer);
          const refreshed = await loadConversation(convId, true);
          notifyWorkflowRefresh();
          if (nextRun.status === "completed" && (nextRun.results_count ?? 0) > 0 && (refreshed?.jobs?.length ?? 0) > 0) {
            setTab("jobs");
          } else if (nextRun.status === "failed") {
            setLastFailedCmd(nextRun.command || "Find 20 jobs");
            setError(nextRun.error || "Previous job search failed. Click Retry to run again.");
            setTab("chat");
          }
        }
      } catch {
        // Preserve conversation ID, searchRun state, messages, and partial results on transient poll hiccups
      }
    }, 3200);
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [convId, sending, searchRun?.run_id, searchRun?.status, loadConversation]);

  useEffect(() => {
    loadConversation();
    const onSelected = (e: any) => {
      const nextId = e?.detail?.convId || "";
      chatAbortRef.current?.abort();
      chatAbortRef.current = null;
      sendingRef.current = false;
      setSending(false);
      if (!nextId) {
        requestSeqRef.current++;
        abortCtrlRef.current?.abort();
        setRestoringHistory(false);
        setRestoreError("");
        setConvId("");
        resetEmptyState();
      } else if (nextId !== loadedConvIdRef.current) {
        loadConversation(nextId);
      }
    };
    window.addEventListener("cp:conversation-selected", onSelected);
    const onTabSelected = (e: Event) => {
      const nextTab = (e as CustomEvent).detail?.tab;
      if (typeof nextTab === "string" && nextTab) {
        setTab(nextTab as WorkspaceTab);
      }
    };
    window.addEventListener("cp:tab-selected", onTabSelected);
    if (typeof window !== "undefined") {
      const urlTab = new URLSearchParams(window.location.search).get("tab");
      if (urlTab && ["chat", "agents", "resume", "jobs", "hr_radar", "contacts", "customized", "outreach", "tracker", "interview"].includes(urlTab)) {
        setTab(urlTab as WorkspaceTab);
      }
    }
    return () => {
      abortCtrlRef.current?.abort();
      chatAbortRef.current?.abort();
      window.removeEventListener("cp:conversation-selected", onSelected);
      window.removeEventListener("cp:tab-selected", onTabSelected);
    };
  }, [loadConversation, resetEmptyState]);

  const loadOlderMessages = async () => {
    if (!convId || loadingOlder || !hasMoreMessages) return;
    setLoadingOlder(true);
    const el = chatScrollRef.current;
    const prevHeight = el?.scrollHeight || 0;
    try {
      const snap = await apiFetch(`/api/conversations/${convId}?msg_limit=50&msg_offset=${messages.length}`);
      const older = snap?.messages || [];
      setMessages((prev) => {
        const seen = new Set(prev.map((m) => m.id));
        return [...older.filter((m: any) => !seen.has(m.id)), ...prev];
      });
      setHasMoreMessages(Boolean(snap?.has_more_messages));
      requestAnimationFrame(() => {
        if (el) el.scrollTop = Math.max(0, el.scrollHeight - prevHeight);
      });
    } catch {
      // ignore cleanly
    } finally {
      setLoadingOlder(false);
    }
  };

  const fetchNotificationsAndProfile = useCallback(async () => {
    try {
      const [nRes, pRes, rRes] = await Promise.all([
        apiFetch("/api/notifications", { timeoutMs: 20000 }),
        apiFetch("/api/profile", { timeoutMs: 20000 }),
        apiFetch("/api/resumes", { timeoutMs: 20000 }).catch(() => null),
      ]);
      const list = nRes?.notifications || [];
      setNotifications(list);
      setUserProfile(pRes?.profile || {});
      const savedPr = pRes?.preferences || {};
      accountPrefsRef.current = savedPr;
      setAccountPrefs(savedPr);

      const resumesList = rRes?.resumes || [];
      const origRes = resumesList.find((r: any) => r.is_original) || resumesList[0] || null;
      if (origRes) {
        setAccountHasResume(true);
        setAccountResumeName(origRes.file_name || "Resume uploaded");
      }

      if (
        savedPr.target_roles?.length ||
        savedPr.preferred_locations?.length ||
        savedPr.preferred_industries?.length ||
        savedPr.work_modes?.length ||
        savedPr.additional_requirements
      ) {
        setPreferences(savedPr);
        setSelRoles(savedPr.target_roles || []);
        setSelLocs(savedPr.preferred_locations || []);
        setSelIndustries(savedPr.preferred_industries || []);
        setSelExp(savedPr.experience_level || "entry");
        const wms: string[] = Array.isArray(savedPr.work_modes) && savedPr.work_modes.length
          ? savedPr.work_modes.map((w: any) => String(w).trim()).filter((w: string) => w && w.toLowerCase() !== "any")
          : savedPr.work_mode && String(savedPr.work_mode).toLowerCase() !== "any"
          ? [String(savedPr.work_mode)]
          : [];
        setSelWorkModes(wms);
        if (Array.isArray(savedPr.employment_types) && savedPr.employment_types.length) {
          setSelEmpTypes(savedPr.employment_types);
        }
        setSalaryMin(savedPr.salary_min || "");
        setSalaryMax(savedPr.salary_max || "");
        setCustomKeywords(savedPr.additional_requirements || "");
      }

      if (typeof window !== "undefined" && "Notification" in window && Notification.permission === "granted") {
        for (const n of list) {
          if (!n.read && n.kind?.startsWith("job_alert") && !seenBrowserNotifIdsRef.current.has(n.id)) {
            seenBrowserNotifIdsRef.current.add(n.id);
            try {
              new Notification(n.title, { body: (n.message || "").slice(0, 180) });
            } catch {
              // ignore browser notification runtime issues
            }
          }
        }
      }
    } catch {
      // silent background profile/notif sync
    }
  }, []);

  useEffect(() => {
    fetchNotificationsAndProfile();
    const timer = setInterval(fetchNotificationsAndProfile, 45000);
    const onFocus = () => fetchNotificationsAndProfile();
    window.addEventListener("focus", onFocus);
    return () => {
      clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [fetchNotificationsAndProfile]);

  useEffect(() => {
    if (connSnap.state === "connected") {
      fetchNotificationsAndProfile();
      if (restoreError && convId) {
        loadConversation(convId, false);
      }
    }
  }, [connSnap.state, fetchNotificationsAndProfile, restoreError, convId, loadConversation]);

  const toggleConversationMonitor = async (intervalMinutes = 60) => {
    setBusyKey("monitor-toggle");
    setError("");
    try {
      const cid = await ensureConversation("Monitored Job Search");
      if (monitor?.id) {
        const res = await apiFetch(`/api/monitors/${monitor.id}`, {
          method: "PUT",
          body: JSON.stringify({ ...monitor, enabled: !monitor.enabled, interval_minutes: intervalMinutes }),
        });
        setMonitor(res.monitor);
        setNotice(res.monitor.enabled ? `Background monitor resumed (every ${res.monitor.interval_minutes}m).` : "Background monitor paused.");
      } else {
        const role = preferences?.target_roles?.[0] || selRoles[0] || "Python Developer";
        const loc = preferences?.preferred_locations?.[0] || selLocs[0] || "India";
        const res = await apiFetch("/api/monitors", {
          method: "POST",
          body: JSON.stringify({
            name: `${role} Monitor`,
            conversation_id: cid,
            role,
            skills: preferences?.skills || resume?.structured_data?.skills || [],
            location: loc,
            experience_level: preferences?.experience_level || selExp || "entry",
            work_mode: preferences?.work_mode || (selWorkModes.length === 1 ? selWorkModes[0].toLowerCase() : "any"),
            employment_type: (preferences?.employment_type || selEmpTypes[0] || "full-time").toLowerCase(),
            interval_minutes: intervalMinutes,
            enabled: true,
            auto_prepare: true,
            include_gmail_alerts: true,
            high_match_threshold: 70,
          }),
        });
        setMonitor(res.monitor);
        setNotice(`Background monitoring enabled for "${role}" every ${intervalMinutes}m.`);
      }
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const runConversationMonitorNow = async () => {
    setBusyKey("monitor-run");
    setError("");
    try {
      let targetMonitor = monitor;
      if (!targetMonitor?.id) {
        const cid = await ensureConversation("Monitored Job Search");
        const role = preferences?.target_roles?.[0] || selRoles[0] || "Python Developer";
        const loc = preferences?.preferred_locations?.[0] || selLocs[0] || "India";
        const created = await apiFetch("/api/monitors", {
          method: "POST",
          body: JSON.stringify({
            name: `${role} Monitor`,
            conversation_id: cid,
            role,
            skills: preferences?.skills || resume?.structured_data?.skills || [],
            location: loc,
            experience_level: preferences?.experience_level || selExp || "entry",
            work_mode: preferences?.work_mode || (selWorkModes.length === 1 ? selWorkModes[0].toLowerCase() : "any"),
            employment_type: (preferences?.employment_type || selEmpTypes[0] || "full-time").toLowerCase(),
            interval_minutes: 60,
            enabled: true,
            auto_prepare: true,
            include_gmail_alerts: true,
          }),
        });
        targetMonitor = created.monitor;
      }
      const res = await apiFetch(`/api/monitors/${targetMonitor.id}/run`, { method: "POST" });
      await loadConversation(res.conversation_id || convId, true);
      await fetchNotificationsAndProfile();
      setNotice(`Monitor sync finished: ${res.new_jobs_count} new job(s), ${res.auto_prepared_ids?.length || 0} auto-prepared.`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const syncGmailAlertsIntoChat = async () => {
    setBusyKey("gmail-alerts");
    setError("");
    try {
      const cid = await ensureConversation("Job Alerts");
      const res = await apiFetch("/api/alerts/ingest-gmail", {
        method: "POST",
        body: JSON.stringify({ conversation_id: cid, max_emails: 12 }),
      });
      await loadConversation(cid, true);
      await fetchNotificationsAndProfile();
      setNotice(`Gmail alerts scanned ${res.emails_scanned} email(s): ${res.discovered_count} new job(s) added.`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const unreadNotifs = useMemo(() => notifications.filter((n) => !n.read), [notifications]);

  useEffect(() => {
    if (tab !== "chat") return;
    const el = chatScrollRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 140;
    if (nearBottom || sending) {
      endRef.current?.scrollIntoView({ behavior: "smooth" });
    }
  }, [messages.length, sending, tab]);

  const handleChatFileSelect = async (file: File | null | undefined) => {
    if (!file || uploading) return;
    const ext = file.name.split(".").pop()?.toLowerCase() || "";
    if (!["pdf", "docx", "txt"].includes(ext)) {
      setError("Only PDF (.pdf), Word (.docx), and Text (.txt) resumes are supported.");
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setError("Resume file must be 10 MB or smaller.");
      return;
    }

    setError("");
    setUploadConfirmed(null);
    setUploadingFile(file);
    setUploading(true);
    setUploadProgress(5);

    try {
      const cid = await ensureConversation(`Job Search · ${file.name.replace(/\.[^.]+$/, "")}`);
      const res = await uploadResumeWithProgress(
        file,
        Boolean(resume?.id),
        (pct) => setUploadProgress(pct),
        (fn) => {
          cancelUploadRef.current = fn;
        },
        cid
      );
      if (res?.resume?.storage_verified) {
        setUploadConfirmed(res.resume);
        setUploadingFile(null);
        await loadConversation(cid, true);
        notifyWorkflowRefresh();
        if (selRoles.length === 0) setShowPrefCard(true);
      } else {
        setError("Upload could not be verified in Supabase Storage. Please retry.");
      }
    } catch (err: any) {
      setError(err.message || "Upload failed. Please retry.");
    } finally {
      setUploading(false);
      cancelUploadRef.current = null;
    }
  };

  const detachOrRemoveResume = async () => {
    if (!convId || !resume) return;
    await apiFetch(`/api/conversations/${convId}`, {
      method: "PUT",
      body: JSON.stringify({ resume_id: "", workflow_state: { resume_id: "" } }),
    });
    setUploadConfirmed(null);
    await loadConversation(convId, true);
    notifyWorkflowRefresh();
  };

  const runAnalyzeResume = async () => {
    if (!convId) return;
    setBusyKey("analyze");
    setError("");
    try {
      await apiFetch(`/api/resumes/analyze?conversation_id=${encodeURIComponent(convId)}`, { method: "POST" });
      await loadConversation(convId, true);
      setNotice("Resume analyzed cleanly inside this conversation.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const confirmPreferencesAndSearch = async (autoSearch = false) => {
    const roles = customRole.trim() ? Array.from(new Set([...selRoles, customRole.trim()])) : selRoles;
    const locs = customLoc.trim() ? Array.from(new Set([...selLocs, customLoc.trim()])) : selLocs;
    const inds = customIndustry.trim() ? Array.from(new Set([...selIndustries, customIndustry.trim()])) : selIndustries;
    if (!roles.length) {
      setError("Please choose or enter at least one target job role.");
      return;
    }
    const cleanWms = selWorkModes.map((m) => m.trim()).filter((m) => m && m.toLowerCase() !== "any");
    const singleWm = cleanWms.length === 1 ? cleanWms[0].toLowerCase() : "any";
    const composedSalary =
      salaryMin.trim() || salaryMax.trim()
        ? `${salaryMin.trim() || "Open"} - ${salaryMax.trim() || "Open"}`
        : "";
    setBusyKey("prefs");
    setError("");
    try {
      const payload = {
        target_roles: roles,
        skills: resume?.structured_data?.skills || accountPrefs?.skills || [],
        preferred_locations: locs,
        preferred_industries: inds,
        experience_level: selExp,
        work_mode: singleWm,
        work_modes: cleanWms,
        employment_type: (selEmpTypes[0] || "Full-time").toLowerCase(),
        employment_types: selEmpTypes,
        expected_salary: composedSalary,
        salary_min: salaryMin.trim(),
        salary_max: salaryMax.trim(),
        additional_requirements: customKeywords.trim(),
      };
      const cid = convId ? await ensureConversation(`${roles[0]} Jobs`) : "";
      const res = await apiFetch("/api/preferences", {
        method: "PUT",
        body: JSON.stringify({
          ...payload,
          ...(cid ? { conversation_id: cid } : {}),
        }),
      });
      const savedPrefs = res?.preferences || payload;
      accountPrefsRef.current = savedPrefs;
      setAccountPrefs(savedPrefs);
      setPreferences(savedPrefs);
      setSelRoles(savedPrefs.target_roles || roles);
      setSelLocs(savedPrefs.preferred_locations || locs);
      setSelIndustries(savedPrefs.preferred_industries || inds);
      setCustomKeywords(savedPrefs.additional_requirements || customKeywords.trim());
      setCustomRole("");
      setCustomLoc("");
      setCustomIndustry("");
      setShowPrefCard(false);
      if (cid) {
        await loadConversation(cid, true);
      }
      setNotice("Preferences saved cleanly. Type 'Find 20 jobs' anytime to search using these settings.");
      notifyWorkflowRefresh();
      if (autoSearch) {
        await sendCommand("Find 20 jobs", cid || undefined);
      }
    } catch (err: any) {
      setError(err.message || "Could not save preferences.");
    } finally {
      setBusyKey("");
    }
  };

  const cancelActiveCommand = () => {
    chatAbortRef.current?.abort();
    chatAbortRef.current = null;
    sendingRef.current = false;
    setSending(false);
    setNotice("Cancelled active request.");
  };

  // Draft persistence across reconnects / tab switches
  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const saved = sessionStorage.getItem(`cp_draft_${convId || "new"}`) || "";
      if (saved && !command) setCommand(saved);
    } catch {
      // ignore storage errors
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [convId]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    try {
      const k = `cp_draft_${convId || "new"}`;
      if (command) sessionStorage.setItem(k, command);
      else sessionStorage.removeItem(k);
    } catch {
      // ignore storage errors
    }
  }, [command, convId]);

  const sendCommand = async (override?: string, explicitCid?: string) => {
    const text = (override ?? command).trim();
    if (!text || sendingRef.current) return;
    sendingRef.current = true;
    chatAbortRef.current?.abort();
    const ctrl = new AbortController();
    chatAbortRef.current = ctrl;

    setError("");
    setLastFailedCmd("");
    setLiveActivities([]);
    sendStartRef.current = Date.now();
    if (!override) {
      setCommand("");
    }
    const lowCmd = text.toLowerCase();
    const isJobSearchCmd = lowCmd.includes("find") || lowCmd.includes("job") || lowCmd.includes("search");
    if (isJobSearchCmd) {
      setActiveAgentLabel("CareerPilot AI Team (Discovering & Matching)");
      setLastSearchCmd(text);
    } else if (lowCmd.includes("analyze")) setActiveAgentLabel("Resume Analysis Agent");
    else if (lowCmd.includes("research")) setActiveAgentLabel("Company & Referral Researcher");
    else if (lowCmd.includes("customize")) setActiveAgentLabel("Resume Customization Agent");
    else if (lowCmd.includes("outreach") || lowCmd.includes("email")) setActiveAgentLabel("Outreach Agent");
    else if (lowCmd.includes("interview")) setActiveAgentLabel("Interview Coach");
    else if (lowCmd.includes("hr radar") || lowCmd.includes("hiring post")) setActiveAgentLabel("HR Radar Agent");
    else setActiveAgentLabel("CareerPilot Master Orchestrator");

    setSending(true);
    const optimisticId = `u-${Date.now()}`;
    setMessages((prev) => [...prev, { id: optimisticId, role: "user", content: text }]);

    let activityTimer: ReturnType<typeof setInterval> | null = null;
    if (isJobSearchCmd) {
      const pollActs = async () => {
        if (ctrl.signal.aborted) return;
        try {
          const actRes = await apiFetch("/api/activities", { timeoutMs: 8000, retries: 0 });
          if (ctrl.signal.aborted) return;
          const rows = Array.isArray(actRes?.activities) ? actRes.activities : [];
          const cutoff = sendStartRef.current - 5000;
          const recent = rows.filter((a: any) => {
            const ts = Date.parse(a.started_at || "");
            return !Number.isNaN(ts) && ts >= cutoff;
          });
          setLiveActivities(recent);
        } catch {
          // ignore transient poll failures while main /api/chat request runs
        }
      };
      activityTimer = setInterval(pollActs, 1600);
      pollActs();
    }

    try {
      const activeCid = explicitCid || (await ensureConversation(text.slice(0, 42), ctrl.signal));
      const activeCust = customizedResumes.find((c) => c.id === activeCustId);
      const selectedJobForCtx = activeCust?.job_id || ivJobId || jobs.find((j) => j.selected)?.id || "";
      const res = await apiFetch("/api/chat", {
        method: "POST",
        signal: ctrl.signal,
        timeoutMs: 90000,
        body: JSON.stringify({
          command: text,
          conversation_id: activeCid,
          context: {
            conversation_id: activeCid,
            current_stage: tab,
            selected_job_id: selectedJobForCtx,
          },
        }),
      });
      if (ctrl.signal.aborted) return;
      const refreshedSnap = await loadConversation(activeCid, true);
      notifyWorkflowRefresh();
      const searchFailed = Boolean(res?.action_data?.error) || res?.action_data?.search_run?.status === "failed";
      if (searchFailed) {
        setLastFailedCmd(text);
        setError(res?.action_data?.error || res?.action_data?.search_run?.error || "Search failed. Please retry.");
        setTab("chat");
      }
      if (res?.action_data?.search_run) {
        setSearchRun(res.action_data.search_run);
      }
      if (res?.action_data?.intent === "find_jobs" || res?.action_data?.intent === "filter_jobs") {
        const foundCount = Number(res?.action_data?.jobs_count ?? 0);
        const persistedCount = Number(refreshedSnap?.jobs?.length ?? res?.action_data?.jobs?.length ?? 0);
        const isZero = Boolean(res?.action_data?.zero_results) || foundCount === 0 || persistedCount === 0;
        setLastSearchMeta({
          requestedLimit: Number(res?.action_data?.summary_card?.requested_limit || res?.action_data?.batch_summary?.requested_limit || 20),
          excludedCount: Number(res?.action_data?.excluded_jobs?.length || res?.action_data?.batch_summary?.excluded_count || 0),
          zeroResults: isZero,
        });
        // Automatically switch to Jobs ONLY after successful result persistence (stay in Chat on error or 0 results)
        if (!searchFailed && !isZero && foundCount > 0 && persistedCount > 0) {
          setTab("jobs");
          if (typeof window !== "undefined") {
            window.dispatchEvent(new CustomEvent("cp:tab-selected", { detail: { tab: "jobs" } }));
          }
        }
      } else if (res?.action_data?.intent === "hr_radar_discover" || res?.action_data?.intent === "hr_radar_analyze") setTab("hr_radar");
      else if (res?.action_data?.intent === "batch_prepare_top") setTab("tracker");
      else if (res?.action_data?.intent === "research_companies") setTab("contacts");
      else if (res?.action_data?.intent === "customize_resume") setTab("customized");
      else if (res?.action_data?.intent === "prepare_outreach") setTab("outreach");
      else if (res?.action_data?.intent === "interview_prep") setTab("interview");
    } catch (err: any) {
      if (err?.name === "AbortError" || ctrl.signal.aborted) {
        return;
      }
      const errMsg = err?.message || "Request failed.";
      if (!override && text) {
        setCommand(text);
      }
      setLastFailedCmd(text);
      setError(errMsg);
      setTab("chat");
      if (convId) {
        loadConversation(convId, true).catch(() => {});
      }
      if (errMsg.toLowerCase().includes("cannot connect") || errMsg.toLowerCase().includes("timed out")) {
        initializeBackendConnection({ reconnecting: true, force: true }).catch(() => {});
      }
    } finally {
      if (activityTimer) clearInterval(activityTimer);
      if (chatAbortRef.current === ctrl) {
        chatAbortRef.current = null;
      }
      sendingRef.current = false;
      setSending(false);
    }
  };

  const toggleSelectJob = async (jobId: string, nextVal: boolean) => {
    if (!convId) return;
    setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, selected: nextVal } : j)));
    try {
      await apiFetch("/api/jobs/bulk-select", {
        method: "POST",
        body: JSON.stringify({ job_ids: [jobId], selected: nextVal, conversation_id: convId }),
      });
      await loadConversation(convId, true);
    } catch (err: any) {
      setJobs((prev) => prev.map((j) => (j.id === jobId ? { ...j, selected: !nextVal } : j)));
      setError(err?.message || "Could not update job selection.");
    }
  };

  const selectAllSuitable = async () => {
    if (!convId) return;
    const ids = filteredJobs.filter((j) => (j.match_score ?? 0) >= 65).map((j) => j.id);
    if (!ids.length) return;
    await apiFetch("/api/jobs/bulk-select", {
      method: "POST",
      body: JSON.stringify({ job_ids: ids, selected: true, conversation_id: convId }),
    });
    await loadConversation(convId, true);
  };

  const continueWithSelected = async () => {
    if (!convId || selectedJobs.length === 0) return;
    setPreparing(true);
    setError("");
    try {
      await apiFetch("/api/applications/prepare", {
        method: "POST",
        body: JSON.stringify({ job_ids: selectedJobs.map((j) => j.id), conversation_id: convId }),
      });
      await loadConversation(convId, true);
      setTab("contacts");
      setNotice("Researched companies, found public HR/referral contacts, and prepared tailored resumes for each selected job.");
    } catch (err: any) {
      setError(err.message || "Could not prepare selected jobs.");
    } finally {
      setPreparing(false);
    }
  };

  const prepareSingleJob = async (jobId: string) => {
    if (!convId || !jobId) return;
    setBusyKey(`prep-${jobId}`);
    setError("");
    try {
      await apiFetch("/api/applications/prepare", {
        method: "POST",
        body: JSON.stringify({ job_ids: [jobId], conversation_id: convId }),
      });
      await loadConversation(convId, true);
      setNotice("Prepared company research, HR contacts, and customized resume for this job.");
    } catch (err: any) {
      setError(err.message || "Could not prepare application.");
    } finally {
      setBusyKey("");
    }
  };

  const findMoreContactsForJob = async (jobId: string) => {
    if (!convId) return;
    setBusyKey(`more-${jobId}`);
    setError("");
    try {
      await apiFetch("/api/companies/research", {
        method: "POST",
        body: JSON.stringify({ job_ids: [jobId], find_more: true, conversation_id: convId }),
      });
      await loadConversation(convId, true);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const setContactApproval = async (contactId: string, approval_status: "approved" | "rejected") => {
    await apiFetch(`/api/contacts/${contactId}/approval`, {
      method: "PUT",
      body: JSON.stringify({ approval_status }),
    });
    await loadConversation(convId, true);
  };

  const saveContactEmail = async (contactId: string) => {
    const email = (emailInputs[contactId] || "").trim();
    await apiFetch(`/api/contacts/${contactId}/email`, {
      method: "PUT",
      body: JSON.stringify({ email }),
    });
    await loadConversation(convId, true);
  };

  const customizeResumesForSelected = async () => {
    if (!convId || !selectedJobs.length) return;
    setBusyKey("cust-res");
    try {
      await apiFetch("/api/resumes/customize", {
        method: "POST",
        body: JSON.stringify({
          job_ids: selectedJobs.map((j) => j.id),
          resume_id: resume?.id,
          conversation_id: convId,
        }),
      });
      await loadConversation(convId, true);
      setTab("customized");
    } finally {
      setBusyKey("");
    }
  };

  const saveCustomizedEdits = async (r: any) => {
    setBusyKey(`save-r-${r.id}`);
    try {
      const skillsArr = custSkillsDraft.split(",").map((s) => s.trim()).filter(Boolean);
      await apiFetch(`/api/resumes/${r.id}`, {
        method: "PUT",
        body: JSON.stringify({
          structured_data: { ...(r.structured_data || {}), summary: custSummaryDraft, skills: skillsArr },
          summary: custSummaryDraft,
          skills: skillsArr,
        }),
      });
      await loadConversation(convId, true);
      setNotice("Saved customized resume and rebuilt PDF/DOCX.");
    } finally {
      setBusyKey("");
    }
  };

  const approveCustomizedResume = async (rid: string) => {
    await apiFetch(`/api/resumes/${rid}/approve`, { method: "POST" });
    await loadConversation(convId, true);
  };

  const generateColdEmails = async () => {
    if (!convId) return;
    const approved = contacts.filter((c) => c.approval_status === "approved");
    if (!approved.length) {
      setError("Approve at least one HR or referral contact first.");
      return;
    }
    setBusyKey("gen-email");
    setError("");
    try {
      await apiFetch("/api/outreach/generate", {
        method: "POST",
        body: JSON.stringify({ contact_ids: approved.map((c) => c.id), conversation_id: convId }),
      });
      await loadConversation(convId, true);
      setTab("outreach");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const createGmailDraft = async (outreachId: string) => {
    setError("");
    try {
      await apiFetch(`/api/outreach/${outreachId}/gmail-draft`, { method: "POST" });
      await loadConversation(convId, true);
      setNotice("Created Gmail draft with customized resume attached.");
    } catch (err: any) {
      setError(err.message);
    }
  };

  const confirmAndSendEmails = async () => {
    setBusyKey("send-emails");
    setError("");
    try {
      for (const d of confirmSendDrafts) {
        await apiFetch(`/api/outreach/${d.id}/send?confirm=true`, { method: "POST" });
      }
      setNotice(`Sent ${confirmSendDrafts.length} approved email(s) via Gmail.`);
      setConfirmSendDrafts([]);
      await loadConversation(convId, true);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const updateJobStage = async (jobId: string, application_status: string) => {
    await apiFetch(`/api/jobs/${jobId}/status`, {
      method: "PUT",
      body: JSON.stringify({ application_status, conversation_id: convId }),
    });
    await loadConversation(convId, true);
  };

  const generatePrepForJob = async (jobId: string) => {
    if (!convId || !jobId) return;
    setBusyKey(`iv-${jobId}`);
    try {
      await apiFetch("/api/interview/prep-kit", {
        method: "POST",
        body: JSON.stringify({ job_id: jobId, conversation_id: convId }),
      });
      await loadConversation(convId, true);
      setTab("interview");
    } finally {
      setBusyKey("");
    }
  };

  const startMockForJob = async (jobId: string, mode: "mock_technical" | "mock_hr") => {
    if (!convId || !jobId) return;
    setBusyKey(`mk-${jobId}`);
    try {
      await apiFetch("/api/interview/mock/start", {
        method: "POST",
        body: JSON.stringify({ job_id: jobId, mode, conversation_id: convId }),
      });
      await loadConversation(convId, true);
      setIvSection("mock");
    } finally {
      setBusyKey("");
    }
  };

  const submitMockAnswer = async (sessionId: string) => {
    if (!mockAnswer.trim()) return;
    setBusyKey("mk-ans");
    try {
      await apiFetch("/api/interview/mock/answer", {
        method: "POST",
        body: JSON.stringify({ session_id: sessionId, answer: mockAnswer }),
      });
      setMockAnswer("");
      await loadConversation(convId, true);
    } finally {
      setBusyKey("");
    }
  };

  const selectedJobs = useMemo(() => jobs.filter((j) => j.selected), [jobs]);

  const discoverHrRadarNow = async () => {
    setBusyKey("hr-discover");
    setError("");
    try {
      const cid = await ensureConversation("HR Radar Discovery");
      const roleQ = (preferences?.target_roles || selRoles || []).join(" OR ") || "Python Developer OR Data Analyst OR MERN";
      const locQ = (preferences?.preferred_locations || selLocs || [])[0] || "India";
      const res = await apiFetch("/api/hr-radar/discover", {
        method: "POST",
        body: JSON.stringify({ role_query: roleQ, location: locQ, limit: 10, conversation_id: cid }),
      });
      await loadConversation(cid, true);
      setNotice(`HR Radar analyzed ${res.count || 0} publicly indexed LinkedIn hiring/networking post(s).`);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const analyzeCustomHrPost = async () => {
    if (!hrPostInput.trim()) return;
    setBusyKey("hr-analyze");
    setError("");
    try {
      const cid = await ensureConversation("HR Post Analysis");
      await apiFetch("/api/hr-radar/analyze", {
        method: "POST",
        body: JSON.stringify({
          raw_text: hrPostInput.trim(),
          post_url: hrPostUrlInput.trim(),
          conversation_id: cid,
        }),
      });
      setHrPostInput("");
      setHrPostUrlInput("");
      await loadConversation(cid, true);
      setNotice("HR post classified and First Contact Strategy drafts prepared.");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const updateHrRadarApproval = async (postId: string, approval_status: string) => {
    await apiFetch(`/api/hr-radar/${postId}/approval`, {
      method: "PUT",
      body: JSON.stringify({ approval_status }),
    });
    await loadConversation(convId, true);
  };

  const updateOutreachStatusAndReply = async (outreachId: string, status: string) => {
    await apiFetch(`/api/outreach/${outreachId}`, {
      method: "PUT",
      body: JSON.stringify({ status }),
    });
    await loadConversation(convId, true);
  };

  const runAnalyzeHrReply = async (outreachId: string) => {
    const txt = (replyInputs[outreachId] || "").trim();
    if (!txt) return;
    setBusyKey(`reply-${outreachId}`);
    setError("");
    try {
      const res = await apiFetch(`/api/outreach/${outreachId}/analyze-reply`, {
        method: "POST",
        body: JSON.stringify({ reply_text: txt }),
      });
      setReplyAnalysisMap((prev) => ({ ...prev, [outreachId]: res.analysis }));
      await loadConversation(convId, true);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setBusyKey("");
    }
  };

  const filteredJobs = useMemo(() => {
    const out = jobs.filter((j) => {
      if (jobFilter === "remote") {
        if (!`${j.work_mode || ""} ${j.location || ""}`.toLowerCase().includes("remote")) return false;
      } else if (jobFilter === "suitable" && (j.match_score ?? 0) < 65) {
        return false;
      }
      const mb = j.match_breakdown || {};
      const v2 = mb.v2_meta || {};
      const fb = (j.freshness_bucket || v2.freshness_bucket || "").toLowerCase();
      const elig = j.eligibility || v2.eligibility || {};
      const eligCode = elig.eligibility_code || v2.eligibility_code || "";
      const isIneligible = Boolean(mb.mandatory_eligibility_failed) || eligCode === "EXPERIENCE_MANDATORY" || eligCode === "NOT_ELIGIBLE";
      const st = (j.application_status || "").toLowerCase();

      if (freshFilter === "unfiltered") {
        // Show every persisted job in this conversation regardless of <40% score or eligibility gates
      } else if (freshFilter === "skipped") {
        if (!isIneligible && !["rejected", "skipped", "expired"].includes(st) && (j.match_score ?? 0) >= 40) return false;
      } else if (freshFilter === "applied") {
        if (st !== "applied") return false;
      } else {
        // Default Recommended / Active views exclude mandatory 5+yr / ineligible AND Low Relevance (<40%) listings
        if (isIneligible || ((mb.score_calculated !== false) && (j.match_score ?? 0) < 40)) return false;
      }

      if (freshFilter === "24h" && !fb.includes("24 hours")) return false;
      if (freshFilter === "3d" && !(fb.includes("24 hours") || fb.includes("3 days"))) return false;
      if (freshFilter === "7d" && !(fb.includes("24 hours") || fb.includes("3 days") || fb.includes("7 days"))) return false;
      if (freshFilter === "fresher" && !elig.freshers_eligible && !elig.zero_to_one_eligible) return false;
      if (freshFilter === "0_2yr" && !elig.zero_to_two_eligible) return false;
      if (freshFilter === "hybrid" && !`${j.work_mode || ""} ${j.location || ""}`.toLowerCase().includes("hybrid")) return false;
      if (freshFilter === "high_match" && (j.match_score ?? 0) < 70) return false;

      if (jobSearchText.trim()) {
        const k = jobSearchText.toLowerCase();
        const hay = `${j.title || ""} ${j.company || ""} ${j.location || ""} ${(j.required_skills || []).join(" ")}`.toLowerCase();
        if (!hay.includes(k)) return false;
      }
      return true;
    });
    out.sort((a, b) => {
      if (jobSort === "freshness") {
        const ha = a.match_breakdown?.v2_meta?.posted_age_hours ?? 999999;
        const hb = b.match_breakdown?.v2_meta?.posted_age_hours ?? 999999;
        return ha - hb;
      }
      if (jobSort === "eligibility") {
        const ea = (a.eligibility?.freshers_eligible || a.match_breakdown?.v2_meta?.eligibility?.freshers_eligible) ? 0 : 1;
        const eb = (b.eligibility?.freshers_eligible || b.match_breakdown?.v2_meta?.eligibility?.freshers_eligible) ? 0 : 1;
        if (ea !== eb) return ea - eb;
      }
      return (b.match_score ?? 0) - (a.match_score ?? 0);
    });
    return out;
  }, [jobs, jobFilter, freshFilter, jobSort, jobSearchText]);

  const filteredHrPosts = useMemo(() => {
    return hrRadarPosts.filter((p) => {
      const cat = (p.category || "").toUpperCase();
      if (hrFilter === "hiring" && !["ACTIVE_HIRING", "CONFIRMED_OPENING", "FRESHER_HIRING"].includes(cat)) return false;
      if (hrFilter === "fresher" && cat !== "FRESHER_HIRING" && p.eligibility_code !== "FRESHER_ELIGIBLE") return false;
      if (hrFilter === "networking" && !["RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL", "GENERAL_NETWORKING"].includes(cat)) return false;
      if (hrFilter === "referral" && cat !== "REFERRAL_OPPORTUNITY") return false;
      if (hrFilter === "high" && (p.relevance_score ?? 0) < 60) return false;
      const freshLbl = (p.post_freshness || "").toLowerCase();
      if (hrFilter === "24h" && !freshLbl.includes("24 hours")) return false;
      if (hrFilter === "3d" && !freshLbl.includes("24 hours") && !freshLbl.includes("3 days")) return false;
      if (hrFilter === "7d" && !freshLbl.includes("24 hours") && !freshLbl.includes("3 days") && !freshLbl.includes("7 days")) return false;
      if (hrFilter === "dev_hiring") {
        const hay = `${p.job_title || ""} ${p.raw_text || ""}`.toLowerCase();
        if (!/(developer|python|backend|full stack|mern|software engineer|ai\/ml)/.test(hay)) return false;
      }
      return true;
    });
  }, [hrRadarPosts, hrFilter]);

  const groupedTiers = useMemo(() => {
    const getTier = (j: any) => {
      const explicitTier = j.match_breakdown?.india_tier || j.match_breakdown?.v2_meta?.india_tier;
      if (explicitTier) return explicitTier;
      const loc = (j.location || "").toLowerCase();
      if (/india|bangalore|bengaluru|hyderabad|pune|mumbai|delhi|ncr|noida|gurugram|chennai/i.test(loc)) {
        return (j.match_score ?? 0) >= 70 ? "A. Strong India Matches" : "B. Other Relevant Indian Jobs";
      }
      if (/remote/i.test(loc) || /remote/i.test(j.work_mode || "")) return "C. Remote Jobs Open to India";
      return "D. Similar Opportunities";
    };
    const buckets: Record<string, any[]> = {
      "A. Strong India Matches": [],
      "B. Other Relevant Indian Jobs": [],
      "C. Remote Jobs Open to India": [],
      "D. Similar Opportunities": [],
    };
    for (const j of filteredJobs) {
      const k = getTier(j);
      if (buckets[k]) buckets[k].push(j);
      else buckets["D. Similar Opportunities"].push(j);
    }
    return Object.entries(buckets)
      .filter(([, items]) => items.length > 0)
      .map(([key, items]) => ({ key, title: key, items }));
  }, [filteredJobs]);

  const activeCust = customizedResumes.find((r) => r.id === activeCustId) || customizedResumes[0] || null;
  const activeIvPrep = interviews.find((iv) => iv.job_id === ivJobId && iv.mode === "prep_kit") || null;
  const activeIvMock = interviews.find((iv) => iv.job_id === ivJobId && iv.mode?.startsWith("mock_")) || null;
  const approvedContacts = contacts.filter((c) => c.approval_status === "approved");

  const loadAgentTelemetry = useCallback(async () => {
    setLoadingAgents(true);
    try {
      const res = await apiFetch("/api/agents/status");
      setAgentTelemetry(res);
    } catch {
      // keep silent; UI only displays real telemetry when fetched
    } finally {
      setLoadingAgents(false);
    }
  }, []);

  useEffect(() => {
    if (tab === "agents") {
      loadAgentTelemetry();
    }
  }, [tab, loadAgentTelemetry]);

  const tabs: { id: WorkspaceTab; label: string; badge?: number }[] = [
    { id: "chat", label: "Chat" },
    { id: "agents", label: "AI Team" },
    { id: "resume", label: "Resume" },
    { id: "jobs", label: "Jobs", badge: jobs.length },
    { id: "hr_radar", label: "HR Radar", badge: hrRadarPosts.length },
    { id: "contacts", label: "HR & Contacts", badge: selectedJobs.length },
    { id: "customized", label: "Resumes", badge: customizedResumes.length },
    { id: "outreach", label: "Cold Emails", badge: outreachList.length },
    { id: "tracker", label: "Apply & Status", badge: selectedJobs.length },
    { id: "interview", label: "Interview Prep", badge: interviews.length },
  ];

  const composer = (
    <div className="w-full max-w-3xl mx-auto space-y-2">
      {(uploading || uploadingFile || uploadConfirmed || resume) && (
        <div className="rounded-xl border border-[#292929] bg-[#141414] px-3.5 py-2 text-xs">
          {uploading && uploadingFile ? (
            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="text-[#F5F5F5] truncate">
                  Uploading <strong>{uploadingFile.name}</strong> ({formatBytes(uploadingFile.size)})
                </span>
                <div className="flex items-center gap-2">
                  <span className="text-[#E8D27D]">{uploadProgress}%</span>
                  <button type="button" onClick={() => cancelUploadRef.current?.()} className="text-[#A1A1AA] hover:text-[#E28A8A] cursor-pointer">
                    <X className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>
              <div className="h-1.5 w-full rounded-full bg-[#090909] overflow-hidden">
                <div className="h-full bg-[#E8D27D] transition-[width] duration-200 ease-out" style={{ width: `${uploadProgress}%` }} />
              </div>
            </div>
          ) : uploadConfirmed ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[#86B99A] font-medium">
                <CheckCircle2 className="w-3.5 h-3.5" />
                Uploaded successfully: {uploadConfirmed.file_name} ({formatBytes(uploadConfirmed.file_size)}) ·{" "}
                {uploadConfirmed.storage_provider?.includes("supabase") ? "Supabase Storage Verified" : "Verified"}
              </span>
              <div className="flex gap-2">
                <button type="button" onClick={() => fileRef.current?.click()} className="text-[#E8D27D] hover:underline cursor-pointer">Replace</button>
                <button type="button" onClick={detachOrRemoveResume} className="text-[#71717A] hover:text-[#E28A8A] cursor-pointer">Remove</button>
              </div>
            </div>
          ) : resume ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-[#A1A1AA]">
                <CheckCircle2 className="w-3.5 h-3.5 text-[#86B99A]" />
                <span className="text-[#F5F5F5] font-medium">Your current resume is ready.</span>
                <span className="text-[#71717A]">({resume.file_name})</span>
              </span>
              <div className="flex gap-3">
                <button type="button" onClick={() => setShowPrefCard((v) => !v)} className="text-[#A1A1AA] hover:text-[#E8D27D] cursor-pointer">Preferences</button>
                <button type="button" onClick={() => fileRef.current?.click()} className="text-[#E8D27D] hover:underline cursor-pointer">Replace</button>
                <button type="button" onClick={detachOrRemoveResume} className="text-[#71717A] hover:text-[#E28A8A] cursor-pointer">Remove</button>
              </div>
            </div>
          ) : null}
        </div>
      )}

      {messages.length === 0 && tab === "chat" && (
        <div className="flex flex-wrap items-center gap-1.5">
          {QUICK_PROMPT_SUGGESTIONS.map((sugg) => (
            <button
              key={sugg}
              type="button"
              onClick={() => setCommand(sugg)}
              className="px-2.5 py-1 rounded-lg bg-[#141414] hover:bg-[#191919] border border-[#292929] hover:border-[#E8D27D]/45 text-[11px] text-[#A1A1AA] hover:text-[#E8D27D] transition-colors cursor-pointer"
            >
              {sugg}
            </button>
          ))}
        </div>
      )}

      <div className="rounded-2xl bg-[#161616] border border-[#292929] cp-surface-sheen focus-within:border-[#E8D27D]/60 focus-within:shadow-[0_0_0_1px_rgba(232,210,125,0.2)] px-4 py-3 transition-all duration-200">
        <textarea
          rows={2}
          value={command}
          onChange={(e) => setCommand(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey) {
              e.preventDefault();
              sendCommand();
            }
          }}
          placeholder="Message CareerPilot..."
          disabled={sending}
          className="w-full resize-y min-h-[44px] max-h-40 bg-transparent text-xs sm:text-sm text-[#F5F5F5] placeholder:text-[#71717A] focus:outline-none leading-relaxed"
        />
        <div className="flex items-center justify-between pt-2">
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileRef}
              type="file"
              accept=".pdf,.docx,.txt"
              onChange={(e) => {
                handleChatFileSelect(e.target.files?.[0]);
                e.target.value = "";
              }}
              className="hidden"
            />
            <button
              type="button"
              onClick={() => fileRef.current?.click()}
              disabled={uploading}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#222222] cursor-pointer"
            >
              <Paperclip className="w-3.5 h-3.5" />
              <span>{resume ? "Replace Resume" : "Attach Resume"}</span>
            </button>
            <button
              type="button"
              onClick={() => setShowPrefCard((v) => !v)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs text-[#A1A1AA] hover:text-[#E8D27D] hover:bg-[#222222] cursor-pointer"
            >
              <SlidersHorizontal className="w-3.5 h-3.5" />
              <span>Preferences</span>
            </button>
          </div>
          <button
            type="button"
            onClick={() => sendCommand()}
            disabled={sending || !command.trim()}
            aria-label="Send"
            className="w-8 h-8 rounded-full bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] flex items-center justify-center shadow-[0_4px_12px_-4px_rgba(232,210,125,0.5)] transition-all duration-150 active:scale-95 disabled:opacity-35 cursor-pointer"
          >
            {sending ? <Loader2 className="w-4 h-4 animate-spin" /> : <ArrowUp className="w-4 h-4" />}
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="flex-1 flex flex-col h-full min-h-0 overflow-hidden py-3">
      {/* Single Clean Page Header (navigation lives exclusively in the left sidebar) */}
      <div className="flex flex-col gap-2.5 pb-3 border-b border-[#292929] shrink-0">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <span className="text-sm font-semibold text-[#F5F5F5] truncate">
              {tab === "chat"
                ? (conversation?.title || "New Job Search")
                : tab === "resume"
                ? "Resume Profile"
                : tab === "jobs"
                ? "Jobs"
                : tab === "hr_radar"
                ? "HR Radar"
                : tab === "contacts"
                ? "HR & Contacts"
                : tab === "customized"
                ? "Customized Resumes"
                : tab === "outreach"
                ? "Cold Emails"
                : tab === "tracker"
                ? "Apply & Status"
                : tab === "interview"
                ? "Interview Prep"
                : "AI Team"}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {(sending || preparing || busyKey === "analyze") && (
              <button
                type="button"
                onClick={() => setTab("agents")}
                className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] bg-[#28230F] border border-[#E8D27D]/40 text-[#E8D27D] cursor-pointer cp-toast-enter"
              >
                <span className="relative flex h-1.5 w-1.5">
                  <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-[#E8D27D] opacity-75" />
                  <span className="relative inline-flex rounded-full h-1.5 w-1.5 bg-[#E8D27D]" />
                </span>
                <span className="max-w-[160px] truncate">{activeAgentLabel || "AI Agent Working"}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => toggleConversationMonitor(monitor?.interval_minutes || 60)}
              disabled={busyKey === "monitor-toggle"}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] border cursor-pointer ${
                monitor?.enabled
                  ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/40"
                  : "bg-[#141414] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
              }`}
              title="Enable continuous background monitoring for this conversation profile"
            >
              <Radio className="w-3 h-3" />
              <span>{monitor?.enabled ? `Auto-Monitor ON (${monitor.interval_minutes}m)` : "Auto-Monitor OFF"}</span>
            </button>
            <button
              type="button"
              onClick={runConversationMonitorNow}
              disabled={busyKey === "monitor-run"}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] bg-[#141414] border border-[#292929] text-[#A1A1AA] hover:text-[#E8D27D] cursor-pointer"
            >
              {busyKey === "monitor-run" ? <Loader2 className="w-3 h-3 animate-spin" /> : <RefreshCw className="w-3 h-3" />}
              <span>Check Now</span>
            </button>
            <button
              type="button"
              onClick={syncGmailAlertsIntoChat}
              disabled={busyKey === "gmail-alerts"}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] bg-[#141414] border border-[#292929] text-[#A1A1AA] hover:text-[#E8D27D] cursor-pointer"
              title="Scan connected Gmail for LinkedIn/Naukri/Indeed/Internshala job alerts"
            >
              {busyKey === "gmail-alerts" ? <Loader2 className="w-3 h-3 animate-spin" /> : <Mail className="w-3 h-3" />}
              <span>Sync Alerts</span>
            </button>
            <div className="relative">
              <button
                type="button"
                onClick={() => setShowNotifPanel((v) => !v)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-[11px] bg-[#141414] border border-[#292929] text-[#F5F5F5] cursor-pointer"
              >
                <Bell className={`w-3 h-3 ${unreadNotifs.length > 0 ? "text-[#E8D27D]" : "text-[#A1A1AA]"}`} />
                {unreadNotifs.length > 0 && (
                  <span className="px-1.5 rounded-full bg-[#E8D27D] text-[#090909] font-semibold text-[10px]">
                    {unreadNotifs.length}
                  </span>
                )}
              </button>
              {showNotifPanel && (
                <div className="absolute right-0 mt-2 w-80 max-h-96 overflow-y-auto rounded-xl bg-[#141414] border border-[#292929] cp-surface-sheen cp-modal-enter p-3 z-40 space-y-2 shadow-xl">
                  <div className="flex items-center justify-between pb-1.5 border-b border-[#292929] text-xs">
                    <span className="font-semibold text-[#F5F5F5]">Instant Job Notifications</span>
                    <button
                      type="button"
                      onClick={async () => {
                        await apiFetch("/api/notifications/read-all", { method: "POST" });
                        fetchNotificationsAndProfile();
                      }}
                      className="text-[11px] text-[#E8D27D] hover:underline cursor-pointer"
                    >
                      Mark all read
                    </button>
                  </div>
                  {notifications.length === 0 ? (
                    <p className="text-[11px] text-[#71717A] py-3 text-center">No notifications yet.</p>
                  ) : (
                    notifications.slice(0, 8).map((n) => (
                      <div key={n.id} className={`p-2.5 rounded-lg border text-[11px] space-y-1 ${n.read ? "bg-[#101010] border-[#292929]" : "bg-[#191919] border-[#E8D27D]/35"}`}>
                        <div className="font-semibold text-[#F5F5F5]">{n.title}</div>
                        <p className="text-[#A1A1AA] whitespace-pre-wrap leading-snug">{n.message}</p>
                        <div className="flex items-center justify-between pt-1">
                          {n.action_url && n.action_url.startsWith("http") && (
                            <a href={n.action_url} target="_blank" rel="noreferrer" className="text-[#E8D27D] hover:underline">
                              Official Link →
                            </a>
                          )}
                          {!n.read && (
                            <button
                              type="button"
                              onClick={async () => {
                                await apiFetch(`/api/notifications/${n.id}/read`, { method: "POST" });
                                fetchNotificationsAndProfile();
                              }}
                              className="text-[#86B99A] hover:underline cursor-pointer"
                            >
                              Mark read
                            </button>
                          )}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          </div>
        </div>

      </div>

      {/* Non-Blocking Render Free Sleep / Reconnect & Background Restoration Banners */}
      {(connSnap.state === "connecting" ||
        connSnap.state === "reconnecting" ||
        (connSnap.state === "failed" && connSnap.failureKind === "cold_start")) && (
        <div className="mt-3 p-3 rounded-xl bg-[#18160E] border border-[#E8D27D]/30 text-xs text-[#E8D27D] flex flex-wrap items-center justify-between gap-2 cp-toast-enter">
          <div className="flex items-start gap-2 max-w-2xl">
            <Clock className="w-4 h-4 shrink-0 mt-0.5 text-[#E8D27D]" />
            <span className="leading-relaxed">
              CareerPilot AI is running on a free hosting plan. The backend may take a little longer to wake up after inactivity. Your dashboard is ready — please give it a moment while we reconnect.
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <span className="text-[11px] text-[#A1A1AA]">
              {connSnap.state === "reconnecting" ? "Reconnecting..." : connSnap.state === "failed" ? "Waiting to reconnect" : "Waking up..."}
            </span>
            <button
              type="button"
              onClick={() => initializeBackendConnection({ reconnecting: true, force: true })}
              className="px-2.5 py-1 rounded-lg bg-[#28230F] border border-[#E8D27D]/40 text-[#E8D27D] text-[11px] font-medium cursor-pointer"
            >
              Reconnect
            </button>
          </div>
        </div>
      )}

      {connSnap.state === "failed" && connSnap.failureKind !== "cold_start" && (
        <div className="mt-3 p-3 rounded-xl bg-[#261616] border border-[#492727] text-xs text-[#E28A8A] flex flex-wrap items-center justify-between gap-2 cp-toast-enter">
          <span>{connSnap.error || "Unable to connect to the backend right now."}</span>
          <button
            type="button"
            onClick={() => initializeBackendConnection({ reconnecting: true, force: true })}
            className="px-2.5 py-1 rounded-lg bg-[#28230F] border border-[#E8D27D]/40 text-[#E8D27D] text-[11px] font-medium cursor-pointer shrink-0"
          >
            Reconnect
          </button>
        </div>
      )}

      {restoringHistory && !restoreDismissed && (
        <div className="mt-2 h-9 sm:h-10 px-3 rounded-lg bg-[#141414]/90 border border-[#292929] text-xs text-[#A1A1AA] flex items-center justify-between gap-2 cp-toast-enter">
          <div className="flex items-center gap-2 min-w-0">
            <Loader2 className="w-3.5 h-3.5 text-[#E8D27D] animate-spin shrink-0" />
            <span className="truncate">Restoring workspace… Free hosting may take a moment.</span>
          </div>
          <button
            type="button"
            onClick={() => setRestoreDismissed(true)}
            aria-label="Dismiss restoring notice"
            className="p-1 rounded text-[#71717A] hover:text-[#F5F5F5] shrink-0 cursor-pointer"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}

      {restoreError && !restoringHistory && !restoreDismissed && (
        <div className="mt-2 min-h-[38px] px-3 py-1.5 rounded-lg bg-[#261616] border border-[#492727] text-xs text-[#E28A8A] flex items-center justify-between gap-2 cp-toast-enter">
          <span className="truncate">{restoreError}</span>
          <div className="flex items-center gap-1.5 shrink-0">
            <button
              type="button"
              onClick={() => loadConversation(convId || undefined)}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-[#28230F] border border-[#E8D27D]/40 text-[11px] font-medium text-[#E8D27D] cursor-pointer"
            >
              <RefreshCw className="w-3 h-3" /> Retry
            </button>
            <button
              type="button"
              onClick={() => setRestoreDismissed(true)}
              aria-label="Dismiss restore error"
              className="p-0.5 text-[#E28A8A]/80 hover:text-[#E28A8A] cursor-pointer"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}

      {error && (
        <div className="mt-3 p-3 rounded-xl bg-[#261616] border border-[#492727] text-xs text-[#E28A8A] flex items-center justify-between gap-2 cp-toast-enter">
          <span>{error}</span>
          <div className="flex items-center gap-2 shrink-0">
            {lastFailedCmd && (
              <button
                type="button"
                onClick={() => sendCommand(lastFailedCmd, convId || undefined)}
                className="px-2.5 py-1 rounded bg-[#28230F] border border-[#E8D27D]/40 text-[#E8D27D] text-[11px] font-medium cursor-pointer"
              >
                Retry
              </button>
            )}
            <button type="button" onClick={() => { setError(""); setLastFailedCmd(""); }} className="cursor-pointer">
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>
      )}
      {notice && (
        <div className="mt-3 p-3 rounded-xl bg-[#28230F] border border-[#E8D27D]/30 text-xs text-[#E8D27D] flex items-center justify-between cp-toast-enter">
          <span>{notice}</span>
          <button type="button" onClick={() => setNotice("")} className="cursor-pointer"><X className="w-3.5 h-3.5" /></button>
        </div>
      )}

      {/* Expanded Conversational Job Preferences Drawer */}
      {showPrefCard && (
        <div className="mt-3 rounded-2xl border border-[#E8D27D]/35 bg-[#141414] cp-surface-sheen cp-modal-enter p-4 space-y-3.5 max-h-[55vh] overflow-y-auto">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[#F5F5F5]">Job Search Preferences</h2>
              <p className="text-[11px] text-[#71717A]">Saved to your Supabase profile and used automatically for searches and your smart prompt.</p>
            </div>
            <div className="flex items-center gap-3">
              <Link href="/preferences" className="text-[11px] text-[#E8D27D] hover:underline">
                Full Preferences Page →
              </Link>
              <button type="button" onClick={() => setShowPrefCard(false)} className="text-[#71717A] cursor-pointer"><X className="w-4 h-4" /></button>
            </div>
          </div>

          <div className="relative">
            <Search className="w-3.5 h-3.5 text-[#71717A] absolute left-3 top-2" />
            <input
              value={prefSearch}
              onChange={(e) => setPrefSearch(e.target.value)}
              placeholder="Filter roles, industries, or cities..."
              className="w-full pl-8 pr-3 py-1.5 rounded-lg bg-[#101010] border border-[#292929] text-xs text-[#F5F5F5] placeholder-[#71717A] focus:border-[#E8D27D] focus:outline-none"
            />
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] uppercase tracking-wider text-[#A1A1AA]">Roles</p>
            <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto">
              {ALL_PRESET_ROLES.filter((r) => !prefSearch.trim() || r.toLowerCase().includes(prefSearch.toLowerCase())).map((r) => (
                <button
                  key={r}
                  type="button"
                  onClick={() => setSelRoles((p) => (p.includes(r) ? p.filter((x) => x !== r) : [...p, r]))}
                  className={`px-2.5 py-1 rounded-full text-xs border cursor-pointer ${
                    selRoles.includes(r) ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/50" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
                  }`}
                >
                  {r}
                </button>
              ))}
              <input
                value={customRole}
                onChange={(e) => setCustomRole(e.target.value)}
                placeholder="+ Custom role"
                className="px-3 py-1 rounded-full text-xs bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] w-32 focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] uppercase tracking-wider text-[#A1A1AA]">Industries (Optional)</p>
            <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
              {INDUSTRY_OPTIONS.filter((i) => !prefSearch.trim() || i.toLowerCase().includes(prefSearch.toLowerCase())).map((ind) => (
                <button
                  key={ind}
                  type="button"
                  onClick={() => setSelIndustries((p) => (p.includes(ind) ? p.filter((x) => x !== ind) : [...p, ind]))}
                  className={`px-2.5 py-1 rounded-full text-xs border cursor-pointer ${
                    selIndustries.includes(ind) ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/50" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
                  }`}
                >
                  {ind}
                </button>
              ))}
              <input
                value={customIndustry}
                onChange={(e) => setCustomIndustry(e.target.value)}
                placeholder="+ Custom industry"
                className="px-3 py-1 rounded-full text-xs bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] w-32 focus:outline-none"
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <p className="text-[11px] uppercase tracking-wider text-[#A1A1AA]">Locations</p>
            <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
              {LOCATION_OPTIONS.filter((l) => !prefSearch.trim() || l.toLowerCase().includes(prefSearch.toLowerCase())).map((l) => (
                <button
                  key={l}
                  type="button"
                  onClick={() => setSelLocs((p) => (p.includes(l) ? p.filter((x) => x !== l) : [...p, l]))}
                  className={`px-2.5 py-1 rounded-full text-xs border cursor-pointer ${
                    selLocs.includes(l) ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/50" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
                  }`}
                >
                  {l}
                </button>
              ))}
              <input
                value={customLoc}
                onChange={(e) => setCustomLoc(e.target.value)}
                placeholder="+ Other city"
                className="px-3 py-1 rounded-full text-xs bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] w-28 focus:outline-none"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-xs">
            <div className="flex flex-wrap gap-1">
              {EXPERIENCE_OPTIONS.map((ex) => (
                <button key={ex.id} type="button" onClick={() => setSelExp(ex.id)} className={`px-2 py-1 rounded border cursor-pointer ${selExp === ex.id ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/45" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"}`}>{ex.label}</button>
              ))}
            </div>
            <div className="flex flex-wrap gap-1">
              {WORK_MODE_OPTIONS.map((m) => {
                const isAny = m.id === "any";
                const active = isAny
                  ? selWorkModes.length === 0
                  : selWorkModes.some((x) => x.toLowerCase() === m.id || x.toLowerCase() === m.label.toLowerCase());
                return (
                  <button
                    key={m.id}
                    type="button"
                    onClick={() => {
                      if (isAny) setSelWorkModes([]);
                      else setSelWorkModes((p) => (active ? p.filter((x) => x.toLowerCase() !== m.id && x.toLowerCase() !== m.label.toLowerCase()) : [...p, m.label]));
                    }}
                    className={`px-2 py-1 rounded border cursor-pointer ${active ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/45" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"}`}
                  >
                    {m.label}
                  </button>
                );
              })}
            </div>
            <div className="flex flex-wrap gap-1">
              {EMPLOYMENT_TYPE_OPTIONS.map((jt) => {
                const active = selEmpTypes.some((x) => x.toLowerCase() === jt.id || x.toLowerCase() === jt.label.toLowerCase());
                return (
                  <button
                    key={jt.id}
                    type="button"
                    onClick={() => setSelEmpTypes((p) => (active ? p.filter((x) => x.toLowerCase() !== jt.id && x.toLowerCase() !== jt.label.toLowerCase()) : [...p, jt.label]))}
                    className={`px-2 py-1 rounded border cursor-pointer ${active ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/45" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"}`}
                  >
                    {jt.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5 text-xs">
            <input
              value={salaryMin}
              onChange={(e) => setSalaryMin(e.target.value)}
              placeholder="Min Salary (optional, e.g. 4 LPA)"
              className="px-3 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] placeholder-[#71717A] focus:outline-none"
            />
            <input
              value={salaryMax}
              onChange={(e) => setSalaryMax(e.target.value)}
              placeholder="Max Salary (optional, e.g. 12 LPA)"
              className="px-3 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] placeholder-[#71717A] focus:outline-none"
            />
            <input
              value={customKeywords}
              onChange={(e) => setCustomKeywords(e.target.value)}
              placeholder="Custom keywords (e.g. FastAPI, LangChain, SQL)"
              className="px-3 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5] placeholder-[#71717A] focus:outline-none"
            />
          </div>

          <div className="flex flex-wrap justify-end gap-2 pt-2 border-t border-[#292929]">
            <SecondaryButton onClick={() => confirmPreferencesAndSearch(false)} disabled={busyKey === "prefs"}>
              Save Preferences
            </SecondaryButton>
            <PrimaryButton onClick={() => confirmPreferencesAndSearch(true)} disabled={busyKey === "prefs" || sending}>
              <Sparkles className="w-3.5 h-3.5" /> Save &amp; Find 20 Jobs
            </PrimaryButton>
          </div>
        </div>
      )}

      {/* TAB CONTENT AREA — Dashboard always renders immediately without waiting for backend/restoration */}
      <div ref={chatScrollRef} className="flex-1 min-h-0 overflow-y-auto py-4 space-y-5">
        {tab === "chat" ? (
          messages.length === 0 && !sending ? (
            <div className="flex flex-col items-center justify-center py-6 sm:py-10 space-y-6 cp-msg-enter">
              <div className="text-center space-y-3 max-w-2xl">
                <div className="flex justify-center">
                  <CareerPilotEmblem size="lg" active={uploading || busyKey === "analyze"} />
                </div>
                <div className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full bg-[#141414] border border-[#292929] text-[10px] tracking-wider uppercase text-[#E8D27D]">
                  <span
                    className={`w-1.5 h-1.5 rounded-full ${
                      connSnap.state === "connected" ? "bg-[#86B99A]" : "bg-[#E8D27D] animate-pulse"
                    }`}
                  />
                  <span>
                    {connSnap.state === "connected"
                      ? `Master Orchestrator · AI Provider: ${connSnap.aiProviderLabel} (${connSnap.aiStatus === "connected" ? "Connected" : "Disconnected"})`
                      : "CareerPilot Workspace Ready"}
                  </span>
                </div>
                <h1 className="text-2xl sm:text-3xl font-semibold tracking-tight text-[#F5F5F5]">
                  Find your next opportunity with CareerPilot AI
                </h1>
                <p className="text-xs sm:text-sm text-[#A1A1AA] leading-relaxed">
                  Upload your resume and tell us what kind of opportunity you&apos;re looking for.
                </p>
              </div>
              <div className="flex flex-wrap justify-center gap-2.5 max-w-3xl">
                {[
                  {
                    label: "Upload Resume",
                    badge: resume?.file_name || (accountHasResume ? accountResumeName || "Uploaded" : ""),
                    fn: () => fileRef.current?.click(),
                    icon: Upload,
                  },
                  {
                    label: "Set Preferences",
                    badge:
                      (preferences?.target_roles?.length || accountPrefs?.target_roles?.length)
                        ? `${(preferences?.target_roles || accountPrefs?.target_roles).length} roles saved`
                        : "",
                    fn: () => setShowPrefCard((v) => !v),
                    icon: SlidersHorizontal,
                  },
                  { label: "Find 20 Python Jobs", fn: () => sendCommand("@CareerPilot Find 20 Python jobs"), icon: Briefcase },
                  { label: "Find Remote AI/ML Jobs", fn: () => sendCommand("@CareerPilot Find remote AI/ML jobs"), icon: Sparkles },
                  { label: "Analyze Resume", fn: () => sendCommand("@CareerPilot analyze my resume"), icon: FileText },
                  { label: "Inspect AI Team", fn: () => setTab("agents"), icon: Cpu },
                ].map((q) => {
                  const Icon = q.icon;
                  return (
                    <button
                      key={q.label}
                      type="button"
                      onClick={q.fn}
                      className="inline-flex items-center gap-2 px-4 py-2.5 rounded-full bg-[#141414] hover:bg-[#191919] border border-[#292929] hover:border-[#E8D27D]/45 hover:-translate-y-0.5 text-xs text-[#F5F5F5] transition-all duration-150 active:scale-[0.98] cursor-pointer"
                    >
                      <Icon className="w-3.5 h-3.5 text-[#E8D27D]" />
                      <span>{q.label}</span>
                      {q.badge && (
                        <span className="px-1.5 py-0.5 rounded-full bg-[#121D16] border border-[#86B99A]/35 text-[10px] text-[#86B99A]">
                          {q.badge}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="space-y-5 max-w-3xl mx-auto">
              {resume && (
                <div className="flex items-center justify-between px-3.5 py-2.5 rounded-xl bg-[#141414] border border-[#292929] cp-surface-sheen text-xs cp-msg-enter">
                  <div className="flex items-center gap-2 text-[#A1A1AA] truncate">
                    <FileCheck2 className="w-3.5 h-3.5 text-[#86B99A] shrink-0" />
                    <span>Attached Resume: <strong className="text-[#F5F5F5]">{resume.file_name}</strong></span>
                  </div>
                  <button type="button" onClick={() => setTab("resume")} className="text-[11px] text-[#E8D27D] hover:underline shrink-0 cursor-pointer">
                    View Analysis
                  </button>
                </div>
              )}
              {hasMoreMessages && (
                <div className="text-center">
                  <button
                    type="button"
                    onClick={loadOlderMessages}
                    disabled={loadingOlder}
                    className="px-3 py-1 rounded-full bg-[#141414] border border-[#292929] text-[11px] text-[#E8D27D] hover:border-[#E8D27D]/40 cursor-pointer disabled:opacity-50"
                  >
                    {loadingOlder ? "Loading older messages..." : "Load earlier messages"}
                  </button>
                </div>
              )}
              {messages.map((m) => (
                <div key={m.id} className={`flex cp-msg-enter ${m.role === "user" ? "justify-end" : "items-start gap-3"}`}>
                  {m.role === "user" ? (
                    <div className="max-w-[82%] rounded-2xl px-4 py-2.5 bg-[#191919] border border-[#292929] cp-surface-sheen text-sm text-[#F5F5F5]">
                      {m.content}
                    </div>
                  ) : (
                    <>
                      <CareerPilotEmblem size="xs" interactive={false} className="mt-0.5" />
                      <div className="flex-1 min-w-0 space-y-2">
                        <SimpleMarkdown text={m.content} />
                      </div>
                    </>
                  )}
                </div>
              ))}
              {!sending && searchRun && searchRun.status === "completed" && Number(searchRun.results_count || 0) > 0 && (
                <div className="rounded-xl border border-[#86B99A]/30 bg-[#141414] cp-surface-sheen p-4 space-y-3 cp-msg-enter">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-[#86B99A]">
                      <CheckCircle2 className="w-4 h-4 shrink-0" />
                      <span>Your job search is complete!</span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setTab("jobs")}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] text-xs font-semibold cursor-pointer transition-colors"
                    >
                      <span>View Jobs →</span>
                    </button>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-[11px]">
                    <div className="p-2 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#71717A]">Saved Jobs</div>
                      <div className="text-sm font-semibold text-[#F5F5F5]">{searchRun.results_count}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#71717A]">Strong / Excellent</div>
                      <div className="text-sm font-semibold text-[#86B99A]">{searchRun.strong_matches ?? 0}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#71717A]">Good Matches</div>
                      <div className="text-sm font-semibold text-[#E8D27D]">{searchRun.good_matches ?? 0}</div>
                    </div>
                    <div className="p-2 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[#71717A]">HR Signals</div>
                      <div className="text-sm font-semibold text-[#F5F5F5]">{searchRun.hr_signals ?? 0}</div>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[#A1A1AA]">
                    {searchRun.location && <span>Location: <strong className="text-[#F5F5F5]">{searchRun.location}</strong></span>}
                    {searchRun.resume_filename && <span>Resume: <strong className="text-[#F5F5F5]">{searchRun.resume_filename} (v{searchRun.resume_version || 1})</strong></span>}
                    {Array.isArray(searchRun.skills_used) && searchRun.skills_used.length > 0 && (
                      <span>Skills: <strong className="text-[#F5F5F5]">{searchRun.skills_used.slice(0, 6).join(", ")}</strong></span>
                    )}
                  </div>
                </div>
              )}
              {!sending && searchRun && searchRun.status === "failed" && (
                <div className="rounded-xl border border-[#E28A8A]/35 bg-[#191212] p-4 flex flex-wrap items-center justify-between gap-3 cp-msg-enter">
                  <div className="space-y-0.5 text-xs min-w-0">
                    <div className="font-semibold text-[#E28A8A]">Search interrupted — retry available</div>
                    <p className="text-[#A1A1AA] text-[11px]">
                      {searchRun.error || "The previous search could not complete. Your saved jobs and resume are safe."}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => sendCommand(searchRun.command || "Find 20 jobs", convId || undefined)}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] text-xs font-semibold cursor-pointer shrink-0"
                  >
                    <RefreshCw className="w-3.5 h-3.5" />
                    <span>Retry Search</span>
                  </button>
                </div>
              )}
              {!sending && searchRun && searchRun.status === "running" && Array.isArray(searchRun.stages) && (
                <div className="rounded-xl border border-[#E8D27D]/30 bg-[#141414] p-3.5 space-y-2 cp-msg-enter">
                  <div className="flex items-center justify-between gap-2 text-xs font-medium text-[#E8D27D]">
                    <span className="inline-flex items-center gap-2">
                      <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      <span>Search in progress...</span>
                    </span>
                    <button
                      type="button"
                      onClick={() => convId && loadConversation(convId, true)}
                      className="text-[11px] text-[#A1A1AA] hover:text-[#E8D27D] cursor-pointer"
                    >
                      Refresh status
                    </button>
                  </div>
                  <div className="space-y-1 text-[11px]">
                    {searchRun.stages.filter((st: any) => st.status !== "pending").map((st: any) => (
                      <div key={st.key} className="flex items-center justify-between gap-2 text-[#A1A1AA]">
                        <span>{st.label}</span>
                        <span className={st.status === "completed" ? "text-[#86B99A]" : st.status === "failed" ? "text-[#E28A8A]" : "text-[#E8D27D]"}>
                          {st.status}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
              {sending && (
                <div className="rounded-xl border border-[#E8D27D]/30 bg-[#141414] cp-surface-sheen p-4 space-y-3 cp-msg-enter">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5 text-xs text-[#E8D27D] font-medium">
                      <CareerPilotEmblem size="xs" active interactive={false} />
                      <span>{activeAgentLabel}</span>
                    </div>
                    <div className="flex items-center gap-2.5">
                      <div className="flex items-center gap-1 pr-1" aria-hidden="true">
                        <span className="w-1.5 h-1.5 rounded-full bg-[#E8D27D] cp-typing-dot" />
                        <span className="w-1.5 h-1.5 rounded-full bg-[#E8D27D] cp-typing-dot" style={{ animationDelay: "180ms" }} />
                        <span className="w-1.5 h-1.5 rounded-full bg-[#E8D27D] cp-typing-dot" style={{ animationDelay: "360ms" }} />
                      </div>
                      <button
                        type="button"
                        onClick={cancelActiveCommand}
                        className="px-2 py-0.5 rounded bg-[#191919] border border-[#292929] hover:border-[#E28A8A]/40 text-[11px] text-[#A1A1AA] hover:text-[#E28A8A] cursor-pointer"
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                  {activeAgentLabel.includes("CareerPilot AI Team") ? (
                    <div className="space-y-1.5 text-[11px]">
                      {(() => {
                        const initAct = liveActivities.find((a) => a.agent_name === "CareerPilot" && !String(a.command || "").includes("Preparing shortlist"));
                        const hunterAct = liveActivities.find((a) => a.agent_name === "Job Hunter");
                        const matcherAct = liveActivities.find((a) => a.agent_name === "Job Matcher");
                        const shortlistAct = liveActivities.find((a) => a.agent_name === "CareerPilot" && String(a.command || "").includes("Preparing shortlist"));
                        const stageRows = [
                          {
                            label: "Initializing CareerPilot AI Team",
                            status: initAct?.status === "completed" ? "completed" : "running",
                            detail: initAct?.summary || "Loading preferences & context",
                          },
                          {
                            label: "Job Hunter discovering opportunities & searching sources",
                            status: hunterAct?.status === "completed" ? "completed" : hunterAct ? "running" : "pending",
                            detail: hunterAct?.summary || "Querying LinkedIn, Greenhouse, Lever, Ashby & remote boards",
                          },
                          {
                            label: "Removing duplicates & checking eligibility",
                            status: hunterAct?.status === "completed" ? "completed" : "pending",
                            detail: hunterAct?.status === "completed" ? hunterAct.summary : "Waiting for source results",
                          },
                          {
                            label: "Job Matcher scoring & ranking against uploaded resume",
                            status: matcherAct?.status === "completed" ? "completed" : matcherAct ? "running" : "pending",
                            detail: matcherAct?.summary || "Waiting for discovered listings",
                          },
                          {
                            label: "Preparing shortlist & HR signals",
                            status: shortlistAct?.status === "completed" ? "completed" : shortlistAct ? "running" : "pending",
                            detail: shortlistAct?.summary || "Awaiting ranking completion",
                          },
                        ];
                        return stageRows.map((st) => (
                          <div key={st.label} className="flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-[#101010] border border-[#242424]">
                            <div className="flex items-center gap-2 min-w-0">
                              {st.status === "completed" ? (
                                <CheckCircle2 className="w-3.5 h-3.5 text-[#86B99A] shrink-0" />
                              ) : st.status === "running" ? (
                                <Loader2 className="w-3.5 h-3.5 text-[#E8D27D] animate-spin shrink-0" />
                              ) : (
                                <span className="w-2 h-2 rounded-full bg-[#3A3A3A] mx-0.5 shrink-0" />
                              )}
                              <span className={`truncate ${st.status === "completed" ? "text-[#86B99A]" : st.status === "running" ? "text-[#F5F5F5] font-medium" : "text-[#71717A]"}`}>
                                {st.label}
                              </span>
                            </div>
                            <span className="text-[10px] text-[#71717A] shrink-0 hidden sm:inline max-w-[210px] truncate">{st.detail}</span>
                          </div>
                        ));
                      })()}
                    </div>
                  ) : (
                    <div className="space-y-2">
                      <div className="h-3 w-4/5 rounded cp-skeleton-shimmer" />
                      <div className="h-3 w-3/5 rounded cp-skeleton-shimmer" />
                    </div>
                  )}
                </div>
              )}
              <div ref={endRef} />
            </div>
          )
        ) : tab === "agents" ? (
          <div className="space-y-4 cp-msg-enter">
            <div className="rounded-xl border border-[#292929] bg-[#141414] cp-surface-sheen p-4 flex flex-wrap items-center justify-between gap-3">
              <div>
                <h2 className="text-sm font-semibold text-[#F5F5F5]">Six Specialized Agents + Master Orchestrator</h2>
                <p className="text-xs text-[#A1A1AA] mt-0.5">
                  Real live coordination state from your backend agents. Active tasks illuminate in real time.
                </p>
              </div>
              <SecondaryButton onClick={loadAgentTelemetry} disabled={loadingAgents}>
                <RefreshCw className={`w-3.5 h-3.5 ${loadingAgents ? "animate-spin text-[#E8D27D]" : ""}`} />
                <span>Refresh Status</span>
              </SecondaryButton>
            </div>
            {agentTelemetry ? (
              <AgentConstellation
                orchestrator={agentTelemetry.orchestrator}
                agents={agentTelemetry.agents || []}
                workflow={agentTelemetry.workflow || []}
                liveWorkingLabel={sending ? activeAgentLabel : preparing ? "Company & Referral Researcher" : ""}
                compact
              />
            ) : (
              <div className="space-y-3">
                <div className="h-24 rounded-xl border border-[#292929] cp-skeleton-shimmer" />
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                  {[1, 2, 3].map((k) => (
                    <div key={k} className="h-36 rounded-xl border border-[#292929] cp-skeleton-shimmer" />
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : tab === "resume" ? (
          <div className="space-y-4 cp-msg-enter">
            <div className="rounded-xl border border-[#292929] bg-[#141414] cp-surface-sheen p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
              <div>
                <h2 className="text-sm font-semibold text-[#F5F5F5]">
                  {resume ? resume.file_name : "No resume attached to this conversation"}
                </h2>
                <p className="text-xs text-[#A1A1AA] mt-1">
                  {resume
                    ? `${resume.file_type?.toUpperCase()} · ${formatBytes(resume.file_size)} · ${
                        resume.storage_provider?.includes("supabase") ? "Supabase Storage Verified" : "Verified"
                      }`
                    : "Upload a PDF or DOCX resume to start analysis and job matching for this chat."}
                </p>
              </div>
              <div className="flex flex-wrap gap-2">
                <SecondaryButton onClick={() => fileRef.current?.click()}>
                  <Upload className="w-3.5 h-3.5 text-[#E8D27D]" />
                  <span>{resume ? "Replace Resume" : "Upload PDF/DOCX/TXT"}</span>
                </SecondaryButton>
                {resume && (
                  <>
                    <SecondaryButton
                      onClick={() => downloadProtectedFile(`/api/resumes/${resume.id}/download?fmt=${resume.file_type || "pdf"}`, resume.file_name)}
                    >
                      <Download className="w-3.5 h-3.5" /> Original
                    </SecondaryButton>
                    <PrimaryButton onClick={runAnalyzeResume} disabled={busyKey === "analyze"}>
                      {busyKey === "analyze" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <FileCheck2 className="w-3.5 h-3.5" />}
                      <span>{busyKey === "analyze" ? "Analyzing..." : "Analyze Resume"}</span>
                    </PrimaryButton>
                  </>
                )}
              </div>
            </div>

            {resume && (
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs">
                <div className="p-3 rounded-xl bg-[#141414] border border-[#292929]">
                  <div className="text-[10px] text-[#71717A]">Upload Status</div>
                  <div className="font-medium text-[#86B99A] mt-0.5">Upload successful</div>
                </div>
                <div className="p-3 rounded-xl bg-[#141414] border border-[#292929]">
                  <div className="text-[10px] text-[#71717A]">Extraction Status</div>
                  <div className={`font-medium mt-0.5 ${
                    (resume.extraction_status || resume.structured_data?._file_meta?.extraction_status) === "failed"
                      ? "text-[#E28A8A]"
                      : (resume.extraction_status || resume.structured_data?._file_meta?.extraction_status) === "partial"
                      ? "text-[#DDBB72]"
                      : "text-[#86B99A]"
                  }`}>
                    {(resume.extraction_status || resume.structured_data?._file_meta?.extraction_status) === "failed"
                      ? "Extraction failed"
                      : (resume.extraction_status || resume.structured_data?._file_meta?.extraction_status) === "partial"
                      ? "Extraction partially successful"
                      : "Extraction successful"}
                  </div>
                </div>
                <div className="p-3 rounded-xl bg-[#141414] border border-[#292929]">
                  <div className="text-[10px] text-[#71717A]">Inferred Target Roles</div>
                  <div className="font-medium text-[#E8D27D] mt-0.5 truncate">
                    {((resume.inferred_roles || resume.structured_data?._file_meta?.inferred_roles) || []).slice(0, 3).join(", ") || "Pending analysis"}
                  </div>
                </div>
              </div>
            )}

            {busyKey === "analyze" && (
              <div className="rounded-xl border border-[#E8D27D]/30 bg-[#141414] p-4 space-y-2.5 cp-msg-enter">
                <div className="flex items-center justify-between text-xs text-[#E8D27D]">
                  <span className="inline-flex items-center gap-2 font-medium">
                    <CareerPilotEmblem size="xs" active interactive={false} />
                    <span>Resume Analysis Agent extracting verified skills, projects &amp; education...</span>
                  </span>
                </div>
                <div className="h-1.5 w-full rounded-full bg-[#0D0D0D] overflow-hidden">
                  <div className="h-full w-2/3 rounded-full cp-skeleton-shimmer bg-[#E8D27D]/70" />
                </div>
              </div>
            )}

            {analysis && (
              <div className="rounded-xl border border-[#292929] bg-[#141414] p-5 space-y-3 text-xs">
                <h3 className="text-sm font-semibold text-[#E8D27D]">Candidate Profile &amp; Resume Analysis</h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11px]">
                  <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                    <span className="text-[#71717A]">Programming Languages:</span>
                    <div className="text-[#F5F5F5] mt-0.5">{(analysis.programming_languages || []).join(", ") || "See extracted skills"}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                    <span className="text-[#71717A]">Frameworks &amp; Libraries:</span>
                    <div className="text-[#F5F5F5] mt-0.5">{(analysis.frameworks || []).join(", ") || "None detected"}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                    <span className="text-[#71717A]">Tools &amp; Databases:</span>
                    <div className="text-[#F5F5F5] mt-0.5">{(analysis.tools || []).join(", ") || "None detected"}</div>
                  </div>
                  <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929]">
                    <span className="text-[#71717A]">Education &amp; Degree:</span>
                    <div className="text-[#F5F5F5] mt-0.5">
                      {(analysis.education || []).map((e: any) => `${e.degree || ""}${e.institution ? ` · ${e.institution}` : ""}`).filter(Boolean).join(" | ") || "Not listed"}
                    </div>
                  </div>
                </div>
                {(analysis.projects || []).length > 0 && (
                  <div>
                    <span className="font-medium text-[#F5F5F5]">Extracted Projects ({analysis.projects.length}): </span>
                    <span className="text-[#A1A1AA]">
                      {analysis.projects.map((p: any) => `${p.name || "Project"}${(p.tech_stack || []).length ? ` (${p.tech_stack.slice(0, 4).join(", ")})` : ""}`).join(" · ")}
                    </span>
                  </div>
                )}
                <div>
                  <span className="font-medium text-[#F5F5F5]">All Verified Skills: </span>
                  <span className="text-[#86B99A]">{(analysis.skills_detected || []).join(", ")}</span>
                </div>
                <div>
                  <span className="font-medium text-[#F5F5F5]">Missing / Weak Keywords vs Preferences: </span>
                  <span className="text-[#DDBB72]">{(analysis.missing_or_weak_keywords || []).join(", ") || "None"}</span>
                </div>
                <ul className="space-y-1 text-[#A1A1AA] pt-1">
                  {(analysis.resume_improvement_suggestions || []).map((tip: string, i: number) => (
                    <li key={i}>• {tip}</li>
                  ))}
                </ul>
              </div>
            )}

            {roleReadiness.length > 0 && (
              <div className="rounded-xl border border-[#292929] bg-[#141414] p-5 space-y-3 text-xs">
                <div>
                  <h3 className="text-sm font-semibold text-[#E8D27D]">Resume-Based Role Opportunity Readiness</h3>
                  <p className="text-[11px] text-[#A1A1AA]">Honest gap evaluation grounded strictly in your uploaded resume skills &amp; projects.</p>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3">
                  {roleReadiness.map((rr: any) => (
                    <div key={rr.role} className="p-3 rounded-xl bg-[#101010] border border-[#292929] space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-[#F5F5F5]">{rr.role}</span>
                        <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] text-[11px] font-semibold">
                          {rr.readiness_score}% Ready
                        </span>
                      </div>
                      <p className="text-[11px] text-[#86B99A]">Matched: {(rr.existing_skills || []).join(", ") || "None"}</p>
                      <p className="text-[11px] text-[#DDBB72]">Gaps: {(rr.missing_mandatory_skills || []).join(", ") || "None"}</p>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : tab === "jobs" ? (
          <div className="space-y-4">
            {/* Batch Priority Dashboard + Freshness & Fresher Filter Bar */}
            {batchSummary && jobs.length > 0 && (
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-6 gap-2 text-xs">
                {[
                  ["Relevant Jobs", jobs.filter((j) => (j.match_breakdown?.score_calculated === false) || (j.match_score ?? 0) >= 40).length],
                  ["Excellent / Strong", jobs.filter((j) => Number(j.match_score || 0) >= 70).length],
                  ["Good Matches", jobs.filter((j) => Number(j.match_score || 0) >= 55 && Number(j.match_score || 0) < 70).length],
                  ["Fresher Friendly", batchSummary.zero_to_one_eligible],
                  ["Remote Jobs", jobs.filter((j) => String(j.work_mode || "").toLowerCase().includes("remote") || String(j.location || "").toLowerCase().includes("remote")).length],
                  ["Saved Jobs", selectedJobs.length],
                ].map(([lbl, val]) => (
                  <div key={String(lbl)} className="p-2.5 rounded-xl bg-[#141414] border border-[#292929]">
                    <div className="text-[10px] text-[#71717A]">{lbl}</div>
                    <div className="text-sm font-semibold text-[#E8D27D] mt-0.5">{val}</div>
                  </div>
                ))}
              </div>
            )}

            <div className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-[#F5F5F5]">
                    Jobs ({filteredJobs.length}
                    {filteredJobs.length !== jobs.length ? ` of ${jobs.length} persisted` : ""})
                    {selectedJobs.length > 0 ? ` · ${selectedJobs.length} saved` : ""}
                  </h2>
                  <p className="text-[11px] text-[#71717A]">
                    Showing relevant opportunities (Low Relevance roles below 40% are hidden by default).
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <SecondaryButton onClick={() => setTab("chat")}>
                    Return to Chat
                  </SecondaryButton>
                  <SecondaryButton
                    onClick={() => sendCommand(lastSearchCmd || "Find 20 jobs", convId || undefined)}
                    disabled={sending}
                  >
                    <RefreshCw className="w-3.5 h-3.5 text-[#E8D27D]" /> Retry Search
                  </SecondaryButton>
                  <SecondaryButton onClick={() => sendCommand("Find the latest 50 fresher jobs")} disabled={sending}>
                    <Sparkles className="w-3.5 h-3.5 text-[#E8D27D]" /> Find 50 Fresher Jobs
                  </SecondaryButton>
                  <SecondaryButton onClick={() => sendCommand("Find 20 more jobs")} disabled={sending}>
                    <RefreshCw className="w-3.5 h-3.5 text-[#E8D27D]" /> Find 20 More Jobs
                  </SecondaryButton>
                  <SecondaryButton onClick={selectAllSuitable}>Select All Suitable</SecondaryButton>
                  {selectedJobs.length > 0 && (
                    <PrimaryButton onClick={continueWithSelected} disabled={preparing}>
                      {preparing ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Rocket className="w-3.5 h-3.5" />}
                      <span>{preparing ? "Researching HR & Resumes..." : `Continue with Selected (${selectedJobs.length})`}</span>
                    </PrimaryButton>
                  )}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2 text-xs">
                <Filter className="w-3.5 h-3.5 text-[#E8D27D]" />
                {(
                  [
                    ["all", "All Relevant (40%+)"],
                    ["unfiltered", "All Results"],
                    ["high_match", "Strong+ (70%+)"],
                    ["fresher", "Fresher"],
                    ["7d", "Last 7d"],
                    ["applied", "Applied"],
                    ["skipped", "Low / Skipped"],
                  ] as const
                ).map(([fk, fl]) => (
                  <button
                    key={fk}
                    type="button"
                    onClick={() => {
                      setFreshFilter(fk);
                      if (fk === "all") setJobFilter("all");
                    }}
                    className={`px-2.5 py-1 rounded-lg border cursor-pointer ${
                      freshFilter === fk && jobFilter !== "remote"
                        ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/40"
                        : "bg-[#191919] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
                    }`}
                  >
                    {fl}
                  </button>
                ))}
                <button
                  type="button"
                  onClick={() => setJobFilter(jobFilter === "remote" ? "all" : "remote")}
                  className={`px-2.5 py-1 rounded-lg border cursor-pointer ${
                    jobFilter === "remote"
                      ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/40"
                      : "bg-[#191919] text-[#A1A1AA] border-[#292929] hover:text-[#F5F5F5]"
                  }`}
                >
                  Remote
                </button>
                <select
                  value={jobSort}
                  onChange={(e) => setJobSort(e.target.value as any)}
                  className="px-2 py-1 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[11px] text-[#E8D27D]"
                >
                  <option value="relevance">Sort: Relevance</option>
                  <option value="freshness">Sort: Freshness</option>
                  <option value="eligibility">Sort: Fresher Eligibility</option>
                </select>
                <button
                  type="button"
                  onClick={() => sendCommand("Exclude companies already shown and find 20 more jobs")}
                  disabled={sending}
                  className="px-2.5 py-1 rounded-lg border bg-[#191919] border-[#292929] text-[#A1A1AA] hover:text-[#E8D27D] cursor-pointer"
                >
                  Exclude Shown Companies
                </button>
                <input
                  value={jobSearchText}
                  onChange={(e) => setJobSearchText(e.target.value)}
                  placeholder="Filter keyword..."
                  className="flex-1 min-w-[140px] px-2.5 py-1 rounded-lg bg-[#1B1B1B] border border-[#292929] text-xs text-[#F5F5F5]"
                />
                {sourceStatuses.length > 0 && (
                  <button
                    type="button"
                    onClick={() => setShowSourcesTable((v) => !v)}
                    className="text-[11px] text-[#E8D27D] hover:underline cursor-pointer"
                  >
                    {showSourcesTable ? "Hide search details" : "Search details"}
                  </button>
                )}
              </div>

              {showSourcesTable && sourceStatuses.length > 0 && (
                <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2 pt-2 border-t border-[#292929]">
                  {sourceStatuses.map((s: any, idx: number) => (
                    <div key={idx} className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] text-[11px] space-y-0.5">
                      <div className="flex items-center justify-between font-medium text-[#F5F5F5]">
                        <span>{s.source}</span>
                        <StatusPill status={s.status} />
                      </div>
                      <p className="text-[#A1A1AA]">
                        Retrieved: {s.discovered ?? s.count ?? 0} · India retained: {s.unique_retained ?? 0}
                      </p>
                      {((s.rejected_by_location ?? 0) > 0 || (s.rejected_by_role ?? 0) > 0) && (
                        <p className="text-[#71717A]">
                          Rejected — Location: {s.rejected_by_location ?? 0} · Role: {s.rejected_by_role ?? 0}
                        </p>
                      )}
                      <p className="text-[#71717A] truncate" title={s.access_restrictions || s.message}>
                        {s.access_restrictions || s.message}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {sending && (
              <div className="space-y-2.5">
                {[1, 2, 3].map((sk) => (
                  <div key={sk} className="p-4 rounded-xl border border-[#292929] bg-[#141414] space-y-2.5">
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-xl cp-skeleton-shimmer" />
                      <div className="flex-1 space-y-2">
                        <div className="h-4 w-2/5 rounded cp-skeleton-shimmer" />
                        <div className="h-3 w-1/3 rounded cp-skeleton-shimmer" />
                      </div>
                    </div>
                    <div className="h-3 w-4/5 rounded cp-skeleton-shimmer" />
                  </div>
                ))}
              </div>
            )}
            {jobs.length > 0 && !sending && lastSearchMeta && jobs.length < lastSearchMeta.requestedLimit && (
              <div className="px-3.5 py-2 rounded-xl bg-[#141414] border border-[#292929] text-[11px] text-[#A1A1AA] flex flex-wrap items-center justify-between gap-2">
                <span>
                  Returned <strong className="text-[#F5F5F5]">{jobs.length}</strong> unique jobs of <strong className="text-[#F5F5F5]">{lastSearchMeta.requestedLimit}</strong> requested across accessible sources.
                </span>
                <button
                  type="button"
                  onClick={() => setShowSourcesTable((v) => !v)}
                  className="text-[#E8D27D] hover:underline shrink-0 cursor-pointer"
                >
                  {showSourcesTable ? "Hide search details" : "Search details"}
                </button>
              </div>
            )}

            {jobs.length > 0 && filteredJobs.length === 0 && !sending ? (
              <div className="rounded-xl border border-[#E8D27D]/30 bg-[#141414] p-6 space-y-3 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="space-y-1">
                    <h3 className="text-sm font-semibold text-[#F5F5F5]">
                      All {jobs.length} saved job(s) are currently hidden by active filters
                    </h3>
                    <p className="text-[#A1A1AA]">
                      Active filter:{" "}
                      <strong className="text-[#E8D27D]">
                        {freshFilter === "all"
                          ? "All Relevant (hides <40% match score or ineligible roles)"
                          : freshFilter === "high_match"
                          ? "Strong+ (70%+ match score)"
                          : freshFilter === "fresher"
                          ? "Fresher eligible only"
                          : freshFilter === "7d"
                          ? "Posted in Last 7 days"
                          : freshFilter === "applied"
                          ? "Applied only"
                          : freshFilter === "skipped"
                          ? "Low / Skipped only"
                          : "Custom filter"}
                        {jobFilter === "remote" ? " + Remote only" : ""}
                        {jobSearchText.trim() ? ` + Keyword "${jobSearchText.trim()}"` : ""}
                      </strong>
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <PrimaryButton
                      onClick={() => {
                        setFreshFilter("unfiltered");
                        setJobFilter("all");
                        setJobSearchText("");
                      }}
                    >
                      Show All Results ({jobs.length})
                    </PrimaryButton>
                    <SecondaryButton
                      onClick={() => {
                        setFreshFilter("all");
                        setJobFilter("all");
                        setJobSearchText("");
                      }}
                    >
                      Reset Filters
                    </SecondaryButton>
                  </div>
                </div>
              </div>
            ) : jobs.length === 0 && !sending ? (
              sourceStatuses.length > 0 ? (
                <div className="rounded-xl border border-[#492727] bg-[#191212] p-6 space-y-3 text-xs">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h3 className="text-sm font-semibold text-[#E28A8A]">No matching live jobs found</h3>
                      <p className="text-[#A1A1AA] mt-1">
                        {lastSearchMeta?.excludedCount
                          ? `${lastSearchMeta.excludedCount} scanned listings were filtered out by location, role, or experience rules, and some portals are currently restricted or rate-limited.`
                          : "No eligible openings matched all active filters across accessible sources right now."}
                      </p>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <PrimaryButton
                        onClick={() => sendCommand(lastSearchCmd || "Find 20 jobs", convId || undefined)}
                        disabled={sending}
                      >
                        <RefreshCw className="w-3.5 h-3.5" /> Retry Search
                      </PrimaryButton>
                      <SecondaryButton onClick={() => setShowPrefCard(true)}>
                        <SlidersHorizontal className="w-3.5 h-3.5 text-[#E8D27D]" /> Adjust Preferences
                      </SecondaryButton>
                    </div>
                  </div>
                  <div className="flex flex-wrap gap-1.5 pt-1">
                    {sourceStatuses.slice(0, 8).map((s: any, si: number) => (
                      <span key={si} className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-[#141414] border border-[#292929] text-[11px] text-[#A1A1AA]">
                        <span>{s.source}:</span>
                        <span className={String(s.status || "").startsWith("Successfully") ? "text-[#86B99A]" : "text-[#DDBB72]"}>{s.status}</span>
                        {s.search_url && !String(s.status || "").startsWith("Successfully") && (
                          <a href={s.search_url} target="_blank" rel="noreferrer" className="text-[#E8D27D] hover:underline ml-0.5">
                            Open ↗
                          </a>
                        )}
                      </span>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center space-y-3 text-xs text-[#A1A1AA]">
                  <p>No jobs searched in this conversation yet. Type &quot;Find 20 jobs&quot; in Chat or click below to search with your saved preferences.</p>
                  <div className="flex flex-wrap justify-center gap-2">
                    <PrimaryButton
                      onClick={() => sendCommand("Find 20 jobs", convId || undefined)}
                      disabled={sending}
                    >
                      <Sparkles className="w-3.5 h-3.5" /> Find 20 Jobs (Saved Preferences)
                    </PrimaryButton>
                    <SecondaryButton onClick={() => setShowPrefCard(true)}>
                      <SlidersHorizontal className="w-3.5 h-3.5 text-[#E8D27D]" /> Edit Preferences
                    </SecondaryButton>
                  </div>
                </div>
              )
            ) : (
              groupedTiers.map((tier) => (
                <div key={tier.key} className="space-y-2.5">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-[#E8D27D]">
                    {tier.title} ({tier.items.length})
                  </h3>
                  {tier.items.map((j) => {
                    const isExp = expandedJobId === j.id;
                    const scoreCalculated = j.match_breakdown?.score_calculated !== false && typeof j.match_score === "number" && j.match_score > 0;
                    const validSalary =
                      j.salary &&
                      !/^(unavailable|not specified|n\/a|open|-)$/i.test(String(j.salary).trim())
                        ? String(j.salary).trim()
                        : "";
                    const hasValidUrl = typeof j.application_url === "string" && j.application_url.startsWith("http");
                    const initials = (j.company || "CP")
                      .split(/\s+/)
                      .filter(Boolean)
                      .slice(0, 2)
                      .map((w: string) => w.charAt(0).toUpperCase())
                      .join("") || "CP";
                    return (
                      <div
                        key={j.id}
                        className={`p-4 rounded-xl border cp-card-3d cp-msg-enter ${
                          j.selected ? "border-[#E8D27D]/55 bg-[#1B1810]" : "border-[#292929] bg-[#141414]"
                        }`}
                      >
                        <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                          <div className="flex items-start gap-3 min-w-0">
                            <input
                              type="checkbox"
                              checked={Boolean(j.selected)}
                              onChange={(e) => toggleSelectJob(j.id, e.target.checked)}
                              className="mt-2 accent-[#E8D27D] cursor-pointer"
                            />
                            <div className="flex items-center gap-2 shrink-0 mt-0.5">
                              <div className="w-9 h-9 rounded-xl bg-[#191919] border border-[#292929] flex items-center justify-center text-[11px] font-semibold text-[#E8D27D] shadow-[inset_0_1px_0_rgba(240,223,160,0.08)]">
                                {initials}
                              </div>
                              {scoreCalculated ? (
                                <MatchScoreRing score={j.match_score ?? 0} size={40} />
                              ) : (
                                <div className="px-2 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[10px] text-[#A1A1AA]">
                                  Unscored
                                </div>
                              )}
                            </div>
                            <div className="min-w-0 space-y-1.5">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="text-sm font-semibold text-[#F5F5F5]">{j.title}</span>
                                {scoreCalculated && (j.match_breakdown?.priority_tier || j.match_category) && (
                                  <span className="px-2 py-0.5 rounded bg-[#28230F] border border-[#E8D27D]/25 text-[#E8D27D] text-[10px] font-semibold">
                                    {j.match_breakdown?.priority_tier || j.match_category}
                                  </span>
                                )}
                                {(j.match_breakdown?.v2_meta?.eligibility_code) && (
                                  <span className="px-2 py-0.5 rounded bg-[#191919] border border-[#292929] text-[10px] text-[#86B99A]">
                                    {j.match_breakdown.v2_meta.eligibility_code}
                                  </span>
                                )}
                                {(j.match_breakdown?.v2_meta?.freshness_bucket || j.freshness_bucket) && (
                                  <span className="px-2 py-0.5 rounded bg-[#191919] border border-[#292929] text-[10px] text-[#A1A1AA]">
                                    {j.freshness_bucket || j.match_breakdown?.v2_meta?.freshness_bucket}
                                  </span>
                                )}
                                {j.application_status && j.application_status !== "DISCOVERED" && (
                                  <StatusPill status={j.application_status} />
                                )}
                              </div>
                              <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-[#A1A1AA]">
                                <span className="text-[#F5F5F5] font-medium">{j.company}</span>
                                <span className="inline-flex items-center gap-1">
                                  <MapPin className="w-3 h-3 text-[#71717A]" /> {j.location} {j.work_mode ? `· ${j.work_mode}` : ""}
                                </span>
                                {j.experience_required && <span>Exp: {j.experience_required}</span>}
                                {j.posted_date && <span>Posted: {j.posted_date}</span>}
                                {validSalary && <span className="text-[#86B99A]">{validSalary}</span>}
                                <span className="px-1.5 py-0.5 rounded bg-[#191919] border border-[#292929]">{j.source}</span>
                              </div>
                              {(j.matching_skills || []).length > 0 && (
                                <div className="flex flex-wrap gap-1 pt-0.5">
                                  {(j.matching_skills as string[]).slice(0, 5).map((sk) => (
                                    <span
                                      key={sk}
                                      className="px-1.5 py-0.5 rounded bg-[#16221b]/80 border border-[#2a3f32] text-[10px] text-[#86B99A]"
                                    >
                                      {sk}
                                    </span>
                                  ))}
                                </div>
                              )}
                              {j.why_suitable && <p className="text-[11px] text-[#A1A1AA] line-clamp-2">{j.why_suitable}</p>}
                            </div>
                          </div>
                          <div className="flex flex-wrap gap-1.5 shrink-0 justify-end max-w-[340px]">
                            {j.match_breakdown?.v2_meta?.linked_hr_post_id && (
                              <button
                                type="button"
                                onClick={() => setTab("hr_radar")}
                                className="px-2 py-1 rounded-lg bg-[#28230F] border border-[#E8D27D]/30 text-[11px] text-[#E8D27D] cursor-pointer"
                              >
                                View Post
                              </button>
                            )}
                            {(j.match_breakdown?.v2_meta?.discovered_recruiter?.linkedin_url || j.match_breakdown?.v2_meta?.linked_hr_url) && (
                              <a
                                href={j.match_breakdown?.v2_meta?.discovered_recruiter?.linkedin_url || j.match_breakdown?.v2_meta?.linked_hr_url}
                                target="_blank"
                                rel="noreferrer"
                                className="px-2 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[11px] text-[#86B99A]"
                              >
                                View HR Profile
                              </a>
                            )}
                            <button
                              type="button"
                              onClick={() => setExpandedJobId(isExp ? null : j.id)}
                              className="px-2.5 py-1 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] hover:border-[#3A3A3A] text-[11px] text-[#A1A1AA] hover:text-[#F5F5F5] transition-all duration-150 active:scale-[0.97] cursor-pointer"
                            >
                              {isExp ? "Hide Job" : "View Job"}
                            </button>
                            <button
                              type="button"
                              onClick={() => prepareSingleJob(j.id)}
                              disabled={busyKey === `prep-${j.id}`}
                              className="px-2.5 py-1 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#E8D27D]/30 hover:border-[#E8D27D]/60 text-[11px] text-[#E8D27D] transition-all duration-150 active:scale-[0.97] cursor-pointer disabled:opacity-50"
                            >
                              {busyKey === `prep-${j.id}` ? "Preparing..." : "Prepare Application"}
                            </button>
                            <button
                              type="button"
                              onClick={() => {
                                const hasCompanyContacts = contacts.some((c) => c.job_id === j.id || (c.company || "").toLowerCase() === (j.company || "").toLowerCase());
                                if (hasCompanyContacts) setTab("contacts");
                                else prepareSingleJob(j.id);
                              }}
                              className="px-2.5 py-1 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] hover:border-[#E8D27D]/40 text-[11px] text-[#A1A1AA] hover:text-[#F5F5F5] transition-all duration-150 active:scale-[0.97] cursor-pointer"
                            >
                              Find HR
                            </button>
                            {hasValidUrl ? (
                              <a
                                href={j.application_url}
                                target="_blank"
                                rel="noreferrer"
                                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] text-[11px] font-semibold transition-all duration-150 active:scale-[0.97]"
                              >
                                Apply <ExternalLink className="w-3 h-3" />
                              </a>
                            ) : (
                              <span className="px-2.5 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[11px] text-[#71717A]">
                                Link unavailable
                              </span>
                            )}
                          </div>
                        </div>
                        {isExp && (
                          <div className="mt-3 pt-3 border-t border-[#292929] space-y-3 text-xs cp-accordion-enter">
                            <div className="flex flex-wrap gap-2">
                              <button
                                type="button"
                                onClick={() => setTab(contacts.some((c) => c.job_id === j.id && c.approval_status === "approved") ? "outreach" : "contacts")}
                                className="px-2.5 py-1 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] hover:border-[#E8D27D]/40 text-[11px] text-[#E8D27D] cursor-pointer"
                              >
                                Prepare Email
                              </button>
                              <button
                                type="button"
                                onClick={() => {
                                  const linkedPost = hrRadarPosts.find((hp) => hp.id === j.match_breakdown?.v2_meta?.linked_hr_post_id);
                                  const dmText =
                                    linkedPost?.dm_draft ||
                                    `Hi ${j.match_breakdown?.v2_meta?.discovered_recruiter?.name || "Hiring Team"}, I applied for ${j.title} at ${j.company}. With verified hands-on experience in ${(j.matching_skills || []).slice(0, 3).join(", ") || "Python & Backend"}, I'd love to connect and share my tailored resume.`;
                                  navigator.clipboard?.writeText(dmText);
                                  setNotice(`Copied LinkedIn DM for ${j.company}`);
                                }}
                                className="px-2.5 py-1 rounded-lg bg-[#191919] hover:bg-[#222222] border border-[#292929] text-[11px] text-[#A1A1AA] hover:text-[#F5F5F5] cursor-pointer"
                              >
                                Copy LinkedIn DM
                              </button>
                            </div>
                            <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-[11px]">
                              {[
                                ["Skills Match", `${j.match_breakdown?.skills_match?.percentage ?? 0}%`],
                                ["Projects", `${j.match_breakdown?.project_relevance?.percentage ?? 0}%`],
                                ["Experience", j.match_breakdown?.experience_eligibility?.code || j.match_breakdown?.v2_meta?.eligibility_code || "CHECK"],
                                ["Education", j.match_breakdown?.education_eligibility?.status || "Checked"],
                                ["Location", j.match_breakdown?.location_match?.label || j.location],
                                ["Missing", (j.missing_skills || []).slice(0, 3).join(", ") || "None"],
                                ["Final Score", `${j.match_breakdown?.final_match_score ?? j.match_score ?? 0}%`],
                              ].map(([k, v]) => (
                                <div key={String(k)} className="p-2 rounded bg-[#101010] border border-[#292929]">
                                  <div className="text-[10px] text-[#71717A]">{k}</div>
                                  <div className="text-[#F5F5F5] font-medium truncate">{String(v)}</div>
                                </div>
                              ))}
                            </div>
                            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-[11px]">
                              <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] space-y-1">
                                <div className="font-semibold text-[#86B99A]">Why this job matches</div>
                                {(j.match_breakdown?.why_matches || []).length > 0 ? (
                                  <ul className="list-disc list-inside text-[#A1A1AA] space-y-0.5">
                                    {(j.match_breakdown.why_matches as string[]).map((wm, wi) => (
                                      <li key={wi}>{wm}</li>
                                    ))}
                                  </ul>
                                ) : (
                                  <p className="text-[#A1A1AA]">Matching skills: {(j.matching_skills || []).join(", ") || "None"}</p>
                                )}
                              </div>
                              <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] space-y-1">
                                <div className="font-semibold text-[#DDBB72]">Missing requirements &amp; notes</div>
                                {(j.match_breakdown?.missing_requirements || []).length > 0 ? (
                                  <ul className="list-disc list-inside text-[#A1A1AA] space-y-0.5">
                                    {(j.match_breakdown.missing_requirements as string[]).map((mr, mi) => (
                                      <li key={mi}>{mr}</li>
                                    ))}
                                  </ul>
                                ) : (
                                  <p className="text-[#A1A1AA]">Missing skills: {(j.missing_skills || []).join(", ") || "None"}</p>
                                )}
                              </div>
                            </div>
                            {j.match_breakdown?.v2_meta?.structured_jd ? (
                              <div className="space-y-2 text-[11px] bg-[#101010] p-3 rounded-lg border border-[#292929] max-h-72 overflow-y-auto">
                                {j.match_breakdown.v2_meta.structured_jd.jd_notice && (
                                  <div className="text-[#DDBB72] font-medium">{j.match_breakdown.v2_meta.structured_jd.jd_notice}</div>
                                )}
                                <div><strong className="text-[#E8D27D]">1. About the role:</strong> <span className="text-[#A1A1AA]">{j.match_breakdown.v2_meta.structured_jd.about_role}</span></div>
                                {(j.match_breakdown.v2_meta.structured_jd.responsibilities || []).length > 0 && (
                                  <div>
                                    <strong className="text-[#E8D27D]">2. Responsibilities:</strong>
                                    <ul className="list-disc list-inside text-[#A1A1AA] mt-0.5 space-y-0.5">
                                      {j.match_breakdown.v2_meta.structured_jd.responsibilities.map((r: string, ri: number) => <li key={ri}>{r}</li>)}
                                    </ul>
                                  </div>
                                )}
                                <div><strong className="text-[#E8D27D]">3. Required skills:</strong> <span className="text-[#A1A1AA]">{(j.match_breakdown.v2_meta.structured_jd.required_skills || []).join(", ") || "See posting"}</span></div>
                                {(j.match_breakdown.v2_meta.structured_jd.preferred_skills || []).length > 0 && (
                                  <div><strong className="text-[#E8D27D]">4. Preferred skills:</strong> <span className="text-[#A1A1AA]">{j.match_breakdown.v2_meta.structured_jd.preferred_skills.join(", ")}</span></div>
                                )}
                                <div><strong className="text-[#E8D27D]">5. Experience &amp; eligibility:</strong> <span className="text-[#A1A1AA]">{j.match_breakdown.v2_meta.structured_jd.experience_and_eligibility}</span></div>
                                <div><strong className="text-[#E8D27D]">6. Location &amp; work mode:</strong> <span className="text-[#A1A1AA]">{j.match_breakdown.v2_meta.structured_jd.location_and_work_mode}</span></div>
                                <div><strong className="text-[#E8D27D]">7. Salary:</strong> <span className="text-[#A1A1AA]">{j.match_breakdown.v2_meta.structured_jd.salary}</span></div>
                                <div><strong className="text-[#E8D27D]">8. Application instructions:</strong> <span className="text-[#A1A1AA] break-all">{j.match_breakdown.v2_meta.structured_jd.application_instructions}</span></div>
                              </div>
                            ) : (
                              <p className="text-[#A1A1AA] whitespace-pre-wrap max-h-48 overflow-y-auto">{j.description}</p>
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))
            )}
          </div>
        ) : tab === "hr_radar" ? (
          <div className="space-y-4">
            {linkedinMonitoring && (
              <div className="rounded-xl border border-[#E8D27D]/25 bg-[#141414] p-3.5 text-xs space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-semibold text-[#F5F5F5]">LinkedIn Monitoring Dashboard</span>
                  <span className="text-[11px] text-[#A1A1AA]">
                    Status: <strong className="text-[#E8D27D]">{linkedinMonitoring.linkedin_connection_status}</strong> · Monitor:{" "}
                    <strong className="text-[#86B99A]">{linkedinMonitoring.monitoring_status}</strong>
                    {linkedinMonitoring.last_successful_sync && ` · Last Sync: ${String(linkedinMonitoring.last_successful_sync).slice(0, 16).replace("T", " ")}`}
                  </span>
                </div>
                <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                  {[
                    ["Posts Discovered", linkedinMonitoring.posts_discovered ?? hrRadarPosts.length],
                    ["Hiring Posts", linkedinMonitoring.hiring_posts ?? 0],
                    ["Relevant HR Posts", linkedinMonitoring.relevant_hr_posts ?? 0],
                    ["Fresh Opportunities (24h–7d)", linkedinMonitoring.fresh_opportunities ?? 0],
                  ].map(([lbl, val]) => (
                    <div key={String(lbl)} className="p-2 rounded-lg bg-[#101010] border border-[#292929]">
                      <div className="text-[10px] text-[#71717A]">{lbl}</div>
                      <div className="text-sm font-semibold text-[#E8D27D]">{val}</div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="grid grid-cols-2 sm:grid-cols-5 gap-2 text-xs">
              {[
                ["Discovered", hrRadarPosts.length],
                ["Active Hiring", hrRadarPosts.filter((p) => ["ACTIVE_HIRING", "CONFIRMED_OPENING"].includes(p.category)).length],
                ["Fresher Hiring", hrRadarPosts.filter((p) => p.category === "FRESHER_HIRING").length],
                ["Networking / Pool", hrRadarPosts.filter((p) => ["RECRUITER_NETWORKING", "FUTURE_COLLABORATION", "TALENT_POOL"].includes(p.category)).length],
                ["Recommended (60%+)", hrRadarPosts.filter((p) => (p.relevance_score ?? 0) >= 60).length],
              ].map(([lbl, val]) => (
                <div key={String(lbl)} className="p-2.5 rounded-xl bg-[#141414] border border-[#292929]">
                  <div className="text-[10px] text-[#71717A]">{lbl}</div>
                  <div className="text-sm font-semibold text-[#E8D27D] mt-0.5">{val}</div>
                </div>
              ))}
            </div>

            <div className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-[#F5F5F5]">
                    Automated HR Radar ({filteredHrPosts.length} / {hrRadarPosts.length})
                  </h2>
                  <p className="text-[11px] text-[#A1A1AA]">
                    Automatically discovers hiring managers, founders &amp; recruiters matching your resume skills across permitted public signals — no manual copying needed.
                  </p>
                </div>
                <div className="flex flex-wrap gap-2">
                  <PrimaryButton onClick={discoverHrRadarNow} disabled={busyKey === "hr-discover"}>
                    {busyKey === "hr-discover" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Radio className="w-3.5 h-3.5" />}
                    <span>Auto-Discover HR Signals</span>
                  </PrimaryButton>
                  <SecondaryButton onClick={() => setShowManualHrPaste((v) => !v)}>
                    <span>{showManualHrPaste ? "Hide Manual Paste" : "Optional: Analyze Single Post"}</span>
                  </SecondaryButton>
                </div>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {(
                  [
                    ["all", "All Signals"],
                    ["24h", "Last 24h"],
                    ["3d", "Last 3d"],
                    ["7d", "Last 7d"],
                    ["fresher", "Fresher Eligible"],
                    ["dev_hiring", "Developer Hiring"],
                    ["hiring", "Active Hiring"],
                    ["networking", "Recruiter Networking"],
                    ["referral", "Referrals"],
                    ["high", "High Relevance (60%+)"],
                  ] as const
                ).map(([fk, fl]) => (
                  <button
                    key={fk}
                    type="button"
                    onClick={() => setHrFilter(fk)}
                    className={`px-2.5 py-1 rounded-lg border cursor-pointer ${
                      hrFilter === fk ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/40" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
                    }`}
                  >
                    {fl}
                  </button>
                ))}
              </div>

              {showManualHrPaste && (
                <div className="space-y-2 pt-2 border-t border-[#292929]">
                  <textarea
                    rows={3}
                    value={hrPostInput}
                    onChange={(e) => setHrPostInput(e.target.value)}
                    placeholder="Optional fallback: paste any single LinkedIn HR/hiring post here to classify intent and draft outreach..."
                    className="w-full p-2.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                  />
                  <div className="flex flex-wrap gap-2">
                    <input
                      value={hrPostUrlInput}
                      onChange={(e) => setHrPostUrlInput(e.target.value)}
                      placeholder="Optional LinkedIn Post URL"
                      className="flex-1 min-w-[200px] px-3 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                    />
                    <SecondaryButton onClick={analyzeCustomHrPost} disabled={busyKey === "hr-analyze" || !hrPostInput.trim()}>
                      {busyKey === "hr-analyze" ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5 text-[#E8D27D]" />}
                      <span>Analyze Pasted Post</span>
                    </SecondaryButton>
                  </div>
                </div>
              )}
            </div>

            {filteredHrPosts.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">
                No HR signals match the current filter. Click <strong>Auto-Discover HR Signals</strong> above or run a job search in Chat to populate automatically.
              </div>
            ) : (
              filteredHrPosts.map((p: any) => (
                <div key={p.id} className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3 text-xs">
                  <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[#292929] pb-2.5">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-sm font-semibold text-[#F5F5F5]">{p.author_name}</span>
                        <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] text-[11px] font-semibold">
                          {p.category} · {p.relevance_score}% Match
                        </span>
                        <StatusPill status={p.approval_status || "NEEDS_REVIEW"} />
                        <span className="px-2 py-0.5 rounded bg-[#191919] border border-[#292929] text-[10px] text-[#A1A1AA]">
                          {p.source_name}
                        </span>
                      </div>
                      <p className="text-[11px] text-[#A1A1AA]">
                        {p.designation} {p.poster_role_type ? `(${p.poster_role_type})` : ""} · {p.company} · Post Date: {p.post_date}{" "}
                        {p.post_freshness ? `(${p.post_freshness})` : ""} · Email: {p.email_status || "Unavailable"}
                      </p>
                      <p className="text-[11px] text-[#E8D27D]">
                        First Contact Strategy: <strong>{p.recommended_strategy}</strong> ({(p.recommended_actions || []).join(" → ")})
                      </p>
                      {p.contact_priority_note && (
                        <p className="text-[10px] text-[#A1A1AA]">{p.contact_priority_note}</p>
                      )}
                      {p.vacancy_status && (
                        <p className="text-[11px] text-[#86B99A]">
                          {p.vacancy_status}{" "}
                          {p.linked_job_url && (
                            <a href={p.linked_job_url} target="_blank" rel="noreferrer" className="underline text-[#E8D27D]">
                              Open Linked Opening →
                            </a>
                          )}
                        </p>
                      )}
                    </div>
                    <div className="flex flex-wrap gap-1.5">
                      {p.post_url && (
                        <a href={p.post_url} target="_blank" rel="noreferrer" className="px-2.5 py-1 rounded-lg bg-[#191919] border border-[#292929] text-[#E8D27D] inline-flex items-center gap-1">
                          Source <ExternalLink className="w-3 h-3" />
                        </a>
                      )}
                      {p.category !== "IRRELEVANT" && (
                        <SecondaryButton onClick={() => updateHrRadarApproval(p.id, "APPROVED")} className="!py-1 !px-2.5 text-[#86B99A]">
                          Approve
                        </SecondaryButton>
                      )}
                      <SecondaryButton onClick={() => updateHrRadarApproval(p.id, "SKIPPED")} className="!py-1 !px-2.5 text-[#A1A1AA]">
                        Skip
                      </SecondaryButton>
                      <SecondaryButton onClick={() => updateHrRadarApproval(p.id, "REJECTED")} className="!py-1 !px-2.5 text-[#E28A8A]">
                        Reject
                      </SecondaryButton>
                    </div>
                  </div>
                  <p className="text-[#A1A1AA] bg-[#101010] p-2.5 rounded-lg border border-[#292929] whitespace-pre-wrap max-h-28 overflow-y-auto">{p.raw_text}</p>
                  <p className="text-[11px] text-[#A1A1AA]">
                    <strong className="text-[#F5F5F5]">Why Recommended / Skipped:</strong> {p.strategy_explanation} ·{" "}
                    <strong className="text-[#86B99A]">Matched Skills:</strong> {(p.matching_skills || []).join(", ") || "See resume"} ·{" "}
                    <strong className="text-[#DDBB72]">Missing:</strong> {(p.missing_skills || []).join(", ") || "None"}
                  </p>
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
                    {[
                      ["A. Connection Note", p.connection_note],
                      ["B. LinkedIn DM", p.dm_draft],
                      ["C. Cold Email", p.cold_email || p.email_draft],
                      ["D. Referral Request", p.referral_request || p.dm_draft],
                      ["E. Follow-Up Message", p.follow_up_message || p.follow_up_strategy],
                      ["F. Comment Suggestion", p.comment_suggestion],
                    ].map(([title, body]) => (
                      <div key={String(title)} className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] space-y-1">
                        <div className="flex items-center justify-between text-[11px] font-semibold text-[#E8D27D]">
                          <span>{title}</span>
                          <button
                            type="button"
                            onClick={() => {
                              navigator.clipboard?.writeText(String(body || ""));
                              setNotice(`Copied ${title}`);
                            }}
                            className="cursor-pointer hover:underline"
                          >
                            Copy
                          </button>
                        </div>
                        <p className="text-[11px] text-[#A1A1AA] whitespace-pre-wrap">{body}</p>
                      </div>
                    ))}
                  </div>
                </div>
              ))
            )}
          </div>
        ) : tab === "contacts" ? (
          /* SECTION 7: HR & REFERRAL CONTACTS DIRECTLY UNDER EACH SELECTED JOB */
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-[#F5F5F5]">
                  Selected Jobs · Company, HR &amp; Referral Contacts ({selectedJobs.length})
                </h2>
                <p className="text-[11px] text-[#A1A1AA]">
                  Emails are never guessed or invented. Contacts without a published email clearly show &ldquo;Email not publicly found.&rdquo;
                </p>
              </div>
              <div className="flex gap-2">
                {selectedJobs.length > 0 && (
                  <PrimaryButton onClick={customizeResumesForSelected} disabled={busyKey === "cust-res"}>
                    <FileCheck2 className="w-3.5 h-3.5" />
                    <span>{busyKey === "cust-res" ? "Customizing..." : "Continue to Resume Customization"}</span>
                  </PrimaryButton>
                )}
                {approvedContacts.length > 0 && (
                  <SecondaryButton onClick={generateColdEmails} disabled={busyKey === "gen-email"}>
                    <Mail className="w-3.5 h-3.5 text-[#E8D27D]" />
                    <span>Draft Cold Emails ({approvedContacts.length})</span>
                  </SecondaryButton>
                )}
              </div>
            </div>

            {selectedJobs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">
                Select jobs in the <strong>Jobs</strong> tab and click <strong>Continue with Selected</strong> to trigger HR &amp; Company research directly here.
              </div>
            ) : (
              selectedJobs.map((job) => {
                const comp = companies.find((c) => (c.name || "").toLowerCase() === (job.company || "").toLowerCase());
                const jobContacts = contacts.filter(
                  (c) => c.job_id === job.id || (c.company || "").toLowerCase() === (job.company || "").toLowerCase()
                );
                const hrContacts = jobContacts.filter((c) =>
                  `${c.department || ""} ${c.designation || ""}`.toLowerCase().match(/hr|recruit|talent|people|hiring/)
                );
                const refContacts = jobContacts.filter((c) => !hrContacts.includes(c));

                return (
                  <div key={job.id} className="rounded-xl border border-[#292929] bg-[#141414] p-5 space-y-4">
                    <div className="flex flex-wrap items-start justify-between gap-2 border-b border-[#292929] pb-3">
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-base font-semibold text-[#F5F5F5]">
                            {job.title} — {job.company}
                          </h3>
                          <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] text-xs font-semibold">
                            Job Match: {job.match_score ?? 0}%
                          </span>
                          <StatusPill status={comp ? "Company Research Completed" : "Research Pending"} />
                        </div>
                        {comp?.overview && (
                          <p className="text-xs text-[#A1A1AA] mt-1.5 leading-relaxed">{comp.overview}</p>
                        )}
                      </div>
                      <SecondaryButton
                        onClick={() => findMoreContactsForJob(job.id)}
                        disabled={busyKey === `more-${job.id}`}
                        className="!py-1.5 !px-3 text-xs"
                      >
                        {busyKey === `more-${job.id}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Users className="w-3.5 h-3.5 text-[#E8D27D]" />}
                        <span>Find More Contacts</span>
                      </SecondaryButton>
                    </div>

                    {jobContacts.length === 0 ? (
                      <p className="text-xs text-[#71717A]">
                        No public contacts surfaced yet from search indexes. Click <strong>Find More Contacts</strong> to broaden public lookup.
                      </p>
                    ) : (
                      <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
                        {[
                          { label: `A. HR / Recruiting Contacts (${hrContacts.length})`, items: hrContacts },
                          { label: `B. Referral Contacts (${refContacts.length})`, items: refContacts },
                        ].map((grp) => (
                          <div key={grp.label} className="space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-wider text-[#E8D27D]">
                              {grp.label}
                            </p>
                            {grp.items.length === 0 ? (
                              <p className="text-[11px] text-[#71717A]">None discovered in this category yet.</p>
                            ) : (
                              grp.items.map((c: any) => (
                                <div key={c.id} className="p-3 rounded-xl bg-[#191919] border border-[#292929] space-y-1.5">
                                  <div className="flex items-start justify-between gap-2">
                                    <div>
                                      <p className="font-semibold text-[#F5F5F5]">{c.name}</p>
                                      <p className="text-[11px] text-[#A1A1AA]">
                                        {c.designation} · {c.department || c.company}
                                      </p>
                                    </div>
                                    <StatusPill status={c.approval_status} />
                                  </div>

                                  <p className="text-[11px]">
                                    <strong className="text-[#A1A1AA]">Email: </strong>
                                    {c.email ? (
                                      <span className="text-[#86B99A]">{c.email} ({c.email_verification_status})</span>
                                    ) : (
                                      <span className="text-[#71717A]">Email not publicly found.</span>
                                    )}
                                  </p>
                                  <p className="text-[11px] text-[#71717A]">{c.relevance_reason}</p>

                                  <div className="flex flex-wrap items-center gap-2 pt-1">
                                    {c.linkedin_url && (
                                      <a href={c.linkedin_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[11px] text-[#E8D27D] hover:underline">
                                        LinkedIn <ExternalLink className="w-3 h-3" />
                                      </a>
                                    )}
                                    {c.source_url && c.source_url !== c.linkedin_url && (
                                      <a href={c.source_url} target="_blank" rel="noreferrer" className="text-[11px] text-[#A1A1AA] hover:underline">
                                        Source
                                      </a>
                                    )}
                                    <button
                                      type="button"
                                      onClick={() => setContactApproval(c.id, "approved")}
                                      className={`px-2 py-0.5 rounded border text-[11px] cursor-pointer ${
                                        c.approval_status === "approved"
                                          ? "bg-[#16221b] text-[#86B99A] border-[#2a3f32]"
                                          : "bg-[#141414] text-[#F5F5F5] border-[#292929] hover:border-[#86B99A]"
                                      }`}
                                    >
                                      <Check className="w-3 h-3 inline mr-1" />Approve Contact
                                    </button>
                                    <button
                                      type="button"
                                      onClick={() => setContactApproval(c.id, "rejected")}
                                      className="px-2 py-0.5 rounded bg-[#261616] border border-[#492727] text-[#E28A8A] text-[11px] cursor-pointer"
                                    >
                                      Reject
                                    </button>
                                  </div>

                                  {!c.email && (
                                    <div className="flex gap-1.5 pt-1">
                                      <input
                                        value={emailInputs[c.id] || ""}
                                        onChange={(e) => setEmailInputs({ ...emailInputs, [c.id]: e.target.value })}
                                        placeholder="Optionally enter verified work email..."
                                        className="flex-1 px-2 py-1 rounded bg-[#141414] border border-[#292929] text-[11px] text-[#F5F5F5]"
                                      />
                                      <button
                                        type="button"
                                        onClick={() => saveContactEmail(c.id)}
                                        className="px-2 py-1 rounded bg-[#28230F] text-[#E8D27D] text-[11px] cursor-pointer"
                                      >
                                        Save
                                      </button>
                                    </div>
                                  )}
                                </div>
                              ))
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        ) : tab === "customized" ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[#F5F5F5]">
                Job-Specific Customized Resumes ({customizedResumes.length})
              </h2>
              {selectedJobs.length > 0 && (
                <PrimaryButton onClick={customizeResumesForSelected} disabled={busyKey === "cust-res"}>
                  <Sparkles className="w-3.5 h-3.5" />
                  <span>{busyKey === "cust-res" ? "Generating..." : "Customize for Selected Jobs"}</span>
                </PrimaryButton>
              )}
            </div>

            {customizedResumes.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">
                No customized resumes generated for this conversation yet.
              </div>
            ) : (
              <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
                <div className="space-y-2">
                  {customizedResumes.map((r) => (
                    <button
                      key={r.id}
                      type="button"
                      onClick={() => {
                        setActiveCustId(r.id);
                        setCustSummaryDraft(r.structured_data?.summary || "");
                        setCustSkillsDraft((r.structured_data?.skills || []).join(", "));
                      }}
                      className={`w-full text-left p-3 rounded-xl border text-xs cursor-pointer ${
                        activeCust?.id === r.id ? "bg-[#28230F] border-[#E8D27D]/50" : "bg-[#141414] border-[#292929]"
                      }`}
                    >
                      <div className="flex justify-between gap-2 font-medium text-[#F5F5F5]">
                        <span className="truncate">{r.title}</span>
                        <StatusPill status={r.status} />
                      </div>
                    </button>
                  ))}
                </div>
                {activeCust && (
                  <div className="lg:col-span-2 rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#292929] pb-3">
                      <span className="font-semibold text-[#F5F5F5]">{activeCust.title}</span>
                      <div className="flex flex-wrap gap-2">
                        <SecondaryButton onClick={() => downloadProtectedFile(`/api/resumes/${activeCust.id}/download?fmt=pdf`, `${activeCust.title}.pdf`)} className="!py-1 !px-2.5">
                          <Download className="w-3 h-3" /> PDF
                        </SecondaryButton>
                        <SecondaryButton onClick={() => downloadProtectedFile(`/api/resumes/${activeCust.id}/download?fmt=docx`, `${activeCust.title}.docx`)} className="!py-1 !px-2.5">
                          <Download className="w-3 h-3" /> DOCX
                        </SecondaryButton>
                        {activeCust.status !== "approved" && (
                          <PrimaryButton onClick={() => approveCustomizedResume(activeCust.id)} className="!py-1 !px-2.5">
                            Approve
                          </PrimaryButton>
                        )}
                      </div>
                    </div>
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                      <div className="p-3 rounded-lg bg-[#191919] border border-[#292929] space-y-1">
                        <p className="font-semibold text-[#A1A1AA]">Original Resume Summary</p>
                        <p className="text-[#71717A]">{resume?.structured_data?.summary || "No original summary"}</p>
                      </div>
                      <div className="p-3 rounded-lg bg-[#191919] border border-[#E8D27D]/30 space-y-2">
                        <p className="font-semibold text-[#E8D27D]">Tailored Summary (Editable)</p>
                        <textarea
                          rows={3}
                          value={custSummaryDraft}
                          onChange={(e) => setCustSummaryDraft(e.target.value)}
                          className="w-full p-2 rounded bg-[#141414] border border-[#292929] text-[#F5F5F5]"
                        />
                        <input
                          value={custSkillsDraft}
                          onChange={(e) => setCustSkillsDraft(e.target.value)}
                          className="w-full px-2 py-1 rounded bg-[#141414] border border-[#292929] text-[#F5F5F5]"
                        />
                        <SecondaryButton onClick={() => saveCustomizedEdits(activeCust)} disabled={busyKey === `save-r-${activeCust.id}`} className="!py-1 !px-2.5">
                          <Save className="w-3 h-3" /> Save &amp; Rebuild
                        </SecondaryButton>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        ) : tab === "outreach" ? (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-[#F5F5F5]">Personalized Cold Emails &amp; Outreach ({outreachList.length})</h2>
                <p className="text-[11px] text-[#A1A1AA]">Drafts use each contact&apos;s role and attach that job&apos;s customized resume. Sending always requires confirmation.</p>
              </div>
              <PrimaryButton onClick={generateColdEmails} disabled={busyKey === "gen-email" || approvedContacts.length === 0}>
                <Mail className="w-3.5 h-3.5" />
                <span>{busyKey === "gen-email" ? "Drafting..." : `Generate Cold Emails (${approvedContacts.length} Approved)`}</span>
              </PrimaryButton>
            </div>

            {outreachList.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">
                Approve HR/referral contacts under <strong>HR &amp; Contacts</strong>, then click Generate Cold Emails.
              </div>
            ) : (
              outreachList.map((o) => (
                <div key={o.id} className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-2.5 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#292929] pb-2">
                    <div>
                      <p className="font-semibold text-[#F5F5F5]">
                        {o.contact?.name || "Contact"} ({o.contact?.designation}) · {o.job?.title} @ {o.job?.company}
                      </p>
                      <p className="text-[11px] text-[#A1A1AA]">
                        To: {o.contact?.email || "Unavailable (Email not publicly found)"} ({o.contact?.email_verification_status || "Unavailable"}) · Attachment: {o.resume?.title || "Tailored Resume"}
                      </p>
                      {o.job?.strategy?.strategy_code && (
                        <p className="text-[11px] text-[#E8D27D]">
                          {o.job.strategy.strategy_code} ({o.job.strategy.strategy_name}): {o.job.strategy.first_action}
                        </p>
                      )}
                    </div>
                    <select
                      value={o.status || "Drafted"}
                      onChange={(e) => updateOutreachStatusAndReply(o.id, e.target.value)}
                      className="px-2.5 py-1 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[11px] text-[#E8D27D]"
                    >
                      {EXTENDED_OUTREACH_STATUSES.map((st) => (
                        <option key={st} value={st}>{st}</option>
                      ))}
                    </select>
                  </div>
                  <p className="font-medium text-[#E8D27D]">Subject: {o.email_subject}</p>
                  <pre className="whitespace-pre-wrap font-sans text-[#A1A1AA] bg-[#101010] p-3 rounded-lg border border-[#292929]">{o.email_body}</pre>
                  {o.follow_up_message && (
                    <div className="p-2.5 rounded-lg bg-[#101010] border border-[#292929] text-[11px] text-[#A1A1AA]">
                      <strong className="text-[#E8D27D]">Follow-Up Plan (Day 3–5 / {o.follow_up_date}):</strong> {o.follow_up_message}
                    </div>
                  )}
                  <div className="flex flex-wrap gap-2">
                    <SecondaryButton onClick={() => createGmailDraft(o.id)} className="!py-1 !px-2.5">
                      Create Gmail Draft
                    </SecondaryButton>
                    {o.status !== "Email sent" && o.status !== "Sent" && (
                      <PrimaryButton onClick={() => setConfirmSendDrafts([o])} className="!py-1 !px-2.5">
                        <Send className="w-3 h-3" /> Send Email
                      </PrimaryButton>
                    )}
                  </div>
                  <div className="pt-2 border-t border-[#292929] space-y-1.5">
                    <div className="flex gap-2">
                      <input
                        value={replyInputs[o.id] || ""}
                        onChange={(e) => setReplyInputs((prev) => ({ ...prev, [o.id]: e.target.value }))}
                        placeholder="Paste an HR reply here to analyze intent & draft your recommended response..."
                        className="flex-1 px-2.5 py-1 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[11px] text-[#F5F5F5]"
                      />
                      <SecondaryButton onClick={() => runAnalyzeHrReply(o.id)} disabled={busyKey === `reply-${o.id}`} className="!py-1 !px-2.5">
                        {busyKey === `reply-${o.id}` ? <Loader2 className="w-3 h-3 animate-spin" /> : "Analyze Reply"}
                      </SecondaryButton>
                    </div>
                    {replyAnalysisMap[o.id] && (
                      <div className="p-2.5 rounded-lg bg-[#101010] border border-[#E8D27D]/30 text-[11px] space-y-1">
                        <p className="text-[#E8D27D] font-semibold">
                          Detected: {replyAnalysisMap[o.id].intent} → Next Status: {replyAnalysisMap[o.id].recommended_status}
                        </p>
                        <p className="text-[#A1A1AA]">{replyAnalysisMap[o.id].recommended_action}</p>
                        <p className="text-[#86B99A] whitespace-pre-wrap">Suggested Reply: {replyAnalysisMap[o.id].suggested_reply}</p>
                      </div>
                    )}
                  </div>
                </div>
              ))
            )}
          </div>
        ) : tab === "tracker" ? (
          <div className="space-y-4">
            <h2 className="text-sm font-semibold text-[#F5F5F5]">Direct Application + HR Outreach Tracker ({selectedJobs.length})</h2>
            {selectedJobs.length === 0 ? (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">No selected jobs yet in this conversation.</div>
            ) : (
              selectedJobs.map((j) => {
                const cust = customizedResumes.find((r) => r.job_id === j.id);
                const jobOutreach = outreachList.filter((o) => o.job_id === j.id);
                const pkg = (cust?.structured_data?._application_package) || {};
                return (
                  <div key={j.id} className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3 text-xs">
                    <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="font-semibold text-[#F5F5F5]">{j.title} — {j.company}</span>
                          <StatusPill status={j.application_status || "Shortlisted"} />
                          {pkg.cover_letter && (
                            <span className="px-2 py-0.5 rounded bg-[#28230F] text-[#E8D27D] text-[10px]">
                              Application Ready Package
                            </span>
                          )}
                        </div>
                        <p className="text-[11px] text-[#A1A1AA]">
                          Route A (Direct Apply) + Route B (HR Outreach) · Resume: {cust ? `${cust.title} (${cust.status})` : "Pending"} · Cover Letter: {pkg.cover_letter ? "Ready" : "Will auto-build"} · Emails: {jobOutreach.length}
                        </p>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <PrimaryButton
                          onClick={() => setActiveApplyJob({ job: j, cust, pkg, jobOutreach })}
                          className="!py-1.5 !px-3"
                        >
                          <Rocket className="w-3.5 h-3.5" />
                          <span>One-Click Apply Package</span>
                        </PrimaryButton>
                        <a href={j.application_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 px-3 py-1.5 rounded-lg bg-[#191919] border border-[#292929] text-[#E8D27D] font-medium">
                          Official Apply <ExternalLink className="w-3 h-3" />
                        </a>
                        {j.application_status !== "Applied" && (
                          <SecondaryButton onClick={() => updateJobStage(j.id, "Applied")} className="!py-1.5 !px-3">
                            Confirm Applied
                          </SecondaryButton>
                        )}
                        <select
                          value={j.application_status || "Shortlisted"}
                          onChange={(e) => updateJobStage(j.id, e.target.value)}
                          className="px-2.5 py-1.5 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                        >
                          {TRACKER_STAGES.map((st) => (
                            <option key={st} value={st}>{st}</option>
                          ))}
                        </select>
                        <SecondaryButton
                          onClick={() => {
                            setIvJobId(j.id);
                            setTab("interview");
                          }}
                          className="!py-1.5 !px-2.5"
                        >
                          Interview Prep →
                        </SecondaryButton>
                      </div>
                    </div>
                  </div>
                );
              })
            )}
          </div>
        ) : (
          /* JOB-SPECIFIC INTERVIEW PREPARATION INSIDE THIS CHAT */
          <div className="space-y-4">
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 rounded-xl border border-[#292929] bg-[#141414] p-4">
              <div className="flex-1">
                <p className="text-[11px] uppercase tracking-wider text-[#A1A1AA] mb-1">Separate Prep Per Applied Job</p>
                <select
                  value={ivJobId}
                  onChange={(e) => setIvJobId(e.target.value)}
                  className="w-full px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-xs text-[#F5F5F5]"
                >
                  {(selectedJobs.length > 0 ? selectedJobs : jobs).map((j) => (
                    <option key={j.id} value={j.id}>
                      {j.title} — {j.company} ({j.match_score ?? 0}%)
                    </option>
                  ))}
                </select>
              </div>
              <div className="flex flex-wrap gap-2">
                <SecondaryButton onClick={() => generatePrepForJob(ivJobId)} disabled={!ivJobId || busyKey === `iv-${ivJobId}`}>
                  {busyKey === `iv-${ivJobId}` ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Sparkles className="w-3.5 h-3.5 text-[#E8D27D]" />}
                  <span>Generate Prep Kit</span>
                </SecondaryButton>
                <PrimaryButton onClick={() => startMockForJob(ivJobId, "mock_technical")} disabled={!ivJobId || busyKey === `mk-${ivJobId}`}>
                  <Play className="w-3.5 h-3.5" /> Start Mock
                </PrimaryButton>
              </div>
            </div>

            {activeIvPrep || activeIvMock ? (
              <div className="rounded-xl border border-[#292929] bg-[#141414] p-4 space-y-3 text-xs">
                <div className="flex flex-wrap gap-1.5">
                  {[
                    ["company_questions", "Company Research"],
                    ["technical_questions", "Technical"],
                    ["dsa_questions", "DSA"],
                    ["sql_dbms_questions", "SQL & DBMS"],
                    ["project_questions", "Projects"],
                    ["hr_questions", "HR"],
                    ["mock", "Mock Interview"],
                  ].map(([k, lbl]) => (
                    <button
                      key={k}
                      type="button"
                      onClick={() => setIvSection(k)}
                      className={`px-2.5 py-1 rounded-lg border cursor-pointer ${
                        ivSection === k ? "bg-[#28230F] text-[#E8D27D] border-[#E8D27D]/40" : "bg-[#191919] text-[#A1A1AA] border-[#292929]"
                      }`}
                    >
                      {lbl}
                    </button>
                  ))}
                </div>

                {ivSection === "mock" ? (
                  activeIvMock ? (
                    <div className="space-y-3">
                      <div className="flex justify-between text-[#E8D27D] font-semibold">
                        <span>1-Question-at-a-Time Mock Interview</span>
                        <span>Avg: {activeIvMock.average_score || 0}/10</span>
                      </div>
                      <div className="space-y-2 max-h-64 overflow-y-auto">
                        {(activeIvMock.messages || []).map((m: any, idx: number) =>
                          m.role === "interviewer" ? (
                            <div key={idx} className="p-3 rounded-lg bg-[#101010] border border-[#E8D27D]/30 text-[#F5F5F5]">
                              <strong>Interviewer:</strong> {m.question}
                            </div>
                          ) : (
                            <div key={idx} className="p-3 rounded-lg bg-[#191919] border border-[#292929] space-y-1">
                              <div className="flex justify-between text-[#86B99A]"><strong>Your Answer</strong><span>{m.score}/10</span></div>
                              <p className="text-[#A1A1AA]">{m.answer}</p>
                              <p className="text-[#DDBB72]">{m.feedback}</p>
                            </div>
                          )
                        )}
                      </div>
                      <div className="flex gap-2">
                        <input
                          value={mockAnswer}
                          onChange={(e) => setMockAnswer(e.target.value)}
                          placeholder="Type your answer..."
                          className="flex-1 px-3 py-2 rounded-lg bg-[#1B1B1B] border border-[#292929] text-[#F5F5F5]"
                        />
                        <PrimaryButton onClick={() => submitMockAnswer(activeIvMock.id)} disabled={busyKey === "mk-ans"}>Submit</PrimaryButton>
                      </div>
                    </div>
                  ) : (
                    <p className="text-[#71717A]">Click Start Mock above for this job.</p>
                  )
                ) : (
                  <div className="space-y-2">
                    {((activeIvPrep?.prep_kit || {})[ivSection] || []).map((q: any, idx: number) => (
                      <div key={idx} className="p-3 rounded-lg bg-[#101010] border border-[#292929] space-y-1">
                        <p className="font-semibold text-[#E8D27D]">Q{idx + 1}: {q.question}</p>
                        <p className="text-[#A1A1AA]">{q.sample_answer}</p>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              <div className="rounded-xl border border-dashed border-[#292929] p-8 text-center text-xs text-[#A1A1AA]">
                Select an applied/shortlisted job above and click Generate Prep Kit.
              </div>
            )}
          </div>
        )}
      </div>

      {/* Chat Composer ONLY on Chat tab */}
      {tab === "chat" && (
        <div className="sticky bottom-0 pt-2 bg-[#101010]/95 backdrop-blur">
          {composer}
        </div>
      )}

      {/* Explicit Gmail Send Confirmation Modal */}
      {confirmSendDrafts.length > 0 && (
        <div className="fixed inset-0 bg-black/80 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] cp-surface-sheen cp-modal-enter rounded-2xl max-w-md w-full p-5 space-y-4">
            <div className="flex items-center gap-2 text-[#E8D27D] font-semibold text-sm">
              <ShieldCheck className="w-5 h-5" />
              <span>Confirm Sending Email via Gmail</span>
            </div>
            {confirmSendDrafts.map((d) => (
              <div key={d.id} className="p-3 rounded-xl bg-[#191919] border border-[#292929] text-xs space-y-1">
                <p className="text-[#F5F5F5] font-medium">To: {d.contact?.email || "(Missing verified email)"}</p>
                <p className="text-[#A1A1AA]">Subject: {d.email_subject}</p>
                <p className="text-[#E8D27D]">Attachment: {d.resume?.title || "Tailored Resume"}</p>
              </div>
            ))}
            <div className="flex justify-end gap-2">
              <SecondaryButton onClick={() => setConfirmSendDrafts([])}>Cancel</SecondaryButton>
              <PrimaryButton onClick={confirmAndSendEmails} disabled={busyKey === "send-emails"}>Yes, Send Approved Email</PrimaryButton>
            </div>
          </div>
        </div>
      )}

      {/* One-Click Assisted Application Ready Modal */}
      {activeApplyJob && (
        <div className="fixed inset-0 bg-black/80 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] cp-surface-sheen cp-modal-enter rounded-2xl max-w-2xl w-full max-h-[88vh] overflow-y-auto p-5 space-y-4 text-xs">
            <div className="flex items-start justify-between gap-2 border-b border-[#292929] pb-3">
              <div>
                <h3 className="text-sm font-semibold text-[#F5F5F5]">
                  Application Ready: {activeApplyJob.job.title} — {activeApplyJob.job.company}
                </h3>
                <p className="text-[11px] text-[#A1A1AA] mt-0.5">
                  Review your prepared profile fields, cover letter, and tailored resume below. Open the official portal, stop cleanly at any CAPTCHA/MFA check, and confirm only after final submission.
                </p>
              </div>
              <button type="button" onClick={() => setActiveApplyJob(null)} className="text-[#71717A] hover:text-[#F5F5F5] cursor-pointer">
                <X className="w-4 h-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {[
                ["Full Name", activeApplyJob.pkg?.form_data?.full_name || userProfile?.full_name || ""],
                ["Email", activeApplyJob.pkg?.form_data?.email || userProfile?.email || ""],
                ["Phone", activeApplyJob.pkg?.form_data?.phone || userProfile?.phone || ""],
                ["Location", activeApplyJob.pkg?.form_data?.location || userProfile?.location || ""],
                ["LinkedIn URL", activeApplyJob.pkg?.form_data?.linkedin_url || userProfile?.linkedin_url || ""],
                ["GitHub / Portfolio", activeApplyJob.pkg?.form_data?.github_url || userProfile?.github_url || ""],
              ].map(([lbl, val]) => (
                <div key={lbl} className="p-2.5 rounded-xl bg-[#101010] border border-[#292929] flex items-center justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-[10px] text-[#71717A]">{lbl}</div>
                    <div className="text-[#F5F5F5] truncate">{val || "Not set in profile"}</div>
                  </div>
                  {val && (
                    <button
                      type="button"
                      onClick={() => {
                        navigator.clipboard?.writeText(val);
                        setNotice(`Copied ${lbl}`);
                      }}
                      className="p-1.5 rounded bg-[#191919] text-[#E8D27D] cursor-pointer shrink-0"
                      title={`Copy ${lbl}`}
                    >
                      <Copy className="w-3 h-3" />
                    </button>
                  )}
                </div>
              ))}
            </div>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <span className="font-semibold text-[#E8D27D]">JD-Specific Cover Letter</span>
                {(activeApplyJob.pkg?.cover_letter || activeApplyJob.pkg?.form_data?.why_this_company_and_role) && (
                  <button
                    type="button"
                    onClick={() => {
                      navigator.clipboard?.writeText(activeApplyJob.pkg?.cover_letter || activeApplyJob.pkg?.form_data?.why_this_company_and_role);
                      setNotice("Copied Cover Letter.");
                    }}
                    className="inline-flex items-center gap-1 text-[11px] text-[#E8D27D] hover:underline cursor-pointer"
                  >
                    <Copy className="w-3 h-3" /> Copy Cover Letter
                  </button>
                )}
              </div>
              <div className="p-3 rounded-xl bg-[#101010] border border-[#292929] text-[#A1A1AA] whitespace-pre-wrap leading-relaxed max-h-44 overflow-y-auto">
                {activeApplyJob.pkg?.cover_letter || activeApplyJob.pkg?.form_data?.why_this_company_and_role || "Click Continue with Selected in Jobs/Contacts to auto-generate a tailored cover letter."}
              </div>
            </div>

            {activeApplyJob.cust && (
              <div className="p-3 rounded-xl bg-[#101010] border border-[#292929] flex flex-wrap items-center justify-between gap-2">
                <div>
                  <div className="font-semibold text-[#F5F5F5]">{activeApplyJob.cust.title}</div>
                  <div className="text-[11px] text-[#71717A]">Tailored for {activeApplyJob.job.company}</div>
                </div>
                <div className="flex gap-2">
                  <SecondaryButton
                    onClick={() => downloadProtectedFile(`/api/resumes/${activeApplyJob.cust.id}/download?fmt=pdf`, `${activeApplyJob.cust.title}.pdf`)}
                    className="!py-1 !px-2.5"
                  >
                    <Download className="w-3 h-3" /> PDF
                  </SecondaryButton>
                  <SecondaryButton
                    onClick={() => downloadProtectedFile(`/api/resumes/${activeApplyJob.cust.id}/download?fmt=docx`, `${activeApplyJob.cust.title}.docx`)}
                    className="!py-1 !px-2.5"
                  >
                    <Download className="w-3 h-3" /> DOCX
                  </SecondaryButton>
                </div>
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-[#292929]">
              <a
                href={activeApplyJob.job.application_url}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 px-4 py-2 rounded-xl bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] font-semibold"
              >
                <span>Open Official Application Page</span>
                <ExternalLink className="w-3.5 h-3.5" />
              </a>
              <div className="flex items-center gap-2">
                <SecondaryButton onClick={() => setActiveApplyJob(null)}>Close</SecondaryButton>
                <PrimaryButton
                  onClick={async () => {
                    await updateJobStage(activeApplyJob.job.id, "Applied");
                    setActiveApplyJob(null);
                    setNotice("Marked as Applied after your confirmation.");
                  }}
                >
                  <CheckCircle2 className="w-3.5 h-3.5" /> Confirm I Submitted Application
                </PrimaryButton>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
