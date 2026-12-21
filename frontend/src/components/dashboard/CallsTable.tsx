"use client";

import { useState } from "react";
import { CalendarPlus, PhoneForwarded, RefreshCcw } from "lucide-react";
import { apiClient } from "@/lib/api";
import type {
  AuthUser,
  CallbackBooking,
  CallRecord,
  CallTurn,
} from "@/lib/types";
import { formatDuration, hasRole, INTENT_COLORS } from "@/lib/types";
import { cn } from "@/lib/utils";
import { TranscriptModal } from "./TranscriptModal";

interface CallsTableProps {
  calls: CallRecord[];
  callbacks: CallbackBooking[];
  user: AuthUser | null;
  onRefresh: () => void;
  onWarmTransfer: (call: CallRecord) => Promise<string>;
  onBookCallback: (call: CallRecord, slotIso: string, notes: string) => Promise<void>;
  loadTurns: (callId: string) => Promise<CallTurn[]>;
}

export function CallsTable({
  calls,
  callbacks,
  user,
  onRefresh,
  onWarmTransfer,
  onBookCallback,
  loadTurns,
}: CallsTableProps) {
  const [selectedCall, setSelectedCall] = useState<CallRecord | null>(null);
  const [turns, setTurns] = useState<CallTurn[]>([]);
  const [turnsLoading, setTurnsLoading] = useState(false);
  const [turnsError, setTurnsError] = useState<string | null>(null);

  const [callbackTarget, setCallbackTarget] = useState<CallRecord | null>(null);
  const [slotIso, setSlotIso] = useState("2026-11-30T11:00:00+05:30");
  const [callbackNotes, setCallbackNotes] = useState("");
  const [actionMessage, setActionMessage] = useState<string | null>(null);

  const canOperate = hasRole(user, "operator");

  const handleViewTranscript = async (call: CallRecord) => {
    setSelectedCall(call);
    setTurns([]);
    setTurnsError(null);
    setTurnsLoading(true);
    try {
      const loaded = await loadTurns(call.id);
      setTurns(loaded);
    } catch (err) {
      setTurnsError(err instanceof Error ? err.message : "Failed to load transcript.");
    } finally {
      setTurnsLoading(false);
    }
  };

  const handleTransfer = async (call: CallRecord) => {
    setActionMessage(null);
    try {
      const msg = await onWarmTransfer(call);
      setActionMessage(msg);
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : "Warm transfer failed.");
    }
  };

  const handleCallbackSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!callbackTarget || !slotIso.trim()) return;
    setActionMessage(null);
    try {
      await onBookCallback(callbackTarget, slotIso.trim(), callbackNotes.trim());
      setActionMessage(`Booked callback for ${callbackTarget.phone} at ${slotIso.trim()}`);
      setCallbackTarget(null);
      setCallbackNotes("");
    } catch (err) {
      setActionMessage(err instanceof Error ? err.message : "Failed to book callback.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-2xl font-bold text-white">Call Log &amp; Recordings</h2>
          <p className="text-sm text-zinc-300">
            Recent calls, signed proxy audio playback, warm transfers, and callback scheduling.
          </p>
        </div>
        <button
          type="button"
          onClick={onRefresh}
          className="glass-pill flex cursor-pointer items-center gap-2 text-sm font-medium text-white transition-colors hover:bg-white/10"
        >
          <RefreshCcw className="h-4 w-4" aria-hidden="true" />
          <span>Sync Logs</span>
        </button>
      </div>

      {actionMessage && (
        <div
          role="status"
          className="rounded-xl border border-indigo-400/30 bg-indigo-500/10 px-4 py-3 text-xs font-medium text-indigo-100"
        >
          {actionMessage}
        </div>
      )}

      <div className="glass-panel overflow-hidden">
        <div className="overflow-x-auto">
          <table className="w-full text-left">
            <thead className="bg-white/5 text-xs font-bold uppercase tracking-wider text-zinc-300">
              <tr>
                <th className="px-5 py-4">Customer</th>
                <th className="px-5 py-4">Status</th>
                <th className="px-5 py-4">Intent</th>
                <th className="px-5 py-4">Slots</th>
                <th className="px-5 py-4">Duration</th>
                <th className="px-5 py-4">Lang</th>
                <th className="px-5 py-4">Recording</th>
                <th className="px-5 py-4">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-white/10">
              {calls.length === 0 ? (
                <tr>
                  <td colSpan={8} className="px-6 py-12 text-center text-sm text-zinc-300">
                    No calls yet. Use Dial or Offline Simulator to generate calls.
                  </td>
                </tr>
              ) : (
                calls.map((call) => {
                  const proxyUrl = apiClient.resolveRecordingUrl(call.recording_url);
                  return (
                    <tr key={call.id} className="transition-colors hover:bg-white/5">
                      <td className="px-5 py-4">
                        <span className="font-mono text-sm text-white">{call.phone}</span>
                        {call.call_sid && (
                          <span className="mt-0.5 block font-mono text-xs text-zinc-300">
                            SID: {call.call_sid.slice(0, 14)}…
                          </span>
                        )}
                      </td>
                      <td className="px-5 py-4">
                        <span
                          className={cn(
                            "badge-pill",
                            call.status === "completed" && "bg-emerald-500/15 text-emerald-300",
                            call.status === "in-progress" && "bg-indigo-500/20 text-indigo-200",
                            call.status !== "completed" &&
                              call.status !== "in-progress" &&
                              "bg-rose-500/15 text-rose-200"
                          )}
                        >
                          {call.status}
                        </span>
                      </td>
                      <td className="px-5 py-4">
                        {call.intent ? (
                          <span
                            className="inline-block rounded border px-2 py-0.5 text-xs font-semibold uppercase"
                            style={{
                              borderColor: `${INTENT_COLORS[call.intent] || "#a1a1aa"}50`,
                              color: INTENT_COLORS[call.intent] || "#e4e4e7",
                              backgroundColor: `${INTENT_COLORS[call.intent] || "#71717a"}20`,
                            }}
                          >
                            {call.intent.replace(/_/g, " ")}
                          </span>
                        ) : (
                          <span className="text-xs text-zinc-300">—</span>
                        )}
                      </td>
                      <td className="px-5 py-4 text-xs text-zinc-200">
                        {call.loan_amount && <div>Loan: {call.loan_amount}</div>}
                        {call.callback_time && <div>CB: {call.callback_time}</div>}
                        {!call.loan_amount && !call.callback_time && (
                          <span>{call.follow_up_action?.replace(/_/g, " ") || "—"}</span>
                        )}
                      </td>
                      <td className="px-5 py-4 font-mono text-sm text-zinc-200">
                        {formatDuration(call.duration_s)}
                      </td>
                      <td className="px-5 py-4 text-xs font-bold text-zinc-200">
                        {call.language === "hi" ? "HI" : "EN"}
                      </td>
                      <td className="px-5 py-4">
                        {proxyUrl ? (
                          <audio
                            controls
                            preload="none"
                            src={proxyUrl}
                            aria-label={`Call recording for ${call.phone}`}
                            className="h-8 w-44"
                          />
                        ) : (
                          <span className="text-xs text-zinc-300">—</span>
                        )}
                      </td>
                      <td className="px-5 py-4">
                        <div className="flex flex-wrap items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => handleViewTranscript(call)}
                            aria-label={`View transcript for ${call.phone}`}
                            className="cursor-pointer rounded-md border border-white/15 bg-white/5 px-2.5 py-1 text-xs font-semibold text-zinc-100 hover:bg-white/15"
                          >
                            View
                          </button>
                          <button
                            type="button"
                            disabled={!canOperate}
                            onClick={() => handleTransfer(call)}
                            aria-label={`Warm transfer ${call.phone}`}
                            title="Warm transfer to human specialist"
                            className="cursor-pointer rounded-md border border-amber-400/30 bg-amber-500/10 p-1.5 text-amber-200 hover:bg-amber-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            <PhoneForwarded className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                          <button
                            type="button"
                            disabled={!canOperate}
                            onClick={() => setCallbackTarget(call)}
                            aria-label={`Schedule callback for ${call.phone}`}
                            title="Book callback slot"
                            className="cursor-pointer rounded-md border border-indigo-400/30 bg-indigo-500/10 p-1.5 text-indigo-200 hover:bg-indigo-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                          >
                            <CalendarPlus className="h-3.5 w-3.5" aria-hidden="true" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {callbackTarget && (
        <form
          onSubmit={handleCallbackSubmit}
          className="glass-panel grid grid-cols-1 gap-4 p-5 md:grid-cols-4"
        >
          <div>
            <p className="text-xs font-bold uppercase tracking-wider text-indigo-200">
              Schedule Callback
            </p>
            <p className="font-mono text-sm text-white">{callbackTarget.phone}</p>
          </div>
          <div>
            <label
              htmlFor="cb-slot-iso"
              className="mb-1 block text-xs font-semibold text-zinc-300"
            >
              Callback Slot (ISO / IST)
            </label>
            <input
              id="cb-slot-iso"
              type="text"
              value={slotIso}
              onChange={(e) => setSlotIso(e.target.value)}
              className="glass-input py-2 text-xs"
              required
            />
          </div>
          <div>
            <label
              htmlFor="cb-notes"
              className="mb-1 block text-xs font-semibold text-zinc-300"
            >
              Notes
            </label>
            <input
              id="cb-notes"
              type="text"
              value={callbackNotes}
              onChange={(e) => setCallbackNotes(e.target.value)}
              placeholder="Customer requested callback"
              className="glass-input py-2 text-xs"
            />
          </div>
          <div className="flex items-end gap-2">
            <button type="submit" className="btn-primary py-2 text-xs">
              Book Slot
            </button>
            <button
              type="button"
              onClick={() => setCallbackTarget(null)}
              className="cursor-pointer rounded-lg border border-white/15 bg-white/5 px-3 py-2 text-xs text-zinc-200 hover:bg-white/10"
            >
              Cancel
            </button>
          </div>
        </form>
      )}

      {callbacks.length > 0 && (
        <section aria-labelledby="callbacks-heading" className="glass-panel p-5">
          <h3 id="callbacks-heading" className="mb-3 text-sm font-bold uppercase tracking-wider text-zinc-200">
            Scheduled Callbacks ({callbacks.length})
          </h3>
          <div className="grid grid-cols-1 gap-3 md:grid-cols-2 lg:grid-cols-3">
            {callbacks.map((cb) => (
              <div
                key={cb.id}
                className="rounded-xl border border-white/10 bg-white/5 p-3 text-xs text-zinc-200"
              >
                <p className="font-mono font-semibold text-white">{cb.phone}</p>
                <p className="mt-1 text-indigo-200">Slot: {cb.slot_iso}</p>
                {cb.notes && <p className="mt-1 text-zinc-300">{cb.notes}</p>}
              </div>
            ))}
          </div>
        </section>
      )}

      <TranscriptModal
        call={selectedCall}
        turns={turns}
        loading={turnsLoading}
        error={turnsError}
        onClose={() => {
          setSelectedCall(null);
          setTurns([]);
          setTurnsError(null);
        }}
      />
    </div>
  );
}
