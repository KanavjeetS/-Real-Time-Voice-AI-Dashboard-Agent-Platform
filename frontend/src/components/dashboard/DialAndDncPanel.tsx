"use client";

import { useState } from "react";
import {
  AlertCircle,
  Ban,
  CheckCircle,
  Globe,
  Loader2,
  Phone,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { VoiceOrb } from "@/components/VoiceOrb";
import type { AgentProfile, AuthUser, DncEntry } from "@/lib/types";
import { hasRole, previewE164 } from "@/lib/types";
import { cn } from "@/lib/utils";

interface DialAndDncPanelProps {
  agents: AgentProfile[];
  selectedAgent: string;
  onSelectAgent: (agentId: string) => void;
  user: AuthUser | null;
  activeCallsCount: number;
  dncEntries: DncEntry[];
  dncLoading: boolean;
  onInitiateCall: (payload: {
    phone_number: string;
    agent_id?: string;
    lead_name?: string;
  }) => Promise<{ call_sid: string; status: string; to: string; mode?: string }>;
  onAddDnc: (payload: { phone_number: string; reason: string }) => Promise<void>;
  onRemoveDnc: (phoneNumber: string) => Promise<void>;
  onRefreshDnc: () => void;
}

export function DialAndDncPanel({
  agents,
  selectedAgent,
  onSelectAgent,
  user,
  activeCallsCount,
  dncEntries,
  dncLoading,
  onInitiateCall,
  onAddDnc,
  onRemoveDnc,
  onRefreshDnc,
}: DialAndDncPanelProps) {
  const [phoneNumber, setPhoneNumber] = useState("");
  const [leadName, setLeadName] = useState("");
  const [calling, setCalling] = useState(false);
  const [callResult, setCallResult] = useState<{ success: boolean; message: string } | null>(null);

  const [dncPhone, setDncPhone] = useState("");
  const [dncReason, setDncReason] = useState("manual_opt_out");
  const [dncSubmitting, setDncSubmitting] = useState(false);
  const [dncFeedback, setDncFeedback] = useState<{ success: boolean; message: string } | null>(null);

  const canOperate = hasRole(user, "operator");
  const e164 = previewE164(phoneNumber);
  const isLive = calling || activeCallsCount > 0;

  const handleDial = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canOperate) {
      setCallResult({
        success: false,
        message: "Sign in as an operator or admin to initiate outbound calls.",
      });
      return;
    }
    if (!phoneNumber.trim()) {
      setCallResult({ success: false, message: "Enter a phone number first." });
      return;
    }
    if (!e164) {
      setCallResult({
        success: false,
        message:
          "Invalid E.164 number. Use e.g. +15550100100 (test) or +91XXXXXXXXXX (India).",
      });
      return;
    }
    setCalling(true);
    setCallResult(null);
    try {
      const data = await onInitiateCall({
        phone_number: e164,
        agent_id: selectedAgent || undefined,
        lead_name: leadName.trim() || undefined,
      });
      setCallResult({
        success: true,
        message: `Call initiated (${data.mode || "live"}) to ${data.to}. SID: ${data.call_sid}`,
      });
    } catch (err) {
      setCallResult({
        success: false,
        message: err instanceof Error ? err.message : "Failed to initiate call.",
      });
    } finally {
      setCalling(false);
    }
  };

  const handleAddDnc = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canOperate) {
      setDncFeedback({
        success: false,
        message: "Operator or admin access is required to manage DNC opt-outs.",
      });
      return;
    }
    const normalized = previewE164(dncPhone);
    if (!normalized) {
      setDncFeedback({
        success: false,
        message: "Enter a valid phone number (e.g. +15550100100 or +91XXXXXXXXXX).",
      });
      return;
    }
    setDncSubmitting(true);
    setDncFeedback(null);
    try {
      await onAddDnc({
        phone_number: normalized,
        reason: dncReason.trim() || "manual_opt_out",
      });
      setDncPhone("");
      setDncFeedback({ success: true, message: `${normalized} added to DNC blocklist.` });
    } catch (err) {
      setDncFeedback({
        success: false,
        message: err instanceof Error ? err.message : "Failed to update DNC list.",
      });
    } finally {
      setDncSubmitting(false);
    }
  };

  const handleRemoveDnc = async (phone: string) => {
    if (!canOperate) return;
    setDncFeedback(null);
    try {
      await onRemoveDnc(phone);
      setDncFeedback({ success: true, message: `${phone} removed from DNC blocklist.` });
    } catch (err) {
      setDncFeedback({
        success: false,
        message: err instanceof Error ? err.message : "Failed to remove DNC entry.",
      });
    }
  };

  return (
    <div className="grid grid-cols-1 gap-8 py-4 lg:grid-cols-12">
      <div className="flex flex-col items-center space-y-6 lg:col-span-7">
        <VoiceOrb active={isLive} size="lg" />
        <p className="max-w-md text-center text-sm text-zinc-300">
          Initiate an outbound bilingual EN/HI AI voice call with real-time intent tracking,
          confirmation guardrails, and DNC compliance.
        </p>

        <form onSubmit={handleDial} className="glass-panel relative w-full space-y-6 p-6 sm:p-8">
          <div>
            <h2 className="text-2xl font-bold text-white">Initiate Outbound Call</h2>
            <p className="text-sm text-zinc-300">
              Select an agent profile and enter a synthetic or verified customer number.
            </p>
          </div>

          <div
            role="note"
            className="flex gap-3 rounded-xl border border-amber-400/30 bg-amber-500/10 p-4 text-xs text-amber-100"
          >
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-bold uppercase tracking-wide text-amber-200">
                TRAI Calling Hours &amp; Recording Consent Notice
              </p>
              <p className="leading-relaxed text-amber-100/90">
                All outbound calls announce bilingual recording consent (EN/HI), enforce the
                Do-Not-Call (DNC) registry, and respect Indian TRAI calling hours (09:00–21:00 IST
                when enabled). Use reserved test numbers such as +15550100100 or +15550100199 for
                offline testing.
              </p>
            </div>
          </div>

          {!canOperate && (
            <div
              role="alert"
              className="flex items-center gap-2 rounded-xl border border-indigo-400/30 bg-indigo-500/10 p-3 text-xs text-indigo-100"
            >
              <AlertCircle className="h-4 w-4 shrink-0 text-indigo-300" aria-hidden="true" />
              <span>
                {user
                  ? `Signed in as ${user.role} (read-only). Operator or admin role required to dial.`
                  : "Sign in as operator or admin to initiate outbound calls."}
              </span>
            </div>
          )}

          <div className="space-y-2">
            <label
              htmlFor="dial-phone-input"
              className="block text-xs font-bold uppercase tracking-widest text-zinc-300"
            >
              Phone Number
            </label>
            <div className="relative">
              <input
                id="dial-phone-input"
                type="tel"
                value={phoneNumber}
                onChange={(e) => setPhoneNumber(e.target.value)}
                placeholder="+910000000000"
                className="glass-input pr-12"
              />
              <Globe
                className="pointer-events-none absolute right-4 top-1/2 h-5 w-5 -translate-y-1/2 text-zinc-400"
                aria-hidden="true"
              />
            </div>
            <p className="font-mono text-xs text-zinc-300">
              E.164 preview:{" "}
              <span className="text-indigo-300">{e164 || "Enter +91XXXXXXXXXX or +15550100100"}</span>
            </p>
          </div>

          <div className="space-y-2">
            <label
              htmlFor="dial-lead-name"
              className="block text-xs font-bold uppercase tracking-widest text-zinc-300"
            >
              Lead Name (Optional)
            </label>
            <input
              id="dial-lead-name"
              type="text"
              value={leadName}
              onChange={(e) => setLeadName(e.target.value)}
              placeholder="Aarav Sharma"
              className="glass-input py-2.5 text-sm"
            />
          </div>

          <div className="space-y-3">
            <span className="block text-xs font-bold uppercase tracking-widest text-zinc-300">
              Select Agent Profile
            </span>
            {agents.length === 0 ? (
              <p className="text-sm text-zinc-300">No agents loaded. Sign in or sync backend.</p>
            ) : (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                {agents.map((agent) => (
                  <button
                    key={agent.id}
                    type="button"
                    aria-pressed={selectedAgent === agent.id}
                    onClick={() => onSelectAgent(agent.id)}
                    className={cn(
                      "glass-panel flex cursor-pointer items-center gap-3 p-4 text-left transition-colors",
                      selectedAgent === agent.id && "border-indigo-400 ring-2 ring-indigo-400/40"
                    )}
                  >
                    <div
                      className={cn(
                        "flex h-10 w-10 shrink-0 items-center justify-center rounded-full font-bold",
                        selectedAgent === agent.id
                          ? "bg-indigo-500 text-white"
                          : "bg-indigo-500/20 text-indigo-300"
                      )}
                    >
                      {agent.name.charAt(0)}
                    </div>
                    <div className="min-w-0 grow">
                      <span className="block text-sm font-bold text-white">{agent.name}</span>
                      <span className="block truncate text-xs uppercase tracking-wide text-zinc-300">
                        {agent.description || agent.language_mode}
                      </span>
                    </div>
                    <span className="badge-pill bg-indigo-500/25 text-indigo-200">
                      {agent.language_mode}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <button
            type="submit"
            disabled={!canOperate || calling || !phoneNumber.trim()}
            className="btn-primary w-full rounded-xl py-3.5 text-sm font-bold"
          >
            {calling ? (
              <>
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                <span>Initiating Call…</span>
              </>
            ) : (
              <>
                <Phone className="h-5 w-5" aria-hidden="true" />
                <span>Call Now</span>
              </>
            )}
          </button>

          {callResult && (
            <div
              role="status"
              className={cn(
                "flex items-start gap-3 rounded-xl border p-4 text-sm",
                callResult.success
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-200"
                  : "border-rose-500/30 bg-rose-500/10 text-rose-200"
              )}
            >
              {callResult.success ? (
                <CheckCircle className="mt-0.5 h-4 w-4 shrink-0 text-emerald-300" aria-hidden="true" />
              ) : (
                <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-300" aria-hidden="true" />
              )}
              <span>{callResult.message}</span>
            </div>
          )}
        </form>
      </div>

      <section aria-labelledby="dnc-section-title" className="glass-panel space-y-6 p-6 lg:col-span-5">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5">
            <Ban className="h-5 w-5 text-rose-300" aria-hidden="true" />
            <div>
              <h2 id="dnc-section-title" className="text-lg font-bold text-white">
                DNC Opt-Out Registry
              </h2>
              <p className="text-xs text-zinc-300">
                Numbers on this list are blocked before dialing.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onRefreshDnc}
            className="cursor-pointer rounded-lg border border-white/15 bg-white/5 px-3 py-1.5 text-xs font-semibold text-zinc-200 hover:bg-white/10"
          >
            Refresh
          </button>
        </div>

        <form onSubmit={handleAddDnc} className="space-y-3 border-b border-white/10 pb-5">
          <div className="space-y-1.5">
            <label
              htmlFor="dnc-phone-input"
              className="block text-xs font-semibold uppercase tracking-wider text-zinc-300"
            >
              DNC Phone Number
            </label>
            <input
              id="dnc-phone-input"
              type="tel"
              value={dncPhone}
              onChange={(e) => setDncPhone(e.target.value)}
              placeholder="+910000000000"
              className="glass-input py-2.5 text-sm"
            />
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="dnc-reason-input"
              className="block text-xs font-semibold uppercase tracking-wider text-zinc-300"
            >
              Opt-out Reason
            </label>
            <input
              id="dnc-reason-input"
              type="text"
              value={dncReason}
              onChange={(e) => setDncReason(e.target.value)}
              placeholder="manual_opt_out"
              className="glass-input py-2.5 text-sm"
            />
          </div>

          <button
            type="submit"
            disabled={!canOperate || dncSubmitting || !dncPhone.trim()}
            className="btn-primary w-full py-2.5 text-xs font-semibold"
          >
            {dncSubmitting ? "Registering…" : "Add to DNC List"}
          </button>

          {dncFeedback && (
            <p
              role="status"
              className={cn(
                "text-xs font-medium",
                dncFeedback.success ? "text-emerald-300" : "text-rose-300"
              )}
            >
              {dncFeedback.message}
            </p>
          )}
        </form>

        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Blocked Numbers ({dncEntries.length})
          </p>
          {dncLoading ? (
            <p className="text-sm text-zinc-300">Loading DNC registry…</p>
          ) : dncEntries.length === 0 ? (
            <p className="text-sm text-zinc-300">No numbers currently registered on DNC.</p>
          ) : (
            <ul className="max-h-80 space-y-2 overflow-y-auto pr-1">
              {dncEntries.map((entry) => (
                <li
                  key={entry.id || entry.phone}
                  className="flex items-center justify-between gap-3 rounded-xl border border-white/10 bg-white/5 px-3 py-2.5"
                >
                  <div className="min-w-0">
                    <p className="font-mono text-sm text-white">{entry.phone}</p>
                    <p className="truncate text-xs text-zinc-300">
                      {entry.reason || "opt_out"} · {entry.source || "manual"}
                    </p>
                  </div>
                  <button
                    type="button"
                    disabled={!canOperate}
                    onClick={() => handleRemoveDnc(entry.phone)}
                    aria-label={`Remove ${entry.phone} from DNC list`}
                    className="cursor-pointer rounded-lg border border-rose-400/30 bg-rose-500/10 p-2 text-rose-200 transition-colors hover:bg-rose-500/20 disabled:cursor-not-allowed disabled:opacity-40"
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
