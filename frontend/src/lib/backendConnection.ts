"use client";

import { apiFetch, checkBackendHealth, getToken, HealthFailureKind } from "./api";

export type ConnectionState = "idle" | "connecting" | "connected" | "reconnecting" | "failed";
export type AiConnectionStatus = "connecting" | "connected" | "disconnected";

export interface BackendConnectionSnapshot {
  state: ConnectionState;
  failureKind: HealthFailureKind;
  backendBase: string;
  databaseConnected: boolean;
  aiStatus: AiConnectionStatus;
  aiVerified: boolean;
  aiProviderLabel: string;
  lastCheckedAt: string;
  error: string;
}

const initialSnapshot: BackendConnectionSnapshot = {
  state: "idle",
  failureKind: "none",
  backendBase: "",
  databaseConnected: false,
  aiStatus: "connecting",
  aiVerified: false,
  aiProviderLabel: "Gemini",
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
 * Deduplicated backend health & Gemini provider verification.
 * Handles Render Free cold starts via progressive timeouts/retries without
 * false-reporting "Connected" or triggering polling storms.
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
      failureKind: "none",
      aiStatus: "connecting",
      error: "",
    });

    const backoffDelays = [0, 3000, 6000];
    let healthRes: Awaited<ReturnType<typeof checkBackendHealth>> | null = null;

    for (let i = 0; i < backoffDelays.length; i++) {
      if (backoffDelays[i] > 0) {
        emit({ state: "reconnecting", failureKind: "cold_start" });
        await new Promise((r) => setTimeout(r, backoffDelays[i]));
      }
      // Progressive wake-up window for Render Free cold starts
      healthRes = await checkBackendHealth(i === 0 ? 30000 : 25000);
      if (healthRes.ok) break;
      if (healthRes.failureKind === "server" && healthRes.statusCode === 500) break;
      if (healthRes.error?.includes("NEXT_PUBLIC_API_URL")) break;
    }

    if (!healthRes?.ok) {
      emit({
        state: "failed",
        failureKind: healthRes?.failureKind || "network",
        backendBase: healthRes?.base || "",
        databaseConnected: false,
        aiStatus: "disconnected",
        aiVerified: false,
        aiProviderLabel: "Gemini",
        lastCheckedAt: new Date().toISOString(),
        error: healthRes?.error || "Backend could not be reached. Click Reconnect to try again.",
      });
      return currentSnapshot;
    }

    // Backend health succeeded cleanly; check Gemini provider status separately without exposing keys or emails
    let aiStatus: AiConnectionStatus = "disconnected";
    let aiVerified = false;
    let aiProviderLabel = "Gemini";
    const token = getToken();
    if (token) {
      try {
        const settingsRes = await apiFetch("/api/settings", { timeoutMs: 12000, retries: 1 });
        const gemOk = Boolean(settingsRes?.gemini?.connected);
        const groqOk = Boolean(settingsRes?.groq?.connected);
        if (gemOk) {
          aiVerified = true;
          aiStatus = "connected";
          aiProviderLabel = "Gemini";
        } else if (groqOk) {
          aiVerified = true;
          aiStatus = "connected";
          aiProviderLabel = "Groq";
        } else {
          aiVerified = false;
          aiStatus = "disconnected";
          aiProviderLabel = "Gemini";
        }
      } catch (err: any) {
        aiVerified = false;
        aiStatus = "disconnected";
        aiProviderLabel = "Gemini";
        if (err?.status === 401) {
          emit({
            state: "failed",
            failureKind: "auth",
            backendBase: healthRes.base,
            databaseConnected: false,
            aiStatus: "disconnected",
            aiVerified: false,
            aiProviderLabel: "Gemini",
            lastCheckedAt: new Date().toISOString(),
            error: "Authentication required. Please sign in again.",
          });
          return currentSnapshot;
        }
      }
    } else {
      aiVerified = false;
      aiStatus = "disconnected";
    }

    emit({
      state: "connected",
      failureKind: "none",
      backendBase: healthRes.base,
      databaseConnected: Boolean(healthRes.detail?.database_connected),
      aiStatus,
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
