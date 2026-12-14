"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { ArrowUp, Bot, ExternalLink, Loader2, RotateCcw, X } from "lucide-react";
import { apiFetch, notifyWorkflowRefresh } from "@/lib/api";
import { SimpleMarkdown } from "@/components/ui";

const CONTEXT_PROMPTS = [
  "Why did this job get a 75% match?",
  "Find more Python Developer jobs",
  "Explain this company",
  "Why is this contact relevant?",
  "Explain the missing skills in my resume",
  "Prepare me for this interview",
];

export function RightChatPanel({
  workflow,
  onCloseMobile,
}: {
  workflow: any;
  onCloseMobile?: () => void;
}) {
  const pathname = usePathname();
  const [messages, setMessages] = useState<any[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  const loadHistory = async () => {
    try {
      const res = await apiFetch("/api/chat/history");
      setMessages(res.messages || []);
    } catch {
      // ignore
    }
  };

  useEffect(() => {
    loadHistory();
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, sending]);

  const getSelectedJobContext = () => {
    if (typeof window === "undefined") return undefined;
    const params = new URLSearchParams(window.location.search);
    return params.get("job_id") || localStorage.getItem("cp_active_job_id") || undefined;
  };

  const sendMessage = async (override?: string) => {
    const text = (override ?? input).trim();
    if (!text || sending) return;
    setError("");
    if (!override) setInput("");
    setSending(true);
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: "user", content: text }]);

    try {
      const res = await apiFetch("/api/chat", {
        method: "POST",
        body: JSON.stringify({
          command: text,
          context: {
            current_stage: workflow?.current_step?.id || "overview",
            current_route: pathname,
            selected_job_id: getSelectedJobContext(),
          },
        }),
      });
      if (res.message) {
        setMessages((prev) => [...prev, res.message]);
      }
      notifyWorkflowRefresh();
    } catch (err: any) {
      setError(err.message || "Assistant request failed.");
    } finally {
      setSending(false);
    }
  };

  const clearHistory = async () => {
    await apiFetch("/api/chat/history", { method: "DELETE" });
    setMessages([]);
  };

  return (
    <div className="flex flex-col h-full bg-[#0D0D0D]">
      {/* Header */}
      <div className="px-4 py-3 border-b border-[#292929] flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <div className="w-7 h-7 rounded-lg bg-[#28230F] border border-[#E8D27D]/35 flex items-center justify-center shrink-0">
            <Bot className="w-4 h-4 text-[#E8D27D]" />
          </div>
          <div className="min-w-0">
            <div className="text-xs font-semibold text-[#F5F5F5] truncate">
              CareerPilot AI Assistant
            </div>
            <div className="text-[10px] text-[#71717A] truncate">
              Stage: {workflow?.current_step?.title || "Workspace"}
            </div>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          {messages.length > 0 && (
            <button
              type="button"
              onClick={clearHistory}
              title="Clear chat history"
              className="p-1.5 rounded-md text-[#71717A] hover:text-[#F5F5F5] hover:bg-[#191919] cursor-pointer"
            >
              <RotateCcw className="w-3.5 h-3.5" />
            </button>
          )}
          {onCloseMobile && (
            <button
              type="button"
              onClick={onCloseMobile}
              className="p-1.5 rounded-md text-[#A1A1AA] hover:text-[#F5F5F5] cursor-pointer"
              aria-label="Close assistant"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>
      </div>

      {/* Chat Messages */}
      <div className="flex-1 overflow-y-auto p-3.5 space-y-3.5">
        {messages.length === 0 ? (
          <div className="space-y-3 pt-2">
            <p className="text-xs text-[#A1A1AA] leading-relaxed">
              Ask me anything about your current step, match scores, missing skills, companies, referral emails, or interviews.
            </p>
            <div className="space-y-1.5">
              {CONTEXT_PROMPTS.map((q) => (
                <button
                  key={q}
                  type="button"
                  onClick={() => sendMessage(q)}
                  className="w-full text-left px-3 py-2 rounded-lg bg-[#141414] hover:bg-[#191919] border border-[#292929] hover:border-[#E8D27D]/35 text-[11px] text-[#A1A1AA] hover:text-[#E8D27D] transition-colors cursor-pointer"
                >
                  {q}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((m) => (
            <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
              {m.role === "user" ? (
                <div className="max-w-[88%] rounded-xl px-3 py-2 bg-[#191919] border border-[#292929] text-xs text-[#F5F5F5]">
                  {m.content}
                </div>
              ) : (
                <div className="w-full p-3 rounded-xl bg-[#141414] border border-[#292929] space-y-2 text-xs">
                  <SimpleMarkdown text={m.content} />
                  {m.metadata?.route && (
                    <Link
                      href={m.metadata.route}
                      className="inline-flex items-center gap-1 text-[11px] text-[#E8D27D] hover:underline"
                    >
                      <span>Open Stage</span>
                      <ExternalLink className="w-3 h-3" />
                    </Link>
                  )}
                </div>
              )}
            </div>
          ))
        )}
        {sending && (
          <div className="flex items-center gap-2 text-xs text-[#E8D27D]">
            <Loader2 className="w-3.5 h-3.5 animate-spin" />
            <span>Thinking...</span>
          </div>
        )}
        <div ref={endRef} />
      </div>

      {error && (
        <div className="mx-3 mb-2 p-2 rounded-lg bg-[#261616] border border-[#492727] text-[11px] text-[#E28A8A]">
          {error}
        </div>
      )}

      {/* Input */}
      <div className="p-3 border-t border-[#292929]">
        <div className="bg-[#1B1B1B] border border-[#292929] focus-within:border-[#E8D27D]/60 rounded-xl p-2">
          <textarea
            rows={2}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                sendMessage();
              }
            }}
            placeholder="Ask CareerPilot..."
            disabled={sending}
            className="w-full resize-none bg-transparent text-xs text-[#F5F5F5] placeholder:text-[#71717A] focus:outline-none"
          />
          <div className="flex items-center justify-between pt-1">
            <span className="text-[10px] text-[#71717A]">Context-aware</span>
            <button
              type="button"
              onClick={() => sendMessage()}
              disabled={sending || !input.trim()}
              aria-label="Send message"
              className="w-7 h-7 rounded-lg bg-[#E8D27D] hover:bg-[#F0DFA0] text-[#090909] flex items-center justify-center disabled:opacity-40 cursor-pointer"
            >
              {sending ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <ArrowUp className="w-3.5 h-3.5" />}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

