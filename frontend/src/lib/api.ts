const IS_PRODUCTION = process.env.NODE_ENV === "production";
const ENV_API_URL = (process.env.NEXT_PUBLIC_API_URL || "").trim().replace(/\/$/, "");

export function isLocalHostname(): boolean {
  if (IS_PRODUCTION || typeof window === "undefined") return false;
  const h = window.location.hostname;
  return h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}

export const DEFAULT_API_BASE = ENV_API_URL || (IS_PRODUCTION ? "" : "http://localhost:8000");

export const API_BASE = DEFAULT_API_BASE;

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

export async function checkBackendHealth(
  timeoutMs = 28000,
  signal?: AbortSignal
): Promise<{ ok: boolean; base: string; statusCode?: number; error?: string; detail?: any }> {
  const base = (await resolveWorkingLocalBase()) || getActiveApiBase();
  if (!base) {
    return {
      ok: false,
      base: "",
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
      return { ok: false, base, statusCode: r.status, error: `HTTP ${r.status}` };
    }
    const connected = Boolean(detail?.status === "ok" || (r.ok && detail?.database_connected !== false));
    return { ok: connected, base, statusCode: r.status, detail };
  } catch (err: any) {
    const isTimeout = err?.name === "AbortError" && !signal?.aborted;
    return {
      ok: false,
      base,
      error: isTimeout
        ? "Backend wake-up timed out (Render cold start may still be starting)."
        : "Cannot reach backend server.",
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

export function setAuthSession(token: string, user: { id: string; email: string; full_name?: string }) {
  localStorage.setItem("cp_token", token);
  localStorage.setItem("cp_user", JSON.stringify(user));
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("cp:auth-changed"));
  }
}

export function clearAuthSession() {
  localStorage.removeItem("cp_token");
  localStorage.removeItem("cp_user");
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event("cp:auth-changed"));
  }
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

export async function apiFetch<T = any>(
  path: string,
  options: ApiFetchOptions = {}
): Promise<T> {
  const { timeoutMs = 85000, retries, ...fetchInit } = options;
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

  let base = requireActiveApiBase();
  const method = (fetchInit.method || "GET").toUpperCase();
  const isSafeRetryable = method === "GET" || method === "HEAD" || path.startsWith("/api/auth/") || path === "/api/health";
  const maxRetries = typeof retries === "number" ? retries : isSafeRetryable ? 2 : 0;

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
      if (!timedOut && attempt < maxRetries) {
        await sleep(1500 * Math.pow(2, attempt), fetchInit.signal ?? undefined);
        continue;
      }
      if (timedOut) {
        throw new Error(
          `Request timed out after ${Math.round(timeoutMs / 1000)}s while waiting for ${base}. The server may still be waking up or overloaded — please retry.`
        );
      }
      throw new Error(
        isLocalHostname()
          ? `Cannot connect to CareerPilot backend at ${base}. Please start the FastAPI server (port 8000 or 8001).`
          : `Cannot connect to CareerPilot backend at ${base}. The Render service may be waking up from sleep — wait a moment and click Retry or Reconnect.`
      );
    }
  }

  if (!res) {
    throw lastError || new Error(`Cannot reach backend at ${base}.`);
  }

  if (res.status === 401) {
    clearAuthSession();
    if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
      window.location.href = "/login";
    }
    throw new Error("Session expired. Please sign in again.");
  }

  const text = await res.text();
  let data: any = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
  }

  if (!res.ok) {
    throw new Error(data.detail || data.error || `Request failed (${res.status})`);
  }
  return data as T;
}

export function uploadResumeWithProgress(
  file: File,
  replaceExisting: boolean,
  onProgress: (pct: number) => void,
  onCancelRef?: (cancelFn: () => void) => void,
  conversationId?: string
): Promise<any> {
  return new Promise((resolve, reject) => {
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

    xhr.onload = () => {
      onProgress(100);
      if (xhr.status === 401) {
        clearAuthSession();
        if (typeof window !== "undefined") window.location.href = "/login";
        reject(new Error("Session expired. Please sign in again."));
        return;
      }
      try {
        const parsed = xhr.responseText ? JSON.parse(xhr.responseText) : {};
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(parsed);
        } else {
          reject(new Error(parsed.detail || parsed.error || `Upload failed (${xhr.status})`));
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
  });
}

export async function downloadProtectedFile(path: string, filename: string) {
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
