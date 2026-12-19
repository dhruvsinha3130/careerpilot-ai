"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  Briefcase,
  Check,
  Edit3,
  FileText,
  GraduationCap,
  KanbanSquare,
  LogOut,
  Mail,
  Menu,
  MessageSquarePlus,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Search,
  Settings,
  Trash2,
  User,
  Users,
  X,
} from "lucide-react";
import {
  apiFetch,
  clearAuthSession,
  ensureFreshAuthSession,
  getStoredUser,
  getToken,
  setAuthSession,
} from "@/lib/api";
import { getSupabaseBrowserClient } from "@/lib/supabaseClient";
import {
  BackendConnectionSnapshot,
  getConnectionSnapshot,
  initializeBackendConnection,
  resetConnectionSnapshot,
  subscribeConnectionState,
} from "@/lib/backendConnection";
import CareerPilotEmblem from "@/components/CareerPilotEmblem";

export const ACTIVE_CONV_KEY = "cp_active_conversation_id";

export function dispatchActiveConversation(convId: string) {
  if (typeof window !== "undefined") {
    localStorage.setItem(ACTIVE_CONV_KEY, convId);
    window.dispatchEvent(new CustomEvent("cp:conversation-selected", { detail: { convId } }));
  }
}

export default function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [mobileOpen, setMobileOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [user, setUser] = useState<{ email: string; full_name?: string } | null>(null);
  const [ready, setReady] = useState(false);

  const [conversations, setConversations] = useState<any[]>([]);
  const [hasMoreChats, setHasMoreChats] = useState(false);
  const [loadingChats, setLoadingChats] = useState(false);
  const [chatsError, setChatsError] = useState("");
  const chatsOffsetRef = useRef(0);
  const chatsInFlightRef = useRef(false);
  const [activeConvId, setActiveConvId] = useState<string>("");
  const [searchQuery, setSearchQuery] = useState("");
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [deleting, setDeleting] = useState(false);
  const [sidebarError, setSidebarError] = useState("");
  const [conn, setConn] = useState<BackendConnectionSnapshot>(() => getConnectionSnapshot());

  const loadConversations = useCallback(async (q = "", append = false) => {
    if (chatsInFlightRef.current && !append) return [];
    chatsInFlightRef.current = true;
    setLoadingChats(true);
    setChatsError("");
    const offset = append ? chatsOffsetRef.current : 0;
    try {
      const qs = new URLSearchParams({ limit: "20", offset: String(offset) });
      if (q.trim()) qs.set("q", q.trim());
      const res = await apiFetch(`/api/conversations?${qs.toString()}`, {
        timeoutMs: 25000,
        retries: 1,
      });
      const list = res.conversations || [];
      setHasMoreChats(Boolean(res.has_more));
      if (append) {
        setConversations((prev) => {
          const seen = new Set(prev.map((p) => p.id));
          const next = [...prev, ...list.filter((item: any) => !seen.has(item.id))];
          chatsOffsetRef.current = next.length;
          return next;
        });
      } else {
        setConversations(list);
        chatsOffsetRef.current = list.length;
      }
      return list;
    } catch (err: any) {
      if (err?.status !== 401) {
        setChatsError("History loading paused — retry when connected.");
      }
      return [];
    } finally {
      chatsInFlightRef.current = false;
      setLoadingChats(false);
    }
  }, []);

  useEffect(() => {
    const unsub = subscribeConnectionState(setConn);
    return unsub;
  }, []);

  const isPublicAuthRoute = pathname === "/login" || pathname.startsWith("/auth/");

  useEffect(() => {
    if (isPublicAuthRoute) {
      setReady(true);
      return;
    }
    const token = getToken();
    if (!token) {
      router.replace("/login");
      return;
    }
    setUser(getStoredUser());
    setReady(true);
    const savedId = typeof window !== "undefined" ? localStorage.getItem(ACTIVE_CONV_KEY) || "" : "";
    setActiveConvId(savedId);

    // Proactively refresh expiring tokens without kicking user out on temporary disconnects
    ensureFreshAuthSession().catch(() => {});

    // Automatically verify backend & AI provider in background; restore chat list once connected
    initializeBackendConnection().then((snap) => {
      if (snap.state === "connected") {
        loadConversations();
      }
    });

    const keepalive = setInterval(() => {
      ensureFreshAuthSession().catch(() => {});
    }, 60000);

    const onFocus = () => {
      ensureFreshAuthSession().catch(() => {});
    };
    window.addEventListener("focus", onFocus);

    const sb = getSupabaseBrowserClient();
    const { data: sub } = sb
      ? sb.auth.onAuthStateChange((event, session) => {
          if (event === "TOKEN_REFRESHED" && session?.access_token) {
            const u = session.user;
            const prev = getStoredUser();
            setAuthSession(
              session.access_token,
              {
                id: u?.id || prev?.id || "",
                email: u?.email || prev?.email || "",
                full_name: (u?.user_metadata as any)?.full_name || prev?.full_name || "",
              },
              {
                refresh_token: session.refresh_token,
                expires_in: session.expires_in,
                expires_at: session.expires_at,
              }
            );
          }
        })
      : { data: { subscription: null } };

    return () => {
      clearInterval(keepalive);
      window.removeEventListener("focus", onFocus);
      sub?.subscription?.unsubscribe();
    };
  }, [isPublicAuthRoute, router, loadConversations]);

  useEffect(() => {
    const onRefresh = () => loadConversations(searchQuery);
    const onSelected = (e: any) => {
      const cid = e?.detail?.convId || "";
      setActiveConvId(cid);
      loadConversations(searchQuery);
    };
    window.addEventListener("cp:refresh-workflow", onRefresh);
    window.addEventListener("cp:conversation-selected", onSelected);
    return () => {
      window.removeEventListener("cp:refresh-workflow", onRefresh);
      window.removeEventListener("cp:conversation-selected", onSelected);
    };
  }, [loadConversations, searchQuery]);

  if (isPublicAuthRoute) {
    return <>{children}</>;
  }

  if (!ready) {
    return (
      <div className="min-h-screen bg-[#090909] cp-ambient-bg flex items-center justify-center text-[#A1A1AA]">
        <div className="flex items-center gap-3">
          <CareerPilotEmblem size="xs" active interactive={false} />
          <span className="text-sm">Loading CareerPilot AI...</span>
        </div>
      </div>
    );
  }

  const handleNewChat = async () => {
    try {
      const res = await apiFetch("/api/conversations", {
        method: "POST",
        body: JSON.stringify({ title: "New Job Search" }),
      });
      const cid = res.conversation?.id;
      if (cid) {
        setActiveConvId(cid);
        dispatchActiveConversation(cid);
      }
      await loadConversations(searchQuery);
      setMobileOpen(false);
      if (pathname !== "/") router.push("/");
    } catch {
      // ignore cleanly
    }
  };

  const handleSelectChat = (cid: string) => {
    setActiveConvId(cid);
    dispatchActiveConversation(cid);
    setMobileOpen(false);
    if (pathname !== "/") router.push("/");
  };

  const handleRenameSubmit = async (cid: string) => {
    const title = renameText.trim();
    if (!title) {
      setRenamingId(null);
      return;
    }
    try {
      setSidebarError("");
      await apiFetch(`/api/conversations/${cid}`, {
        method: "PUT",
        body: JSON.stringify({ title }),
      });
      setRenamingId(null);
      await loadConversations(searchQuery);
    } catch (err: any) {
      setSidebarError(err?.message || "Could not rename chat.");
      setRenamingId(null);
    }
  };

  const handleDeleteChat = async (cid: string) => {
    if (deleting) return;
    setDeleting(true);
    setSidebarError("");
    try {
      await apiFetch(`/api/conversations/${cid}`, { method: "DELETE" });
    } catch (err: any) {
      const msg = (err?.message || "").toLowerCase();
      if (!msg.includes("not found") && !msg.includes("404")) {
        setSidebarError(err?.message || "Could not delete chat.");
        setDeleting(false);
        return;
      }
    }
    try {
      setConfirmDeleteId(null);
      setConversations((prev) => prev.filter((c) => c.id !== cid));
      const list = await loadConversations(searchQuery);
      if (activeConvId === cid) {
        if (list.length > 0) {
          handleSelectChat(list[0].id);
        } else {
          setActiveConvId("");
          if (typeof window !== "undefined") localStorage.removeItem(ACTIVE_CONV_KEY);
          window.dispatchEvent(new CustomEvent("cp:conversation-selected", { detail: { convId: "" } }));
        }
      }
    } finally {
      setDeleting(false);
    }
  };

  const handleLogout = () => {
    clearAuthSession();
    resetConnectionSnapshot();
    router.push("/login");
  };

  return (
    <div className="h-screen w-full bg-[#090909] text-[#F5F5F5] flex overflow-hidden">
      {mobileOpen && (
        <div
          className="fixed inset-0 bg-black/75 z-40 lg:hidden"
          onClick={() => setMobileOpen(false)}
        />
      )}

      {/* SIMPLE CHATGPT-INSPIRED FIXED SIDEBAR */}
      <aside
        className={`fixed lg:static inset-y-0 left-0 z-50 h-screen bg-[#0D0D0D] border-r border-[#292929] flex flex-col transition-all duration-300 ease-[cubic-bezier(0.22,1,0.36,1)] shrink-0 ${mobileOpen ? "translate-x-0" : "-translate-x-full lg:translate-x-0"
          } ${sidebarCollapsed ? "lg:w-[68px]" : "w-68"}`}
      >
        {/* Top Brand + New Chat */}
        <div className="p-3 border-b border-[#292929] space-y-2.5 shrink-0">
          <div className="flex items-center justify-between gap-2">
            <Link
              href="/"
              onClick={() => setMobileOpen(false)}
              className="flex items-center gap-2.5 min-w-0 group"
            >
              <CareerPilotEmblem size="xs" interactive={false} />
              {!sidebarCollapsed && (
                <span className="font-semibold text-sm text-[#F5F5F5] group-hover:text-[#E8D27D] transition-colors truncate">
                  CareerPilot
                </span>
              )}
            </Link>

            <button
              type="button"
              onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
              className="hidden lg:flex p-1.5 rounded-md text-[#71717A] hover:text-[#F5F5F5] hover:bg-[#191919] cursor-pointer"
              title={sidebarCollapsed ? "Expand sidebar" : "Collapse sidebar"}
              aria-label="Toggle sidebar"
            >
              {sidebarCollapsed ? <PanelLeftOpen className="w-4 h-4" /> : <PanelLeftClose className="w-4 h-4" />}
            </button>

            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="lg:hidden p-1.5 text-[#A1A1AA] hover:text-[#F5F5F5]"
              aria-label="Close navigation"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <button
            type="button"
            onClick={handleNewChat}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 rounded-xl bg-[#191919] hover:bg-[#222222] border border-[#292929] hover:border-[#E8D27D]/45 text-xs font-medium text-[#F5F5F5] transition-all duration-150 active:scale-[0.98] cursor-pointer"
            title="Start a new independent job search project"
          >
            <MessageSquarePlus className="w-4 h-4 text-[#E8D27D] shrink-0" />
            {!sidebarCollapsed && <span>New Chat</span>}
          </button>

          {!sidebarCollapsed && (
            <div className="relative">
              <Search className="w-3.5 h-3.5 text-[#71717A] absolute left-2.5 top-2.5" />
              <input
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  loadConversations(e.target.value);
                }}
                placeholder="Search chats..."
                className="w-full pl-8 pr-2.5 py-1.5 rounded-lg bg-[#141414] border border-[#292929] text-xs text-[#F5F5F5] placeholder:text-[#71717A] focus:outline-none focus:border-[#E8D27D]/50"
              />
            </div>
          )}
        </div>

        {/* Chat History List */}
        <div className="flex-1 min-h-0 overflow-y-auto px-2.5 py-3 space-y-1">
          {!sidebarCollapsed && (
            <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[#71717A]">
              Chat History
            </div>
          )}
          {!sidebarCollapsed && loadingChats && conversations.length === 0 ? (
            <p className="px-2 py-3 text-xs text-[#71717A]">Loading recent chats in background...</p>
          ) : !sidebarCollapsed && chatsError && conversations.length === 0 ? (
            <div className="px-2 py-3 space-y-1.5 text-xs">
              <p className="text-[#A1A1AA]">{chatsError}</p>
              <button
                type="button"
                onClick={() => loadConversations(searchQuery)}
                className="text-[#E8D27D] hover:underline cursor-pointer"
              >
                Retry loading history
              </button>
            </div>
          ) : !sidebarCollapsed && conversations.length === 0 ? (
            <p className="px-2 py-3 text-xs text-[#71717A]">
              No conversations yet. Start a search or click New Chat.
            </p>
          ) : (
            <>
              {conversations.map((c) => {
                const isActive = pathname === "/" && activeConvId === c.id;
                return (
                  <div
                    key={c.id}
                    className={`group flex items-center justify-between gap-1 px-2.5 py-2 rounded-lg text-xs transition-all duration-150 ${isActive
                      ? "bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30 border-l-2 border-l-[#E8D27D] shadow-[inset_0_1px_0_rgba(240,223,160,0.08)]"
                      : "text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#191919] hover:translate-x-0.5"
                      }`}
                  >
                    {sidebarCollapsed ? (
                      <button
                        type="button"
                        onClick={() => handleSelectChat(c.id)}
                        className="w-full flex justify-center cursor-pointer"
                        title={c.title}
                      >
                        <span className="w-2 h-2 rounded-full bg-[#E8D27D]/70" />
                      </button>
                    ) : renamingId === c.id ? (
                      <div className="flex items-center gap-1 w-full">
                        <input
                          value={renameText}
                          onChange={(e) => setRenameText(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter") handleRenameSubmit(c.id);
                            if (e.key === "Escape") setRenamingId(null);
                          }}
                          autoFocus
                          className="flex-1 min-w-0 px-2 py-0.5 rounded bg-[#141414] border border-[#E8D27D]/40 text-xs text-[#F5F5F5] focus:outline-none"
                        />
                        <button
                          type="button"
                          onClick={() => handleRenameSubmit(c.id)}
                          className="text-[#86B99A] p-0.5 cursor-pointer"
                        >
                          <Check className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    ) : (
                      <>
                        <button
                          type="button"
                          onClick={() => handleSelectChat(c.id)}
                          className="flex-1 min-w-0 text-left truncate cursor-pointer"
                          title={c.title}
                        >
                          {c.title}
                        </button>
                        <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity shrink-0">
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setRenamingId(c.id);
                              setRenameText(c.title || "");
                            }}
                            title="Rename chat"
                            className="p-1 text-[#71717A] hover:text-[#E8D27D] cursor-pointer"
                          >
                            <Edit3 className="w-3 h-3" />
                          </button>
                          <button
                            type="button"
                            onClick={(e) => {
                              e.stopPropagation();
                              setConfirmDeleteId(c.id);
                            }}
                            title="Delete chat"
                            className="p-1 text-[#71717A] hover:text-[#E28A8A] cursor-pointer"
                          >
                            <Trash2 className="w-3 h-3" />
                          </button>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
              {!sidebarCollapsed && hasMoreChats && (
                <button
                  type="button"
                  disabled={loadingChats}
                  onClick={() => loadConversations(searchQuery, true)}
                  className="w-full py-1.5 text-[11px] text-[#E8D27D] hover:underline text-center cursor-pointer disabled:opacity-50"
                >
                  {loadingChats ? "Loading older chats..." : "Load older chats"}
                </button>
              )}
            </>
          )}
        </div>

        {/* Bottom: Separated Backend & AI Provider Connection Indicators + Agent Center + Settings + Profile + Logout */}
        <div className="p-2.5 border-t border-[#292929] space-y-1 shrink-0">
          {!sidebarCollapsed && (
            <div className="px-2.5 py-2 mb-1 rounded-lg bg-[#141414] border border-[#292929] space-y-1.5 text-[11px]">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 min-w-0">
                  <span
                    className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                      conn.state === "connected"
                        ? "bg-[#86B99A]"
                        : conn.state === "failed"
                        ? "bg-[#E28A8A]"
                        : "bg-[#E8D27D] animate-pulse"
                    }`}
                  />
                  <span className="text-[#A1A1AA]">
                    Backend:{" "}
                    <strong
                      className={
                        conn.state === "connected"
                          ? "text-[#86B99A] font-medium"
                          : conn.state === "failed"
                          ? "text-[#E28A8A] font-medium"
                          : "text-[#E8D27D] font-medium"
                      }
                    >
                      {conn.state === "connected"
                        ? "Connected"
                        : conn.state === "reconnecting"
                        ? "Reconnecting"
                        : conn.state === "failed"
                        ? conn.failureKind === "cold_start"
                          ? "Sleeping"
                          : "Disconnected"
                        : "Connecting"}
                    </strong>
                  </span>
                </div>
                {(conn.state === "failed" || conn.state === "reconnecting") && (
                  <button
                    type="button"
                    onClick={() =>
                      initializeBackendConnection({ reconnecting: true, force: true }).then((s) => {
                        if (s.state === "connected") loadConversations(searchQuery);
                      })
                    }
                    className="inline-flex items-center gap-1 text-[10px] text-[#E8D27D] hover:underline shrink-0 cursor-pointer"
                    title={conn.error || "Reconnect backend"}
                  >
                    <RefreshCw className="w-2.5 h-2.5" />
                    <span>Reconnect</span>
                  </button>
                )}
              </div>

              <div className="flex items-center justify-between gap-2 pt-1 border-t border-[#222222]">
                <span className="text-[#71717A]">
                  AI Provider: <span className="text-[#F5F5F5]">{conn.aiProviderLabel || "Gemini"}</span>
                </span>
                <span
                  className={
                    conn.aiStatus === "connected"
                      ? "text-[#86B99A] font-medium"
                      : conn.aiStatus === "connecting"
                      ? "text-[#E8D27D] font-medium"
                      : "text-[#71717A] font-medium"
                  }
                >
                  {conn.aiStatus === "connected"
                    ? "Connected"
                    : conn.aiStatus === "connecting"
                    ? "Connecting"
                    : "Disconnected"}
                </span>
              </div>
            </div>
          )}

          {!sidebarCollapsed && (
            <div className="px-2 pb-1 text-[10px] font-semibold uppercase tracking-wider text-[#71717A]">
              Workspace
            </div>
          )}
          {([
            { id: "resume", label: "Resume Profile", icon: FileText },
            { id: "jobs", label: "Jobs", icon: Briefcase },
            { id: "contacts", label: "HR & Contacts", icon: Users },
            { id: "outreach", label: "Cold Emails", icon: Mail },
            { id: "tracker", label: "Apply & Status", icon: KanbanSquare },
            { id: "interview", label: "Interview Prep", icon: GraduationCap },
          ] as const).map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => {
                  setMobileOpen(false);
                  if (pathname === "/") {
                    window.dispatchEvent(new CustomEvent("cp:tab-selected", { detail: { tab: item.id } }));
                  } else {
                    router.push(`/?tab=${item.id}`);
                  }
                }}
                className="w-full flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-xs font-medium text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#191919] transition-all duration-150 cursor-pointer"
                title={item.label}
              >
                <Icon className="w-4 h-4 shrink-0 text-[#E8D27D]/75" />
                {!sidebarCollapsed && <span>{item.label}</span>}
              </button>
            );
          })}

          <div className="h-px bg-[#222222] my-1" />

          <Link
            href="/settings"
            onClick={() => setMobileOpen(false)}
            className={`flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-xs font-medium transition-all duration-150 ${pathname === "/settings"
              ? "bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30"
              : "text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#191919]"
              }`}
          >
            <Settings className="w-4 h-4 shrink-0" />
            {!sidebarCollapsed && <span>Settings</span>}
          </Link>

          <Link
            href="/profile-analysis"
            onClick={() => setMobileOpen(false)}
            className={`flex items-center gap-2.5 px-2.5 py-2 rounded-lg text-xs font-medium transition-all duration-150 ${pathname === "/profile-analysis"
              ? "bg-[#28230F] text-[#E8D27D] border border-[#E8D27D]/30"
              : "text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#191919]"
              }`}
          >
            <User className="w-4 h-4 shrink-0" />
            {!sidebarCollapsed && <span>Profile</span>}
          </Link>

          <div className="flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg bg-[#141414] border border-[#292929]">
            <div className="flex items-center gap-2 min-w-0">
              <div className="w-7 h-7 rounded-full bg-[#28230F] border border-[#E8D27D]/30 flex items-center justify-center text-xs font-semibold text-[#E8D27D] shrink-0">
                {(user?.full_name || user?.email || "U").charAt(0).toUpperCase()}
              </div>
              {!sidebarCollapsed && (
                <div className="min-w-0">
                  <div className="text-xs font-medium text-[#F5F5F5] leading-tight">
                    {user?.full_name || "CareerPilot User"}
                  </div>
                  <div className="text-[11px] text-[#71717A] break-all leading-tight mt-0.5">
                    {user?.email || ""}
                  </div>
                </div>
              )}
            </div>
            {!sidebarCollapsed && (
              <button
                type="button"
                onClick={handleLogout}
                title="Logout"
                aria-label="Logout"
                className="p-1.5 rounded-md text-[#71717A] hover:text-[#E28A8A] hover:bg-[#191919] cursor-pointer shrink-0"
              >
                <LogOut className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>
      </aside>

      {/* MAIN WORKSPACE */}
      <div className="flex-1 flex flex-col min-w-0 h-screen overflow-hidden bg-[#101010] cp-ambient-bg">
        <header className="h-12 border-b border-[#292929] bg-[#0D0D0D]/95 backdrop-blur px-4 lg:px-6 flex items-center justify-between shrink-0 z-30 lg:hidden">
          <button
            type="button"
            onClick={() => setMobileOpen(true)}
            className="p-1.5 rounded-md text-[#A1A1AA] hover:text-[#F5F5F5] hover:bg-[#191919]"
            aria-label="Open navigation"
          >
            <Menu className="w-5 h-5" />
          </button>
          <span className="text-sm font-medium text-[#F5F5F5]">CareerPilot AI</span>
          <button
            type="button"
            onClick={handleNewChat}
            className="p-1.5 rounded-md text-[#E8D27D]"
            aria-label="New Chat"
          >
            <MessageSquarePlus className="w-4 h-4" />
          </button>
        </header>

        <main className="flex-1 min-h-0 min-w-0 overflow-y-auto w-full flex flex-col">
          <div className="flex-1 min-h-0 w-full max-w-5xl mx-auto px-4 lg:px-8 flex flex-col">
            {children}
          </div>
        </main>
      </div>

      {/* Delete Chat Confirmation Modal */}
      {confirmDeleteId && (
        <div className="fixed inset-0 bg-black/75 z-50 flex items-center justify-center p-4">
          <div className="bg-[#141414] border border-[#292929] cp-surface-sheen cp-modal-enter rounded-2xl max-w-sm w-full p-5 space-y-4">
            <h3 className="text-sm font-semibold text-[#F5F5F5]">Delete Conversation?</h3>
            <p className="text-xs text-[#A1A1AA] leading-relaxed">
              This removes this chat&apos;s messages and drafts. Shared uploaded resumes referenced by other chats remain safe.
            </p>
            {sidebarError && (
              <p className="text-xs text-[#E28A8A]">{sidebarError}</p>
            )}
            <div className="flex justify-end gap-2">
              <button
                type="button"
                disabled={deleting}
                onClick={() => {
                  setConfirmDeleteId(null);
                  setSidebarError("");
                }}
                className="px-3 py-1.5 rounded-lg bg-[#191919] border border-[#292929] text-xs text-[#A1A1AA] cursor-pointer disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={deleting}
                onClick={() => handleDeleteChat(confirmDeleteId)}
                className="px-3 py-1.5 rounded-lg bg-[#261616] border border-[#492727] text-xs text-[#E28A8A] font-medium cursor-pointer disabled:opacity-50"
              >
                {deleting ? "Deleting..." : "Delete Chat"}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
