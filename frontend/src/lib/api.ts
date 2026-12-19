import { getSupabaseBrowserClient } from "@/lib/supabaseClient";

const IS_PRODUCTION = process.env.NODE_ENV === "production";
const ENV_API_URL = (process.env.NEXT_PUBLIC_API_URL || "").trim().replace(/\/$/, "");

export function isLocalHostname(): boolean {
  if (IS_PRODUCTION || typeof window === "undefined") return false;
  const h = window.location.hostname;
  return h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}

export const DEFAULT_API_BASE = ENV_API_URL || (IS_PRODUCTION ? "" : "http://localhost:8000");

export const API_BASE = DEFAULT_API_BASE;

export class ApiError extends Error {
  status: number;
  code?: string;
  retryAfterSeconds?: number;

  constructor(message: string, status = 500, code?: string, retryAfterSeconds?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

export function getActiveApiBase(): string {
  if (typeof window !== "undefined") {
    if (!IS_PRODUCTION && isLocalHostname()) {
      const cached = sessionStorage.getItem("cp_api_base");
      if (cached) return cached;
      return DEFAULT_API_BASE;
    }
    return ENV_API_URL;
  }
  return DEFAULT_API_BASE;
}

export function requireActiveApiBase(): string {
  const base = getActiveApiBase();
  if (!base) {
    throw new Error(
      "Missing production configuration: NEXT_PUBLIC_API_URL is not configured in Vercel environment variables."
    );
  }
  return base;
}

async function resolveWorkingLocalBase(): Promise<string | null> {
  if (IS_PRODUCTION || typeof window === "undefined" || !isLocalHostname()) return null;
  const candidates = Array.from(
    new Set([
      getActiveApiBase(),
      DEFAULT_API_BASE,
      "http://127.0.0.1:8000",
      "http://localhost:8000",
      "http://127.0.0.1:8001",
      "http://localhost:8001",
    ])
  );
  for (const base of candidates) {
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 1800);
      const r = await fetch(`${base}/api/health`, { signal: ctrl.signal });
      clearTimeout(timer);
      if (r.ok) {
        sessionStorage.setItem("cp_api_base", base);
        return base;
      }
    } catch {
      // try next local candidate
    }
  }
  return null;
}

export type HealthFailureKind = "none" | "cold_start" | "network" | "auth" | "server";

export async function checkBackendHealth(
  timeoutMs = 28000,
  signal?: AbortSignal
): Promise<{
  ok: boolean;
  base: string;
  statusCode?: number;
  failureKind?: HealthFailureKind;
  error?: string;
  detail?: any;
}> {
  const base = (await resolveWorkingLocalBase()) || getActiveApiBase();
  if (!base) {
    return {
      ok: false,
      base: "",
      failureKind: "server",
      error: "NEXT_PUBLIC_API_URL is not configured in production.",
      detail: { detail: "NEXT_PUBLIC_API_URL is not configured in production." },
    };
  }
  const ctrl = new AbortController();
  const onParentAbort = () => ctrl.abort();
  signal?.addEventListener("abort", onParentAbort, { once: true });
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const r = await fetch(`${base}/api/health`, {
      signal: ctrl.signal,
      cache: "no-store",
    });
    const detail = await r.json().catch(() => null);
    if (!r.ok && !detail) {
      const isColdGateway = r.status === 502 || r.status === 503 || r.status === 504;
      return {
        ok: false,
        base,
        statusCode: r.status,
        failureKind: isColdGateway ? "cold_start" : r.status === 401 || r.status === 403 ? "auth" : "server",
        error: isColdGateway ? "Backend service is waking up." : `Backend returned HTTP ${r.status}.`,
      };
    }
    const connected = Boolean(detail?.status === "ok" || (r.ok && detail?.database_connected !== false));
    return {
      ok: connected,
      base,
      statusCode: r.status,
      failureKind: connected ? "none" : "server",
      detail,
      error: connected ? undefined : detail?.detail || "Backend health check reported degraded database status.",
    };
  } catch (err: any) {
    const isTimeout = err?.name === "AbortError" && !signal?.aborted;
    const isOffline = typeof navigator !== "undefined" && navigator.onLine === false;
    return {
      ok: false,
      base,
      failureKind: isTimeout ? "cold_start" : isOffline ? "network" : isLocalHostname() ? "network" : "cold_start",
      error: isTimeout
        ? "Backend is taking longer than usual to wake up on the free plan."
        : isOffline
        ? "Your device appears to be offline."
        : "Cannot reach backend server right now.",
    };
  } finally {
    clearTimeout(t);
    signal?.removeEventListener("abort", onParentAbort);
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("cp_token");
}

export function getRefreshToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("cp_refresh_token");
}

export function getTokenExpiresAt(): number | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem("cp_token_expires_at");
  if (!raw) return null;
  const n = Number(raw);
  return Number.isFinite(n) && n > 0 ? n : null;
}

export interface SessionMeta {
  refresh_token?: string | null;
  expires_in?: number | null;
  expires_at?: number | null;
}

export function setAuthSession(
  token: string,
  user: { id: string; email: string; full_name?: string },
  meta?: SessionMeta
) {
  if (typeof window === "undefined") return;
  localStorage.setItem("cp_token", token);
  localStorage.setItem("cp_user", JSON.stringify(user));

  if (meta?.refresh_token) {
    localStorage.setItem("cp_refresh_token", meta.refresh_token);
  }
  const expAt =
    meta?.expires_at ||
    (meta?.expires_in ? Math.floor(Date.now() / 1000) + Number(meta.expires_in) : null);
  if (expAt) {
    localStorage.setItem("cp_token_expires_at", String(expAt));
  }

  window.dispatchEvent(new Event("cp:auth-changed"));
}

export function clearAuthSession() {
  if (typeof window === "undefined") return;
  localStorage.removeItem("cp_token");
  localStorage.removeItem("cp_refresh_token");
  localStorage.removeItem("cp_token_expires_at");
  localStorage.removeItem("cp_user");
  localStorage.removeItem("cp_active_conversation_id");
  const sb = getSupabaseBrowserClient();
  if (sb) {
    sb.auth.signOut({ scope: "local" }).catch(() => {});
  }
  window.dispatchEvent(new Event("cp:auth-changed"));
}

export function getStoredUser(): { id: string; email: string; full_name?: string } | null {
  if (typeof window === "undefined") return null;
  const raw = localStorage.getItem("cp_user");
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function notifyWorkflowRefresh() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("cp:refresh-workflow"));
  }
}

export interface ApiFetchOptions extends RequestInit {
  timeoutMs?: number;
  retries?: number;
}

function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const id = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(id);
      reject(new DOMException("Aborted", "AbortError"));
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

let inFlightRefresh: Promise<"refreshed" | "invalid" | "transient_error"> | null = null;
const REFRESH_LOCK_KEY = "cp_refresh_lock";

/**
 * Single-owner, cross-tab coordinated token refresh via /api/auth/refresh.
 * Prevents parallel requests or multiple tabs from racing single-use Supabase
 * refresh tokens, and preserves session on temporary Render/network outages.
 */
export async function refreshAuthSession(failedAccessToken?: string): Promise<"refreshed" | "invalid" | "transient_error"> {
  if (typeof window === "undefined") return "invalid";
  if (inFlightRefresh) return inFlightRefresh;

  inFlightRefresh = (async () => {
    const lockNonce = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    let lockAcquired = false;
    try {
      // Wait briefly if another browser tab holds an active refresh lock
      for (let w = 0; w < 6; w++) {
        const rawLock = localStorage.getItem(REFRESH_LOCK_KEY);
        if (!rawLock) break;
        try {
          const parsed = JSON.parse(rawLock);
          if (!parsed?.ts || Date.now() - Number(parsed.ts) > 12000) {
            localStorage.removeItem(REFRESH_LOCK_KEY);
            break;
          }
        } catch {
          localStorage.removeItem(REFRESH_LOCK_KEY);
          break;
        }
        await sleep(350);
      }

      const currentToken = getToken();
      if (failedAccessToken && currentToken && currentToken !== failedAccessToken) {
        return "refreshed";
      }

      const rt = getRefreshToken();
      if (!rt) {
        return "invalid";
      }

      const currentExp = getTokenExpiresAt();
      const nowSec = Math.floor(Date.now() / 1000);
      if (!failedAccessToken && currentExp && currentExp - nowSec > 95 && currentToken) {
        return "refreshed";
      }

      const base = getActiveApiBase();
      if (!base) return "transient_error";

      localStorage.setItem(REFRESH_LOCK_KEY, JSON.stringify({ ts: Date.now(), nonce: lockNonce }));
      lockAcquired = true;

      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 25000);
      try {
        const res = await fetch(`${base}/api/auth/refresh`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ refresh_token: rt }),
          signal: ctrl.signal,
        });
        clearTimeout(timer);

        if (res.status >= 500 || res.status === 429) {
          return "transient_error";
        }
        if (res.status === 401 || res.status === 403 || res.status === 400) {
          return "invalid";
        }
        const data = await res.json().catch(() => ({}));
        if (res.ok && data?.access_token) {
          const existingUser = getStoredUser();
          setAuthSession(data.access_token, data.user || existingUser || { id: "", email: "" }, {
            refresh_token: data.refresh_token || rt,
            expires_in: data.expires_in,
            expires_at: data.expires_at,
          });
          return "refreshed";
        }
        return "transient_error";
      } catch {
        clearTimeout(timer);
        return "transient_error";
      }
    } finally {
      if (lockAcquired) {
        try {
          const curLock = localStorage.getItem(REFRESH_LOCK_KEY);
          if (!curLock || curLock.includes(lockNonce)) {
            localStorage.removeItem(REFRESH_LOCK_KEY);
          }
        } catch {
          // ignore storage cleanup errors
        }
      }
      inFlightRefresh = null;
    }
  })();

  return inFlightRefresh;
}

/**
 * Proactively refreshes an expiring session (~90s buffer) without logging the
 * user out if the backend or network is temporarily unreachable.
 */
export async function ensureFreshAuthSession(): Promise<void> {
  if (typeof window === "undefined") return;
  const token = getToken();
  if (!token) return;
  const expAt = getTokenExpiresAt();
  const rt = getRefreshToken();
  if (!expAt || !rt) return;

  const nowSec = Math.floor(Date.now() / 1000);
  if (expAt - nowSec <= 90) {
    const outcome = await refreshAuthSession();
    if (outcome === "invalid") {
      clearAuthSession();
      const p = window.location.pathname;
      if (!p.startsWith("/login") && !p.startsWith("/auth/")) {
        window.location.href = "/login?reason=session_expired";
      }
    }
  }
}

function redirectToExpiredLogin() {
  if (typeof window === "undefined") return;
  const p = window.location.pathname;
  if (!p.startsWith("/login") && !p.startsWith("/auth/")) {
    window.location.href = "/login?reason=session_expired";
  }
}

export async function apiFetch<T = any>(
  path: string,
  options: ApiFetchOptions = {}
): Promise<T> {
  const { timeoutMs = 85000, retries, ...fetchInit } = options;
  const isAuthEndpoint = path.startsWith("/api/auth/");
  const isNonIdempotentEmailRoute =
    path.startsWith("/api/auth/register") ||
    path.startsWith("/api/auth/resend") ||
    path.startsWith("/api/auth/verify") ||
    path.startsWith("/api/auth/refresh");

  if (!isAuthEndpoint && path !== "/api/health") {
    await ensureFreshAuthSession();
  }

  let base = requireActiveApiBase();
  const method = (fetchInit.method || "GET").toUpperCase();
  const isSafeRetryable =
    !isNonIdempotentEmailRoute &&
    (method === "GET" || method === "HEAD" || path.startsWith("/api/auth/login") || path === "/api/auth/me" || path === "/api/health");
  const maxRetries = typeof retries === "number" ? retries : isSafeRetryable ? 2 : 0;

  let refreshedOnce = false;

  const executeAttempt = async (allowRefreshRetry: boolean): Promise<T> => {
    const token = getToken();
    const headers: Record<string, string> = {
      ...((fetchInit.headers as Record<string, string>) || {}),
    };
    if (!(fetchInit.body instanceof FormData) && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    let res: Response | null = null;
    let lastError: any = null;

    for (let attempt = 0; attempt <= maxRetries; attempt++) {
      const ctrl = new AbortController();
      let timedOut = false;
      const onParentAbort = () => ctrl.abort();
      fetchInit.signal?.addEventListener("abort", onParentAbort, { once: true });
      const timer = setTimeout(() => {
        timedOut = true;
        ctrl.abort();
      }, timeoutMs);

      try {
        res = await fetch(`${base}${path}`, {
          ...fetchInit,
          headers,
          signal: ctrl.signal,
        });
        clearTimeout(timer);
        fetchInit.signal?.removeEventListener("abort", onParentAbort);

        // Retry transient edge gateway / Render spin-up 502/503/504 responses on safe calls
        if (isSafeRetryable && (res.status === 502 || res.status === 503 || res.status === 504) && attempt < maxRetries) {
          await sleep(1500 * Math.pow(2, attempt), fetchInit.signal ?? undefined);
          continue;
        }
        break;
      } catch (err: any) {
        clearTimeout(timer);
        fetchInit.signal?.removeEventListener("abort", onParentAbort);
        if (fetchInit.signal?.aborted) {
          throw err;
        }
        lastError = err;
        if (isLocalHostname()) {
          const fallback = await resolveWorkingLocalBase();
          if (fallback && fallback !== base) {
            base = fallback;
            continue;
          }
        }
        if (!timedOut && !isNonIdempotentEmailRoute && attempt < maxRetries) {
          await sleep(1500 * Math.pow(2, attempt), fetchInit.signal ?? undefined);
          continue;
        }
        if (timedOut) {
          throw new ApiError(
            `Request timed out after ${Math.round(timeoutMs / 1000)}s while waiting for ${base}. The server may still be waking up or processing — please retry.`,
            504,
            "timeout"
          );
        }
        throw new ApiError(
          isLocalHostname()
            ? `Cannot connect to CareerPilot backend at ${base}. Please start the FastAPI server (port 8000 or 8001).`
            : `Cannot connect to CareerPilot backend at ${base}. The Render service may be waking up from sleep — wait a moment and click Retry or Reconnect.`,
          503,
          "network_error"
        );
      }
    }

    if (!res) {
      throw lastError || new ApiError(`Cannot reach backend at ${base}.`, 503, "network_error");
    }

    if (res.status === 401) {
      // Never auto-logout on login/register/refresh/verify endpoints, and attempt refresh first on normal API calls
      if (allowRefreshRetry && !isAuthEndpoint && !refreshedOnce) {
        refreshedOnce = true;
        const outcome = await refreshAuthSession(token || undefined);
        if (outcome === "refreshed") {
          return executeAttempt(false);
        }
        if (outcome === "transient_error") {
          throw new ApiError(
            "Temporary connection issue verifying your session. Your login is preserved — please retry.",
            503,
            "transient_auth_error"
          );
        }
      }

      if (!isAuthEndpoint) {
        clearAuthSession();
        redirectToExpiredLogin();
      }
      const errData = await res.json().catch(() => ({}));
      throw new ApiError(
        errData.detail || "Session expired or invalid. Please sign in again.",
        401,
        errData.code || "session_expired"
      );
    }

    const text = await res.text();
    let data: any = {};
    try {
      data = text ? JSON.parse(text) : {};
    } catch {
      data = { detail: text };
    }

    if (!res.ok) {
      throw new ApiError(
        data.detail || data.error || `Request failed (${res.status})`,
        res.status,
        data.code,
        typeof data.retry_after_seconds === "number" ? data.retry_after_seconds : undefined
      );
    }
    return data as T;
  };

  return executeAttempt(true);
}

export function uploadResumeWithProgress(
  file: File,
  replaceExisting: boolean,
  onProgress: (pct: number) => void,
  onCancelRef?: (cancelFn: () => void) => void,
  conversationId?: string
): Promise<any> {
  return new Promise((resolve, reject) => {
    const startUpload = async () => {
      await ensureFreshAuthSession().catch(() => {});
      let base = "";
      try {
        base = requireActiveApiBase();
      } catch (err: any) {
        reject(err);
        return;
      }
      const token = getToken();
      const xhr = new XMLHttpRequest();
      xhr.timeout = 85000;
      const convParam = conversationId ? `&conversation_id=${encodeURIComponent(conversationId)}` : "";
      xhr.open(
        "POST",
        `${base}/api/resumes/upload?replace=${replaceExisting ? "true" : "false"}${convParam}`
      );
      if (token) {
        xhr.setRequestHeader("Authorization", `Bearer ${token}`);
      }

      if (onCancelRef) {
        onCancelRef(() => {
          xhr.abort();
          reject(new Error("Upload cancelled by user."));
        });
      }

      xhr.upload.onprogress = (evt) => {
        if (evt.lengthComputable) {
          onProgress(Math.min(95, Math.round((evt.loaded / evt.total) * 90)));
        }
      };

      xhr.onload = async () => {
        onProgress(100);
        if (xhr.status === 401) {
          const outcome = await refreshAuthSession();
          if (outcome === "refreshed") {
            reject(new Error("Your session token just refreshed — please retry the upload."));
            return;
          }
          if (outcome === "transient_error") {
            reject(new Error("Temporary authentication connection error. Your session is preserved — please retry."));
            return;
          }
          clearAuthSession();
          redirectToExpiredLogin();
          reject(new Error("Session expired. Please sign in again."));
          return;
        }
        try {
          const parsed = xhr.responseText ? JSON.parse(xhr.responseText) : {};
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(parsed);
          } else {
            reject(new ApiError(parsed.detail || parsed.error || `Upload failed (${xhr.status})`, xhr.status, parsed.code));
          }
        } catch {
          reject(new Error(`Upload failed (${xhr.status})`));
        }
      };

      xhr.ontimeout = () => reject(new Error("Upload timed out waiting for the backend."));
      xhr.onerror = () => reject(new Error("Network error during upload. Check backend connection."));
      xhr.onabort = () => reject(new Error("Upload cancelled."));

      const fd = new FormData();
      fd.append("file", file);
      xhr.send(fd);
    };

    startUpload();
  });
}

export async function downloadProtectedFile(path: string, filename: string) {
  await ensureFreshAuthSession();
  const token = getToken();
  const base = requireActiveApiBase();
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), 45000);
  let res: Response;
  try {
    res = await fetch(`${base}${path}`, {
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      signal: ctrl.signal,
    });
  } finally {
    clearTimeout(t);
  }
  if (!res.ok) {
    throw new Error(`Download failed (${res.status})`);
  }
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
