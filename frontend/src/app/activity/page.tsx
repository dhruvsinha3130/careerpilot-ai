"use client";

import React, { useEffect, useState } from "react";
import { Activity, Bell, CheckCircle2, RefreshCw } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { Card, SecondaryButton, StatusPill } from "@/components/ui";

export default function ActivityPage() {
  const [activities, setActivities] = useState<any[]>([]);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  const loadAll = async () => {
    setLoading(true);
    try {
      const [aRes, nRes] = await Promise.all([
        apiFetch("/api/activities"),
        apiFetch("/api/notifications"),
      ]);
      setActivities(aRes.activities || []);
      setNotifications(nRes.notifications || []);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll();
  }, []);

  const markRead = async (id: string) => {
    await apiFetch(`/api/notifications/${id}/read`, { method: "POST" });
    await loadAll();
  };

  return (
    <div className="space-y-6">
      <Card className="p-5 flex items-center justify-between gap-4">
        <div>
          <h1 className="text-lg font-semibold text-[#F5F5F5]">Activity History</h1>
          <p className="text-xs text-[#A1A1AA] mt-0.5">
            Real execution events, timestamps, and notifications across all agents.
          </p>
        </div>
        <SecondaryButton onClick={loadAll} disabled={loading}>
          <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin text-[#E8D27D]" : ""}`} />
          <span>Refresh</span>
        </SecondaryButton>
      </Card>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        <Card className="lg:col-span-2 p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#F5F5F5]">
            <Activity className="w-4 h-4 text-[#E8D27D]" />
            <span>Execution Log ({activities.length})</span>
          </div>
          {activities.length === 0 ? (
            <p className="text-xs text-[#71717A] py-4">No activity recorded yet.</p>
          ) : (
            <div className="space-y-2.5">
              {activities.map((a) => (
                <div
                  key={a.id}
                  className="p-3.5 rounded-xl bg-[#101010] border border-[#292929] space-y-2"
                >
                  <div className="flex items-center justify-between gap-2 text-xs">
                    <span className="font-semibold text-[#E8D27D]">{a.agent_name}</span>
                    <div className="flex items-center gap-2">
                      <span className="text-[11px] text-[#71717A]">
                        {(a.completed_at || a.started_at || "").slice(0, 16).replace("T", " ")}
                      </span>
                      <StatusPill status={a.status} />
                    </div>
                  </div>
                  <div className="text-xs text-[#F5F5F5]">{a.summary || a.command}</div>
                  <div className="w-full h-1 bg-[#191919] rounded-full overflow-hidden">
                    <div
                      className="h-full bg-[#E8D27D]"
                      style={{ width: `${a.progress || 0}%` }}
                    />
                  </div>
                </div>
              ))}
            </div>
          )}
        </Card>

        <Card className="p-5 space-y-3">
          <div className="flex items-center gap-2 text-sm font-semibold text-[#F5F5F5]">
            <Bell className="w-4 h-4 text-[#E8D27D]" />
            <span>Notifications</span>
          </div>
          {notifications.length === 0 ? (
            <p className="text-xs text-[#71717A] py-4">No notifications yet.</p>
          ) : (
            <div className="space-y-2.5">
              {notifications.map((n) => (
                <div
                  key={n.id}
                  className={`p-3 rounded-xl border text-xs space-y-1 ${
                    n.read
                      ? "bg-[#101010] border-[#292929] text-[#71717A]"
                      : "bg-[#141414] border-[#E8D27D]/30 text-[#F5F5F5]"
                  }`}
                >
                  <div className="font-semibold text-[#F5F5F5]">{n.title}</div>
                  <div className="text-[#A1A1AA]">{n.message}</div>
                  {!n.read && (
                    <button
                      type="button"
                      onClick={() => markRead(n.id)}
                      className="text-[11px] text-[#E8D27D] hover:underline flex items-center gap-1 pt-1 cursor-pointer"
                    >
                      <CheckCircle2 className="w-3 h-3" />
                      <span>Mark read</span>
                    </button>
                  )}
                </div>
              ))}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
