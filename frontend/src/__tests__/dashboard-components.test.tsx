import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { BarChart3, History, Plus, Settings, Users } from "lucide-react";
import { describe, expect, it, vi } from "vitest";
import { AgentsPanel } from "@/components/dashboard/AgentsPanel";
import { AuthBar } from "@/components/dashboard/AuthBar";
import { CallsTable } from "@/components/dashboard/CallsTable";
import { DialAndDncPanel } from "@/components/dashboard/DialAndDncPanel";
import { LoginModal } from "@/components/dashboard/LoginModal";
import { SimulatorAndSystemPanel } from "@/components/dashboard/SimulatorAndSystemPanel";
import { TabBar, type TabDefinition } from "@/components/dashboard/TabBar";
import type { AgentProfile, AuthUser, CallRecord, TabId } from "@/lib/types";

const SAMPLE_TABS: TabDefinition<TabId>[] = [
  { id: "dial", label: "Dial & DNC", icon: Plus },
  { id: "calls", label: "Call Log", icon: History },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
  { id: "agents", label: "Agents", icon: Users },
  { id: "system", label: "Simulator & System", icon: Settings },
];

const OPERATOR_USER: AuthUser = {
  user_id: "u-op",
  username: "operator",
  role: "operator",
  tenant_id: "default",
};

const VIEWER_USER: AuthUser = {
  user_id: "u-view",
  username: "viewer",
  role: "viewer",
  tenant_id: "default",
};

const ADMIN_USER: AuthUser = {
  user_id: "u-adm",
  username: "admin",
  role: "admin",
  auth_method: "jwt",
  tenant_id: "default",
};

const PERMISSION_ID = "f3123456-78ab-4cde-8f01-23456789abcd";

const SAMPLE_AGENT: AgentProfile = {
  id: "00000000-0000-0000-0000-000000000001",
  tenant_id: "default",
  name: "Priya",
  description: "Bilingual loan specialist",
  voice_english: "en-IN-NeerjaNeural",
  voice_hindi: "hi-IN-SwaraNeural",
  language_mode: "auto",
  escalation_number: "+15550100199",
};

describe("TabBar keyboard and ARIA semantics", () => {
  it("renders WAI-ARIA tablist and supports ArrowRight/ArrowLeft/Home/End navigation", () => {
    const onSelect = vi.fn();
    render(<TabBar tabs={SAMPLE_TABS} activeTab="dial" onSelect={onSelect} />);

    const tablist = screen.getByRole("tablist", { name: "Dashboard sections" });
    expect(tablist).toBeInTheDocument();

    const dialTab = screen.getByRole("tab", { name: "Dial & DNC" });
    expect(dialTab).toHaveAttribute("aria-selected", "true");
    expect(dialTab).toHaveAttribute("aria-controls", "panel-dial");

    fireEvent.keyDown(dialTab, { key: "ArrowRight" });
    expect(onSelect).toHaveBeenCalledWith("calls");

    fireEvent.keyDown(dialTab, { key: "ArrowLeft" });
    expect(onSelect).toHaveBeenCalledWith("system");

    fireEvent.keyDown(dialTab, { key: "End" });
    expect(onSelect).toHaveBeenCalledWith("system");

    fireEvent.keyDown(dialTab, { key: "Home" });
    expect(onSelect).toHaveBeenCalledWith("dial");
  });
});

describe("AuthBar & LoginModal RBAC and non-prod hints", () => {
  it("displays signed-in user role badge and Sign Out action", () => {
    const onLogout = vi.fn();
    render(
      <AuthBar
        user={{ ...OPERATOR_USER, username: "alice-ops" }}
        onOpenLogin={vi.fn()}
        onLogout={onLogout}
      />
    );

    expect(screen.getByText("alice-ops")).toBeInTheDocument();
    expect(screen.getByText("operator")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(onLogout).toHaveBeenCalledTimes(1);
  });

  it("shows non-prod quick-fill role buttons only when env is non-production", () => {
    const { rerender } = render(
      <LoginModal open={true} isNonProduction={true} onClose={vi.fn()} onSubmit={vi.fn()} />
    );
    expect(screen.getByText("Non-production environment detected")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Use operator" }));
    expect(screen.getByLabelText("Username")).toHaveValue("operator");

    rerender(
      <LoginModal open={true} isNonProduction={false} onClose={vi.fn()} onSubmit={vi.fn()} />
    );
    expect(screen.queryByText("Non-production environment detected")).not.toBeInTheDocument();
  });
});

describe("DialAndDncPanel", () => {
  const defaults = {
    agents: [SAMPLE_AGENT], selectedAgent: SAMPLE_AGENT.id, onSelectAgent: vi.fn(),
    activeCallsCount: 0, dncEntries: [], dncLoading: false,
    onInitiateCall: vi.fn(), onAddDnc: vi.fn(),
    onApproveContactPermission: vi.fn(), onGetContactPermissionStatus: vi.fn(), onGetContactPermissionAudit: vi.fn(), onRevokeContactPermission: vi.fn(), onRefreshDnc: vi.fn(),
  };

  it("enforces viewer read-only gating and labels the offline-only scope", () => {
    render(<DialAndDncPanel {...defaults} user={VIEWER_USER} />);
    expect(screen.getByText(/Offline-only contact permission notice/i)).toBeInTheDocument();
    expect(screen.getByText(/Real carrier calls and new call recording are disabled/)).toBeInTheDocument();
    expect(screen.getByLabelText("Phone Number")).toHaveAttribute("placeholder", "+15550100100");
    expect(screen.getByRole("button", { name: "Simulate Call" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add to DNC List" })).toBeDisabled();
    expect(screen.queryByText("Contact Permission & Review")).not.toBeInTheDocument();
  });

  it("requires an approved permission ID, active agent and phone; clears the ID before reuse", async () => {
    const onInitiateCall = vi.fn().mockResolvedValue({ call_sid: "OFF-CALL-1", status: "queued", mode: "offline" });
    const onAddDnc = vi.fn().mockResolvedValue(undefined);
    const { rerender } = render(
      <DialAndDncPanel {...defaults} user={OPERATOR_USER} selectedAgent="" onInitiateCall={onInitiateCall}
        onAddDnc={onAddDnc} dncEntries={[{ id: "d1", phone: "+15550100111", reason: "caller_opt_out" }]} />
    );
    const dialButton = screen.getByRole("button", { name: "Simulate Call" });
    fireEvent.change(screen.getByLabelText("Phone Number"), { target: { value: "+15550100100" } });
    expect(dialButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Approved Permission ID"), { target: { value: "not-a-uuid" } });
    expect(dialButton).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Approved Permission ID"), { target: { value: PERMISSION_ID } });
    expect(dialButton).toBeDisabled();
    expect(onInitiateCall).not.toHaveBeenCalled();
    rerender(<DialAndDncPanel {...defaults} user={OPERATOR_USER} onInitiateCall={onInitiateCall}
      onAddDnc={onAddDnc} dncEntries={[{ id: "d1", phone: "+15550100111", reason: "caller_opt_out" }]} />);
    expect(dialButton).not.toBeDisabled();
    fireEvent.click(dialButton);
    await waitFor(() => expect(onInitiateCall).toHaveBeenCalledWith({
      phone_number: "+15550100100", agent_id: SAMPLE_AGENT.id, permission_id: PERMISSION_ID,
    }));
    expect(await screen.findByText(/Offline call simulated for number ending 0100/)).toBeInTheDocument();
    expect(screen.getByLabelText("Approved Permission ID")).toHaveValue("");
    expect(dialButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText("DNC Phone Number"), { target: { value: "+15550100100" } });
    fireEvent.click(screen.getByRole("button", { name: "Add to DNC List" }));
    await waitFor(() => expect(onAddDnc).toHaveBeenCalledWith({ phone_number: "+15550100100", reason: "manual_opt_out" }));
    expect(screen.getByText("Number ending 0111")).toBeInTheDocument();
    expect(screen.queryByText("+15550100111")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /remove/i })).not.toBeInTheDocument();
  });

  it("does not display a live or unknown API response as a successful simulation", async () => {
    const onInitiateCall = vi.fn().mockResolvedValue({ call_sid: "UNEXPECTED", status: "queued", mode: "live" });
    render(<DialAndDncPanel {...defaults} user={OPERATOR_USER} onInitiateCall={onInitiateCall} />);
    fireEvent.change(screen.getByLabelText("Phone Number"), { target: { value: "+15550100100" } });
    fireEvent.change(screen.getByLabelText("Approved Permission ID"), { target: { value: PERMISSION_ID } });
    fireEvent.click(screen.getByRole("button", { name: "Simulate Call" }));
    expect(await screen.findByText(/Unexpected API mode/)).toBeInTheDocument();
    expect(screen.queryByText(/Offline call simulated/)).not.toBeInTheDocument();
    expect(screen.getByLabelText("Approved Permission ID")).toHaveValue("");
  });

  it("restricts external receipt approval and contact-state inspection to admins, masks results and clears receipt", async () => {
    const onApproveContactPermission = vi.fn().mockResolvedValue({ permission_id: PERMISSION_ID,
      phone_last_four: "0100", agent_id: SAMPLE_AGENT.id, expires_at: 1798761600, review_of: "call:synthetic-123" });
    const onGetContactPermissionStatus = vi.fn().mockResolvedValue({ phone_last_four: "0100",
      last_contact_ref: "call:synthetic-123", last_contact_at: 1798372800, permanent_dnc: true, pending_review: true, active_session: true });
    const { rerender } = render(<DialAndDncPanel {...defaults} user={OPERATOR_USER} onApproveContactPermission={onApproveContactPermission} onGetContactPermissionStatus={onGetContactPermissionStatus} />);
    expect(screen.queryByLabelText("Signed external permission receipt")).not.toBeInTheDocument();
    rerender(<DialAndDncPanel {...defaults} user={ADMIN_USER} onApproveContactPermission={onApproveContactPermission} onGetContactPermissionStatus={onGetContactPermissionStatus} />);
    fireEvent.change(screen.getByLabelText("Contact status phone number"), { target: { value: "+15550100100" } });
    fireEvent.click(screen.getByRole("button", { name: "Check Contact Status" }));
    expect(await screen.findByText("Permanent DNC: Blocked")).toBeInTheDocument();
    expect(screen.getByText("Pending review: Yes — do not dial")).toBeInTheDocument();
    expect(screen.getByText("Active session: Yes — do not dial")).toBeInTheDocument();
    expect(screen.getByText("call:synthetic-123")).toBeInTheDocument();
    expect(screen.getByLabelText("Contact status phone number")).toHaveValue("");
    expect(onGetContactPermissionStatus).toHaveBeenCalledWith("+15550100100");
    const receiptInput = screen.getByLabelText("Signed external permission receipt");
    expect(receiptInput).toHaveAttribute("type", "password");
    fireEvent.change(receiptInput, { target: { value: "synthetic.jwt.receipt" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify and Approve Permission" }));
    expect(await screen.findByText(PERMISSION_ID)).toBeInTheDocument();
    expect(receiptInput).toHaveValue("");
    expect(onApproveContactPermission).toHaveBeenCalledWith("synthetic.jwt.receipt");
    expect(screen.queryByText("synthetic.jwt.receipt")).not.toBeInTheDocument();
  });

  it("allows API-key admins to inspect contact status but not approve receipts", () => {
    render(<DialAndDncPanel {...defaults} user={{ ...ADMIN_USER, auth_method: "api_key" }} />);
    expect(screen.getByLabelText("Contact status phone number")).toBeInTheDocument();
    expect(screen.queryByLabelText("Signed external permission receipt")).not.toBeInTheDocument();
    expect(screen.getByText(/API-key sessions are inspection-only/)).toBeInTheDocument();
  });

  it("audits a specific masked grant and allows a named admin to revoke with a case reference", async () => {
    const onGetContactPermissionAudit = vi.fn().mockResolvedValue({ permission_id: PERMISSION_ID, phone_last_four: "0100", channel: "voice", purpose: "loan_followup", issued_at: 1798372800, expires_at: 1798376400, approved_by: "admin-1", approved_at: 1798372801, consumed_at: null, revoked_at: null, call_sid: null });
    const onRevokeContactPermission = vi.fn().mockResolvedValue({ revoked: true });
    const { rerender } = render(<DialAndDncPanel {...defaults} user={{ ...ADMIN_USER, auth_method: "api_key" }} onGetContactPermissionAudit={onGetContactPermissionAudit} onRevokeContactPermission={onRevokeContactPermission} />);
    fireEvent.change(screen.getByLabelText("Permission ID to audit"), { target: { value: PERMISSION_ID } });
    fireEvent.click(screen.getByRole("button", { name: "Inspect Permission Audit" }));
    expect(await screen.findByText(/Number ending 0100 · voice/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Revoke This Permission Permanently" })).not.toBeInTheDocument();
    rerender(<DialAndDncPanel {...defaults} user={ADMIN_USER} onGetContactPermissionAudit={onGetContactPermissionAudit} onRevokeContactPermission={onRevokeContactPermission} />);
    // Authentication-method changes clear stale inspected grant state.
    expect(screen.queryByText(/Number ending 0100 · voice/)).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Permission ID to audit"), { target: { value: PERMISSION_ID } });
    fireEvent.click(screen.getByRole("button", { name: "Inspect Permission Audit" }));
    expect(await screen.findByRole("button", { name: "Revoke This Permission Permanently" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Revocation evidence reference"), { target: { value: "case/review-1" } });
    fireEvent.click(screen.getByRole("button", { name: "Revoke This Permission Permanently" }));
    expect(await screen.findByText(/Permission revocation confirmed/)).toBeInTheDocument();
    expect(onRevokeContactPermission).toHaveBeenCalledWith(PERMISSION_ID, "case/review-1");
    expect(screen.queryByRole("button", { name: "Revoke This Permission Permanently" })).not.toBeInTheDocument();
  });

  it("does not echo a rejected receipt or server error that may contain it", async () => {
    const onApproveContactPermission = vi.fn().mockRejectedValue(new Error("rejected synthetic.jwt.receipt"));
    render(<DialAndDncPanel {...defaults} user={ADMIN_USER} onApproveContactPermission={onApproveContactPermission} />);
    const input = screen.getByLabelText("Signed external permission receipt");
    fireEvent.change(input, { target: { value: "synthetic.jwt.receipt" } });
    fireEvent.click(screen.getByRole("button", { name: "Verify and Approve Permission" }));
    expect(await screen.findByText(/Permission approval could not be confirmed/)).toBeInTheDocument();
    expect(screen.queryByText(/synthetic.jwt.receipt/)).not.toBeInTheDocument();
    expect(input).toHaveValue("");
  });
});

describe("CallsTable & TranscriptModal", () => {
  const sampleCall: CallRecord = {
    id: "call-1",
    call_sid: "CA-SIM-1",
    phone: "+15550100100",
    status: "completed",
    intent: "interested",
    loan_amount: "5 lakh",
    callback_time: "2026-11-30 11:00 IST",
    summary: "Customer confirmed 5 lakh loan inquiry.",
    summary_verified: true,
    recording_url: "/api/v1/recordings/call-1?expires=1999999999&sig=0123456789abcdef",
    duration_s: 42,
    language: "en",
    created_at: "2026-11-29T09:00:00Z",
  };

  it("renders signed recording audio, omits dead cursor-pointer on rows, and closes TranscriptModal on Escape", async () => {
    const loadTurns = vi.fn().mockResolvedValue([
      { turn_index: 0, speaker: "user", transcript: "I need 5 lakh loan", intent: "interested" },
    ]);

    const { container } = render(
      <CallsTable
        calls={[sampleCall]}
        callbacks={[]}
        user={OPERATOR_USER}
        onRefresh={vi.fn()}
        onWarmTransfer={vi.fn()}
        onBookCallback={vi.fn()}
        loadTurns={loadTurns}
      />
    );

    const row = container.querySelector("tbody tr");
    expect(row?.className).not.toContain("cursor-pointer");

    const audio = screen.getByLabelText("Call recording for +15550100100");
    expect(audio).toHaveAttribute(
      "src",
      expect.stringContaining("/api/v1/recordings/call-1?expires=1999999999&sig=0123456789abcdef")
    );

    fireEvent.click(screen.getByRole("button", { name: "View transcript for +15550100100" }));
    const dialog = await screen.findByRole("dialog");
    expect(dialog).toBeInTheDocument();
    expect(screen.getByText("Loan Amount: 5 lakh")).toBeInTheDocument();
    expect(screen.getByText("Callback: 2026-11-30 11:00 IST")).toBeInTheDocument();
    expect(screen.getByText("Verified Summary")).toBeInTheDocument();
    expect(await screen.findByText("I need 5 lakh loan")).toBeInTheDocument();

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
  });
});

describe("AgentsPanel & SimulatorAndSystemPanel", () => {
  it("opens agent detail drawer on Monitor click and gates Create Agent to admin", () => {
    const { rerender } = render(
      <AgentsPanel
        agents={[SAMPLE_AGENT]}
        user={VIEWER_USER}
        onSelectForCall={vi.fn()}
        onCreateAgent={vi.fn()}
        onUpdateAgent={vi.fn()}
        onDeactivateAgent={vi.fn()}
      />
    );

    expect(screen.queryByRole("button", { name: "Create Agent" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Inspect Priya details" }));
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    rerender(
      <AgentsPanel
        agents={[SAMPLE_AGENT]}
        user={ADMIN_USER}
        onSelectForCall={vi.fn()}
        onCreateAgent={vi.fn()}
        onUpdateAgent={vi.fn()}
        onDeactivateAgent={vi.fn()}
      />
    );
    expect(screen.getByRole("button", { name: "Create Agent" })).toBeInTheDocument();
  });

  it("triggers offline simulator and avoids stale Kokoro/Railway copy", async () => {
    const onRunSimulator = vi.fn().mockResolvedValue({
      total_calls: 5,
      completed_calls: 5,
      task_completion_rate: 1.0,
      barge_in_count: 2,
      p50_barge_in_stop_ms: 44,
      p95_barge_in_stop_ms: 72,
      avg_stt_ms: 5,
      avg_llm_ms: 2,
      avg_tts_ms: 1,
      avg_playback_ms: 65,
      p50_total_ms: 120,
      p95_total_ms: 210,
      wall_time_seconds: 1.4,
      errors: [],
    });

    const { container } = render(
      <SimulatorAndSystemPanel
        healthInfo={{
          status: "ok",
          env: "development",
          tts_provider: "edge",
          llm_provider: "offline",
          stt_provider: "offline",
        }}
        readyzInfo={{ status: "ready" }}
        stats={{
          total_calls_today: 5,
          avg_duration_seconds: 18,
          intent_breakdown: { interested: 5 },
          recent_calls: [],
          active_calls: 1,
          latency: {
            sample_count: 10,
            avg_stt_ms: 8,
            avg_llm_ms: 3,
            avg_tts_ms: 4,
            avg_playback_ms: 60,
            avg_total_ms: 75,
            p50_total_ms: 70,
            p95_total_ms: 140,
            recent: [],
          },
        }}
        user={OPERATOR_USER}
        onRunDiagnostics={vi.fn()}
        onRunSimulator={onRunSimulator}
      />
    );

    expect(container.textContent).not.toMatch(/kokoro/i);
    expect(container.textContent).not.toMatch(/railway/i);
    expect(container.textContent).toContain("EDGE TTS");
    expect(screen.getByText("/api/v1/ws/twilio")).toBeInTheDocument();
    expect(screen.getByText("ws://localhost:18081/api/v1/ws/twilio")).toBeInTheDocument();
    expect(screen.getByText("Streaming")).toBeInTheDocument();
    expect(screen.getByText(/Active streams: 1/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Run Simulator" }));
    await waitFor(() => {
      expect(onRunSimulator).toHaveBeenCalledWith({ calls: 5, concurrency: 2, seed: 42 });
    });
    expect(await screen.findByText("100%")).toBeInTheDocument();
    expect(screen.getByText("72ms")).toBeInTheDocument();
    expect(screen.getByText("STT avg: 5ms")).toBeInTheDocument();
    expect(screen.getByText("Total P50: 120ms")).toBeInTheDocument();
  });
});
