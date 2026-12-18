const ENV_API_URL = (process.env.NEXT_PUBLIC_API_URL || "").trim().replace(/\/$/, "");

function isLocalHostname(): boolean {
  if (typeof window === "undefined") return false;
  const h = window.location.hostname;
  return h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}

export const DEFAULT_API_BASE = ENV_API_URL || "http://localhost:8000";

export const API_BASE = DEFAULT_API_BASE;

export function getActiveApiBase(): string {
  if (typeof window !== "undefined") {
    if (isLocalHostname()) {
      const cached = sessionStorage.getItem("cp_api_base");
      if (cached) return cached;
      return DEFAULT_API_BASE;
    }
    return ENV_API_URL;
  }
  return DEFAULT_API_BASE;
}

function requireActiveApiBase(): string {
  const base = getActiveApiBase();
  if (!base) {
    throw new Error(
      "Missing production configuration: NEXT_PUBLIC_API_URL is not configured in Vercel environment variables."
    );
  }
  return base;
}

async function resolveWorkingLocalBase(): Promise<string | null> {
  if (typeof window === "undefined" || !isLocalHostname()) return null;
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

export async function checkBackendHealth(): Promise<{ ok: boolean; base: string; detail?: any }> {
  const base = (await resolveWorkingLocalBase()) || getActiveApiBase();
  if (!base) {
    return {
      ok: false,
      base: "",
      detail: { detail: "NEXT_PUBLIC_API_URL is not configured in production." },
    };
  }
  try {
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), 5000);
    const r = await fetch(`${base}/api/health`, { signal: ctrl.signal });
    clearTimeout(t);
    const detail = await r.json().catch(() => null);
    if (!r.ok && !detail) return { ok: false, base };
    return { ok: true, base, detail };
  } catch {
    return { ok: false, base };
  }
}

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("cp_token");
}

export function setAuthSession(token: string, user: { id: string; email: string; full_name?: string }) {
  localStorage.setItem("cp_token", token);
  localStorage.setItem("cp_user", JSON.stringify(user));
}

export function clearAuthSession() {
  localStorage.removeItem("cp_token");
  localStorage.removeItem("cp_user");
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

export async function apiFetch<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> || {}),
  };
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  let base = requireActiveApiBase();
  let res: Response;
  try {
    res = await fetch(`${base}${path}`, { ...options, headers });
  } catch (err: any) {
    if (err?.name === "AbortError" || options.signal?.aborted) {
      throw err;
    }
    const fallback = await resolveWorkingLocalBase();
    if (fallback && fallback !== base) {
      base = fallback;
      res = await fetch(`${base}${path}`, { ...options, headers });
    } else {
      throw new Error(
        isLocalHostname()
          ? `Cannot connect to CareerPilot backend at ${base}. Please start the FastAPI server (port 8000 or 8001).`
          : `Cannot connect to CareerPilot backend at ${base}. Verify your Render backend service and CORS (FRONTEND_URL).`
      );
    }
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
    const token = getToken();
    const xhr = new XMLHttpRequest();
    const base = requireActiveApiBase();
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
  const res = await fetch(`${base}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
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
