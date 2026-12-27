"use client";

import { useState } from "react";
import type { ContactPermissionApproval, ContactPermissionAudit, ContactPermissionStatus } from "@/lib/types";
import { isPermissionId, previewE164 } from "@/lib/types";

interface ContactPermissionPanelProps {
  canApprove: boolean;
  onApprove: (receipt: string) => Promise<ContactPermissionApproval>;
  onGetStatus: (phoneNumber: string) => Promise<ContactPermissionStatus>;
  onGetAudit: (permissionId: string) => Promise<ContactPermissionAudit>;
  onRevoke: (permissionId: string, evidenceRef: string) => Promise<{ revoked: boolean }>;
}

function formatEpoch(seconds: number) {
  const date = new Date(seconds * 1000);
  return Number.isFinite(date.getTime()) ? date.toISOString() : "Unknown timestamp";
}

export function ContactPermissionPanel({ canApprove, onApprove, onGetStatus, onGetAudit, onRevoke }: ContactPermissionPanelProps) {
  const [receipt, setReceipt] = useState("");
  const [approval, setApproval] = useState<ContactPermissionApproval | null>(null);
  const [approving, setApproving] = useState(false);
  const [approvalError, setApprovalError] = useState("");
  const [statusPhone, setStatusPhone] = useState("");
  const [status, setStatus] = useState<ContactPermissionStatus | null>(null);
  const [checking, setChecking] = useState(false);
  const [statusError, setStatusError] = useState("");
  const [copyFeedback, setCopyFeedback] = useState("");

  const approve = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canApprove || !receipt.trim() || approving) return;
    setApproving(true);
    setApproval(null);
    setApprovalError("");
    const submittedReceipt = receipt.trim();
    // Keep the external receipt only in transient form state. Never echo, store, or log it.
    setReceipt("");
    try {
      const result = await onApprove(submittedReceipt);
      if (!isPermissionId(result.permission_id ?? "") || !/^\d{4}$/.test(result.phone_last_four ?? "") || !Number.isSafeInteger(result.expires_at)) {
        setApprovalError("The server did not return a recognized permission. Verify the attempt before retrying.");
        return;
      }
      setApproval(result);
    } catch {
      setApprovalError("Permission approval could not be confirmed. The server must verify an independent signed receipt; inspect the attempt before retrying.");
    } finally {
      setApproving(false);
    }
  };

  const inspect = async (event: React.FormEvent) => {
    event.preventDefault();
    const phone = previewE164(statusPhone);
    if (!phone || checking) return;
    setChecking(true);
    setStatus(null);
    setStatusError("");
    setCopyFeedback("");
    setStatusPhone("");
    try {
      const result = await onGetStatus(phone);
      if (!/^\d{4}$/.test(result.phone_last_four ?? "") || typeof result.permanent_dnc !== "boolean" || typeof result.pending_review !== "boolean" || typeof result.active_session !== "boolean") {
        setStatusError("Contact status response was incomplete. No permission is implied.");
        return;
      }
      setStatus(result);
    } catch {
      setStatusError("Contact status could not be confirmed. Do not dial.");
    } finally {
      setChecking(false);
    }
  };

  const copyReference = async () => {
    if (!status?.last_contact_ref) return;
    try {
      await navigator.clipboard.writeText(status.last_contact_ref);
      setCopyFeedback("Review reference copied.");
    } catch {
      setCopyFeedback("Select and copy the displayed reference manually.");
    }
  };

  return (
    <section aria-labelledby="permission-heading" className="glass-panel w-full space-y-5 p-6">
      <div>
        <h2 id="permission-heading" className="text-lg font-bold text-white">Contact Permission &amp; Review</h2>
        <p className="text-xs text-zinc-300">Administrator only. Inspect contact state before sending its review reference to an independent verifier. A status check or review does not grant permission, and permanent DNC cannot be overridden.</p>
      </div>
      <form onSubmit={inspect} className="space-y-3 border-b border-white/10 pb-5">
        <label htmlFor="permission-status-phone" className="block text-xs font-semibold text-zinc-300">Contact status phone number</label>
        <input id="permission-status-phone" type="tel" value={statusPhone} autoComplete="off" disabled={checking}
          placeholder="+15550100100" onChange={(event) => setStatusPhone(event.target.value)} className="glass-input" />
        <button type="submit" disabled={checking || !previewE164(statusPhone)} className="btn-primary w-full text-xs">
          {checking ? "Checking…" : "Check Contact Status"}
        </button>
        {statusError && <p role="alert" className="text-xs text-rose-300">{statusError}</p>}
        {status && (
          <div role="status" className="space-y-2 rounded-xl border border-white/10 p-3 text-sm text-zinc-200">
            <p>Number ending {status.phone_last_four}</p>
            <p>Permanent DNC: {status.permanent_dnc ? "Blocked" : "No permanent block recorded"}</p>
            <p>Pending review: {status.pending_review ? "Yes — do not dial" : "None recorded"}</p>
            <p>Active session: {status.active_session ? "Yes — do not dial" : "None recorded"}</p>
            <p>Latest contact: {status.last_contact_at === null ? "None recorded" : formatEpoch(status.last_contact_at)}</p>
            {status.last_contact_ref && (
              <div className="space-y-2">
                <p>Latest contact review reference:</p>
                <code className="block break-all font-mono text-indigo-200">{status.last_contact_ref}</code>
                <button type="button" onClick={copyReference} className="glass-pill text-xs">Copy Review Reference</button>
                {copyFeedback && <p>{copyFeedback}</p>}
              </div>
            )}
            <p className="text-xs text-amber-200">Status alone does not authorize a dial. Fresh affirmative signed evidence is required.</p>
          </div>
        )}
      </form>
      {canApprove ? <form onSubmit={approve} className="space-y-3">
        <label htmlFor="permission-receipt" className="block text-xs font-semibold text-zinc-300">Signed external permission receipt</label>
        <input id="permission-receipt" type="password" value={receipt} disabled={approving} onChange={(event) => setReceipt(event.target.value)}
          autoComplete="off" spellCheck={false} maxLength={4096} aria-describedby="permission-receipt-help" className="glass-input" />
        <p id="permission-receipt-help" className="text-xs text-zinc-300">Paste a receipt from the independent verifier for voice / loan follow-up. The server validates authenticity, scope, expiry and contact state. There is no local receipt generator. Use synthetic test evidence only.</p>
        <button type="submit" disabled={approving || !receipt.trim()} className="btn-primary w-full text-xs">
          {approving ? "Verifying…" : "Verify and Approve Permission"}
        </button>
        {approvalError && <p role="alert" className="text-xs text-rose-300">{approvalError}</p>}
        {approval && (
          <div role="status" className="space-y-2 rounded-xl border border-emerald-400/30 bg-emerald-500/10 p-3 text-sm text-emerald-200">
            <p>Server-approved one-shot offline permission for number ending {approval.phone_last_four}.</p>
            <p>Permission ID: <code className="break-all font-mono">{approval.permission_id}</code></p>
            <p>Agent: <code className="break-all font-mono">{approval.agent_id}</code></p>
            <p>Expires: {formatEpoch(approval.expires_at)}</p>
            <p className="text-xs">Copy the permission ID into the simulation form. Final server checks still apply; this is not carrier or legal-consent validation.</p>
          </div>
        )}
      </form> : <p className="text-xs text-amber-200">Sign in with a named administrator account to approve a receipt. API-key sessions are inspection-only.</p>}
      <PermissionAuditPanel canRevoke={canApprove} onGetAudit={onGetAudit} onRevoke={onRevoke} />
    </section>
  );
}

interface PermissionAuditPanelProps {
  canRevoke: boolean;
  onGetAudit: (permissionId: string) => Promise<ContactPermissionAudit>;
  onRevoke: (permissionId: string, evidenceRef: string) => Promise<{ revoked: boolean }>;
}

function PermissionAuditPanel({ canRevoke, onGetAudit, onRevoke }: PermissionAuditPanelProps) {
  const [id, setId] = useState("");
  const [audit, setAudit] = useState<ContactPermissionAudit | null>(null);
  const [reference, setReference] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState("");
  const validReference = /^[A-Za-z0-9][A-Za-z0-9_./:-]{2,119}$/.test(reference.trim());

  const inspect = async (event: React.FormEvent) => {
    event.preventDefault();
    const permissionId = id.trim();
    if (!isPermissionId(permissionId) || busy) return;
    setBusy(true);
    setAudit(null);
    setReference("");
    setFeedback("");
    try {
      const result = await onGetAudit(permissionId);
      if (result.permission_id.toLowerCase() !== permissionId.toLowerCase() || !/^\d{4}$/.test(result.phone_last_four)) {
        setFeedback("The server returned an unexpected audit. No contact permission is implied.");
        return;
      }
      setAudit(result);
    } catch {
      setFeedback("Permission audit could not be confirmed. Do not dial.");
    } finally {
      setBusy(false);
    }
  };

  const revoke = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canRevoke || !audit || audit.revoked_at !== null || !validReference || busy) return;
    setBusy(true);
    setFeedback("");
    const permissionId = audit.permission_id;
    const evidenceRef = reference.trim();
    // The server is authoritative; clear the stale view during a write and never guess success.
    setAudit(null);
    setReference("");
    try {
      const result = await onRevoke(permissionId, evidenceRef);
      if (result.revoked !== true) throw new Error("Revocation not confirmed");
      setFeedback("Permission revocation confirmed. This does not cancel a previous attempt or change permanent DNC. Reload the audit to view its recorded state.");
    } catch {
      setFeedback("Revocation could not be confirmed. Reload the permission audit before taking another action.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4 border-t border-white/10 pt-5">
      <form onSubmit={inspect} className="space-y-3">
        <label htmlFor="permission-audit-id" className="block text-xs font-semibold text-zinc-300">Permission ID to audit</label>
        <input id="permission-audit-id" type="text" value={id} maxLength={36} autoComplete="off" disabled={busy} spellCheck={false}
          onChange={(event) => { setId(event.target.value); setAudit(null); setReference(""); }} className="glass-input" />
        <button type="submit" disabled={busy || !isPermissionId(id.trim())} className="btn-primary w-full text-xs">Inspect Permission Audit</button>
      </form>
      {feedback && <p role="status" className="text-xs text-amber-200">{feedback}</p>}
      {audit && (
        <div className="space-y-2 rounded-xl border border-white/10 p-3 text-sm text-zinc-200" role="status">
          <p>Number ending {audit.phone_last_four} · {audit.channel} / {audit.purpose}</p>
          <p className="break-all">Permission ID: {audit.permission_id}</p>
          <p>Issued: {formatEpoch(audit.issued_at)} · Expires: {formatEpoch(audit.expires_at)}</p>
          <p>Approved by: {audit.approved_by} · {formatEpoch(audit.approved_at)}</p>
          <p>Consumed: {audit.consumed_at === null ? "Not recorded" : `${formatEpoch(audit.consumed_at)} by ${audit.consumed_by ?? "unknown actor"}`}</p>
          {audit.call_sid && <p className="break-all">Call reference: {audit.call_sid}</p>}
          <p>Revoked: {audit.revoked_at === null ? "Not recorded" : `${formatEpoch(audit.revoked_at)} by ${audit.revoked_by ?? "unknown actor"}`}</p>
          {audit.revoke_ref && <p className="break-all">Revocation reference: {audit.revoke_ref}</p>}
          <p className="text-xs text-amber-200">An audit does not grant, renew or release permission. The server still verifies all restrictions at dial time.</p>
          {canRevoke && audit.revoked_at === null && (
            <form onSubmit={revoke} className="space-y-2 border-t border-white/10 pt-3">
              <label htmlFor="permission-revoke-ref" className="block text-xs font-semibold">Revocation evidence reference</label>
              <input id="permission-revoke-ref" type="text" value={reference} autoComplete="off" maxLength={120}
                onChange={(event) => setReference(event.target.value)} placeholder="case/review-id" className="glass-input" />
              <p className="text-xs">Use an opaque case reference only, not caller transcripts. Revocation is irreversible for this grant. It neither removes DNC nor reverses a previously consumed attempt.</p>
              <button type="submit" disabled={busy || !validReference} className="btn-primary w-full text-xs">Revoke This Permission Permanently</button>
            </form>
          )}
        </div>
      )}
    </div>
  );
}
