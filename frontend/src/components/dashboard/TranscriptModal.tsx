"use client";

import { useEffect } from "react";
import { CalendarClock, CheckCircle2, Coins, ShieldAlert, X } from "lucide-react";
import type { CallRecord, CallTurn } from "@/lib/types";
import { cn } from "@/lib/utils";

interface TranscriptModalProps {
  call: CallRecord | null;
  turns: CallTurn[];
  loading: boolean;
  error: string | null;
  onClose: () => void;
}

export function TranscriptModal({
  call,
  turns,
  loading,
  error,
  onClose,
}: TranscriptModalProps) {
  useEffect(() => {
    if (!call) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        onClose();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [call, onClose]);

  if (!call) return null;

  return (
    <div
      className="fixed inset-0 z-[105] flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="transcript-modal-title"
        className="glass-panel flex max-h-[85vh] w-full max-w-2xl flex-col space-y-4 bg-[#0e0f12]/95 p-6"
      >
        <div className="flex items-start justify-between gap-4 border-b border-white/10 pb-4">
          <div>
            <h3 id="transcript-modal-title" className="text-lg font-bold text-white">
              Call Transcript · {call.phone}
            </h3>
            <p className="mt-1 font-mono text-xs text-zinc-300">
              SID: {call.call_sid || call.id} · Status: {call.status}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close transcript dialog"
            className="cursor-pointer rounded-lg p-1.5 text-zinc-300 hover:bg-white/10 hover:text-white"
          >
            <X className="h-5 w-5" aria-hidden="true" />
          </button>
        </div>

        <div className="flex flex-wrap gap-2">
          {call.loan_amount && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/30 bg-amber-500/15 px-3 py-1 text-xs font-semibold text-amber-200">
              <Coins className="h-3.5 w-3.5" aria-hidden="true" />
              Loan Amount: {call.loan_amount}
            </span>
          )}
          {call.callback_time && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-indigo-400/30 bg-indigo-500/15 px-3 py-1 text-xs font-semibold text-indigo-200">
              <CalendarClock className="h-3.5 w-3.5" aria-hidden="true" />
              Callback: {call.callback_time}
            </span>
          )}
          {call.summary_verified !== undefined && call.summary_verified !== null && (
            <span
              className={cn(
                "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-semibold",
                call.summary_verified
                  ? "border-emerald-400/30 bg-emerald-500/15 text-emerald-200"
                  : "border-rose-400/30 bg-rose-500/15 text-rose-200"
              )}
            >
              {call.summary_verified ? (
                <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <ShieldAlert className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {call.summary_verified ? "Verified Summary" : "Unverified Summary"}
            </span>
          )}
        </div>

        {call.summary && (
          <div className="rounded-xl border border-white/10 bg-white/5 p-3 text-xs text-zinc-200">
            <span className="font-semibold uppercase tracking-wider text-zinc-300">Summary: </span>
            {call.summary}
          </div>
        )}

        <div className="min-h-[160px] flex-1 overflow-y-auto pr-1">
          {loading ? (
            <p className="text-sm text-zinc-300">Loading transcript turns…</p>
          ) : error ? (
            <p role="alert" className="text-sm text-rose-300">
              {error}
            </p>
          ) : turns.length === 0 ? (
            <p className="text-sm text-zinc-300">No transcript turns found for this call.</p>
          ) : (
            <div className="space-y-2.5">
              {turns.map((turn) => (
                <div
                  key={`${turn.turn_index}-${turn.speaker}`}
                  className={cn(
                    "rounded-xl border p-3",
                    turn.speaker === "agent"
                      ? "border-indigo-400/20 bg-indigo-500/10"
                      : "border-white/10 bg-white/5"
                  )}
                >
                  <div className="mb-1 flex flex-wrap items-center justify-between gap-2 text-xs font-semibold uppercase tracking-wider text-zinc-300">
                    <span>
                      {turn.speaker} · {turn.intent || "neutral"} · {turn.language || "en"}
                    </span>
                    {turn.latency_ms != null && (
                      <span className="font-mono text-indigo-200">{turn.latency_ms}ms</span>
                    )}
                  </div>
                  <p className="text-sm text-zinc-100">{turn.transcript}</p>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
