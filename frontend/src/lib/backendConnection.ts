"use client";

import { apiFetch, checkBackendHealth, getToken } from "./api";

export type ConnectionState = "idle" | "connecting" | "connected" | "reconnecting" | "failed";

export interface BackendConnectionSnapshot {
  state: ConnectionState;
  backendBase: string;
  databaseConnected: boolean;
  aiVerified: boolean;
  aiProviderLabel: string;
  lastCheckedAt: string;
  error: string;
}

const initialSnapshot: BackendConnectionSnapshot = {
  state: "idle",
  backendBase: "",
  databaseConnected: false,
  aiVerified: false,
  aiProviderLabel: "Unverified",
  lastCheckedAt: "",
  error: "",
};

let currentSnapshot: BackendConnectionSnapshot = { ...initialSnapshot };
let inFlightConnect: Promise<BackendConnectionSnapshot> | null = null;
const listeners = new Set<(snap: BackendConnectionSnapshot) => void>();

function emit(next: Partial<BackendConnectionSnapshot>) {
  currentSnapshot = { ...currentSnapshot, ...next };
  listeners.forEach((cb) => cb(currentSnapshot));
}

export function getConnectionSnapshot(): BackendConnectionSnapshot {
  return currentSnapshot;
}

export function subscribeConnectionState(
  cb: (snap: BackendConnectionSnapshot) => void
): () => void {
  listeners.add(cb);
  cb(currentSnapshot);
  return () => {
    listeners.delete(cb);
  };
}

/**
 * Deduplicated backend health & authenticated service initialization.
 * Handles Render Free cold starts via progressive timeouts/retries without polling storms.
 */
export async function initializeBackendConnection(options?: {
  reconnecting?: boolean;
  force?: boolean;
}): Promise<BackendConnectionSnapshot> {
  if (!options?.force && currentSnapshot.state === "connected" && currentSnapshot.lastCheckedAt) {
    const ageMs = Date.now() - Date.parse(currentSnapshot.lastCheckedAt);
    if (!Number.isNaN(ageMs) && ageMs < 30000) {
      return currentSnapshot;
    }
  }
  if (inFlightConnect) {
    return inFlightConnect;
  }

  inFlightConnect = (async () => {
    emit({
      state: options?.reconnecting || currentSnapshot.state === "failed" ? "reconnecting" : "connecting",
      error: "",
    });

    const backoffDelays = [0, 2000, 4000];
    let healthRes: Awaited<ReturnType<typeof checkBackendHealth>> | null = null;

    for (let i = 0; i < backoffDelays.length; i++) {
      if (backoffDelays[i] > 0) {
        emit({ state: "reconnecting" });
        await new Promise((r) => setTimeout(r, backoffDelays[i]));
      }
      // First probe allows up to 35s for Render cold start; retries allow 25s
      healthRes = await checkBackendHealth(i === 0 ? 35000 : 25000);
      if (healthRes.ok) break;
      if (healthRes.error?.includes("NEXT_PUBLIC_API_URL")) break;
    }

    if (!healthRes?.ok) {
      emit({
        state: "failed",
        backendBase: healthRes?.base || "",
        databaseConnected: false,
        aiVerified: false,
        aiProviderLabel: "Unavailable",
        lastCheckedAt: new Date().toISOString(),
        error: healthRes?.error || "Backend could not be reached. Click Reconnect to try again.",
      });
      return currentSnapshot;
    }

    // Health succeeded; if user is authenticated, verify session & actual AI readiness without faking status
    let aiVerified = false;
    let aiProviderLabel = "Not configured";
    const token = getToken();
    if (token) {
      try {
        const [settingsRes] = await Promise.all([
          apiFetch("/api/settings", { timeoutMs: 15000, retries: 1 }),
          apiFetch("/api/workflow", { timeoutMs: 15000, retries: 1 }).catch(() => null),
        ]);
        const gemOk = Boolean(settingsRes?.gemini?.connected);
        const groqOk = Boolean(settingsRes?.groq?.connected);
        if (gemOk || groqOk) {
          aiVerified = true;
          aiProviderLabel = gemOk
            ? `Gemini (${settingsRes.gemini.model || "Flash"})`
            : `Groq (${settingsRes.groq.model || "Backup"})`;
        }
      } catch {
        // Keep aiVerified = false if verification call failed; never invent AI readiness
        aiProviderLabel = "Verification pending";
      }
    } else {
      aiProviderLabel = "Sign in to verify";
    }

    emit({
      state: "connected",
      backendBase: healthRes.base,
      databaseConnected: Boolean(healthRes.detail?.database_connected),
      aiVerified,
      aiProviderLabel,
      lastCheckedAt: new Date().toISOString(),
      error: "",
    });
    return currentSnapshot;
  })();

  try {
    return await inFlightConnect;
  } finally {
    inFlightConnect = null;
  }
}

export function resetConnectionSnapshot() {
  emit({ ...initialSnapshot });
}
