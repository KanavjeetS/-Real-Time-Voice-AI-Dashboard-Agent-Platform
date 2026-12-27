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
} from "lucide-react";
import { VoiceOrb } from "@/components/VoiceOrb";
import { ContactPermissionPanel } from "@/components/dashboard/ContactPermissionPanel";
import { ApiError } from "@/lib/api";
import type {
  AgentProfile, AuthUser, ContactPermissionApproval, ContactPermissionAudit, ContactPermissionStatus, DncEntry,
  InitiatedCall, InitiateCallRequest,
} from "@/lib/types";
import { hasRole, isPermissionId, previewE164 } from "@/lib/types";
import { cn } from "@/lib/utils";

interface DialAndDncPanelProps {
  agents: AgentProfile[];
  selectedAgent: string;
  onSelectAgent: (agentId: string) => void;
  user: AuthUser | null;
  activeCallsCount: number;
  dncEntries: DncEntry[];
  dncLoading: boolean;
  onInitiateCall: (payload: InitiateCallRequest) => Promise<InitiatedCall>;
  onAddDnc: (payload: { phone_number: string; reason: string }) => Promise<void>;
  onApproveContactPermission: (receipt: string) => Promise<ContactPermissionApproval>;
  onGetContactPermissionStatus: (phoneNumber: string) => Promise<ContactPermissionStatus>;
  onGetContactPermissionAudit: (permissionId: string) => Promise<ContactPermissionAudit>;
  onRevokeContactPermission: (permissionId: string, evidenceRef: string) => Promise<{ revoked: boolean }>;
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
  onApproveContactPermission,
  onGetContactPermissionStatus,
  onGetContactPermissionAudit,
  onRevokeContactPermission,
  onRefreshDnc,
}: DialAndDncPanelProps) {
  const [phoneNumber, setPhoneNumber] = useState("");
  const [permissionId, setPermissionId] = useState("");
  const [calling, setCalling] = useState(false);
  const [callResult, setCallResult] = useState<{ success: boolean; message: string } | null>(null);

  const [dncPhone, setDncPhone] = useState("");
  const [dncReason, setDncReason] = useState("manual_opt_out");
  const [dncSubmitting, setDncSubmitting] = useState(false);
  const [dncFeedback, setDncFeedback] = useState<{ success: boolean; message: string } | null>(null);

  const canOperate = hasRole(user, "operator");
  const e164 = previewE164(phoneNumber);
  const isActive = calling || activeCallsCount > 0;
  const permissionValid = isPermissionId(permissionId.trim());
  const agentValid = agents.some((agent) => agent.id === selectedAgent && agent.is_active !== false);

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
    if (!agentValid || !permissionValid) {
      setCallResult({ success: false, message: "Select an active agent and enter an approved permission ID." });
      return;
    }
    setCalling(true);
    setCallResult(null);
    const submittedPermissionId = permissionId.trim();
    // Never offer one-click retry after an ambiguous outcome; a permission is one-shot.
    setPermissionId("");
    try {
      const data = await onInitiateCall({
        phone_number: e164,
        agent_id: selectedAgent,
        permission_id: submittedPermissionId,
      });
      setPhoneNumber("");
      if (data.mode !== "offline") {
        setCallResult({ success: false, message: "Unexpected API mode. Stop and ask an administrator to review the attempt; do not retry." });
        return;
      }
      setCallResult({
        success: true,
        message: `Offline call simulated for number ending ${e164.slice(-4)}. Permission used; no carrier call was placed.`,
      });
    } catch (err) {
      setCallResult({
        success: false,
        message: err instanceof ApiError && err.status === 409
          ? "Dial blocked by the server. Check permission, expiry, scope, DNC and contact-review status with an administrator."
          : "Dial could not be confirmed. Ask an administrator to inspect the recorded attempt before trying again.",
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
      setDncFeedback({ success: true, message: `Number ending ${normalized.slice(-4)} added to the permanent DNC registry.` });
    } catch {
      setDncFeedback({
        success: false,
        message: "DNC update could not be confirmed. Review the registry before retrying.",
      });
    } finally {
      setDncSubmitting(false);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-8 py-4 lg:grid-cols-12">
      <div className="flex flex-col items-center space-y-6 lg:col-span-7">
        <VoiceOrb active={isActive} size="lg" />
        <p className="max-w-md text-center text-sm text-zinc-300">
          Exercise bilingual EN/HI voice call handling with synthetic numbers, an external
          permission receipt, and server-enforced contact restrictions. No real carrier dialing.
        </p>

        <form onSubmit={handleDial} className="glass-panel relative w-full space-y-6 p-6 sm:p-8">
          <div>
            <h2 className="text-2xl font-bold text-white">Simulate Outbound Call</h2>
            <p className="text-sm text-zinc-300">
              Select an active agent, a synthetic number, and a one-shot permission approved by an administrator.
            </p>
          </div>

          <div
            role="note"
            className="flex gap-3 rounded-xl border border-amber-400/30 bg-amber-500/10 p-4 text-xs text-amber-100"
          >
            <ShieldAlert className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" aria-hidden="true" />
            <div className="space-y-1">
              <p className="font-bold uppercase tracking-wide text-amber-200">
                Offline-only contact permission notice
              </p>
              <p className="leading-relaxed text-amber-100/90">
                Real carrier calls and new call recording are disabled. This is not proof of consent,
                regulatory compliance, or carrier readiness. Use synthetic test numbers only. The
                server rejects missing, expired, already used, out-of-scope or blocked permissions.
                Scope: voice / loan follow-up.
                Contact history may require fresh external evidence and human review.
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
                placeholder="+15550100100"
                autoComplete="off"
                className="glass-input pr-12"
              />
              <Globe
                className="pointer-events-none absolute right-4 top-1/2 h-5 w-5 -translate-y-1/2 text-zinc-400"
                aria-hidden="true"
              />
            </div>
            <p className="font-mono text-xs text-zinc-300">
              E.164 check:{" "}
              <span className="text-indigo-300">{e164 ? `Valid format · ending ${e164.slice(-4)}` : "Enter a synthetic E.164 test number"}</span>
            </p>
          </div>

          <div className="space-y-2">
            <label htmlFor="dial-permission-id" className="block text-xs font-bold uppercase tracking-widest text-zinc-300">
              Approved Permission ID
            </label>
            <input id="dial-permission-id" type="text" value={permissionId}
              onChange={(e) => setPermissionId(e.target.value)} placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
              autoComplete="off" autoCapitalize="none" spellCheck={false} maxLength={36}
              aria-describedby="dial-permission-help" className="glass-input py-2.5 text-sm" />
            <p id="dial-permission-help" className="text-xs text-zinc-300">
              Required. Paste the ID issued by the server after an administrator approves a signed external receipt. This input does not create permission.
            </p>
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
                    disabled={agent.is_active === false}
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
            disabled={!canOperate || calling || !e164 || !permissionValid || !agentValid}
            className="btn-primary w-full rounded-xl py-3.5 text-sm font-bold"
          >
            {calling ? (
              <>
                <Loader2 className="h-5 w-5 animate-spin" aria-hidden="true" />
                <span>Simulating Call…</span>
              </>
            ) : (
              <>
                <Phone className="h-5 w-5" aria-hidden="true" />
                <span>Simulate Call</span>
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
        {hasRole(user, "admin") && user && (
          <ContactPermissionPanel key={`${user.tenant_id}:${user.user_id}:${user.auth_method}`}
            canApprove={user.auth_method === "jwt"}
          onApprove={onApproveContactPermission}
            onGetStatus={onGetContactPermissionStatus}
            onGetAudit={onGetContactPermissionAudit}
            onRevoke={onRevokeContactPermission} />
        )}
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
                Permanent opt-outs. This dashboard cannot remove them or override them with permission.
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
              placeholder="+15550100100"
              autoComplete="off"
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
                    <p className="font-mono text-sm text-white">Number ending {entry.phone.slice(-4)}</p>
                    <p className="truncate text-xs text-zinc-300">
                      {entry.reason || "opt_out"} · {entry.source || "manual"}
                    </p>
                  </div>
                  <span className="badge-pill bg-rose-500/15 text-rose-200">Permanent</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </section>
    </div>
  );
}
