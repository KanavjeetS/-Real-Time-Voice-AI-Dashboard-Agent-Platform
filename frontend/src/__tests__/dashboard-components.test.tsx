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
  tenant_id: "default",
};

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
  it("enforces viewer read-only gating and shows TRAI notice + synthetic placeholder", () => {
    render(
      <DialAndDncPanel
        agents={[SAMPLE_AGENT]}
        selectedAgent={SAMPLE_AGENT.id}
        onSelectAgent={vi.fn()}
        user={VIEWER_USER}
        activeCallsCount={0}
        dncEntries={[]}
        dncLoading={false}
        onInitiateCall={vi.fn()}
        onAddDnc={vi.fn()}
        onRemoveDnc={vi.fn()}
        onRefreshDnc={vi.fn()}
      />
    );

    expect(screen.getByText(/TRAI Calling Hours & Recording Consent Notice/i)).toBeInTheDocument();
    expect(screen.getByLabelText("Phone Number")).toHaveAttribute("placeholder", "+910000000000");
    expect(screen.getByRole("button", { name: "Call Now" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add to DNC List" })).toBeDisabled();
  });

  it("allows operator to initiate calls and manage DNC entries", async () => {
    const onInitiateCall = vi.fn().mockResolvedValue({
      call_sid: "OFF-CALL-1",
      status: "queued",
      to: "+15550100100",
      mode: "offline",
    });
    const onAddDnc = vi.fn().mockResolvedValue(undefined);
    const onRemoveDnc = vi.fn().mockResolvedValue(undefined);

    render(
      <DialAndDncPanel
        agents={[SAMPLE_AGENT]}
        selectedAgent={SAMPLE_AGENT.id}
        onSelectAgent={vi.fn()}
        user={OPERATOR_USER}
        activeCallsCount={0}
        dncEntries={[{ id: "d1", phone: "+15550100111", reason: "caller_opt_out" }]}
        dncLoading={false}
        onInitiateCall={onInitiateCall}
        onAddDnc={onAddDnc}
        onRemoveDnc={onRemoveDnc}
        onRefreshDnc={vi.fn()}
      />
    );

    fireEvent.change(screen.getByLabelText("Phone Number"), {
      target: { value: "+15550100100" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Call Now" }));

    await waitFor(() => {
      expect(onInitiateCall).toHaveBeenCalledWith({
        phone_number: "+15550100100",
        agent_id: SAMPLE_AGENT.id,
        lead_name: undefined,
      });
    });

    fireEvent.change(screen.getByLabelText("DNC Phone Number"), {
      target: { value: "+15550100100" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add to DNC List" }));
    await waitFor(() => {
      expect(onAddDnc).toHaveBeenCalledWith({
        phone_number: "+15550100100",
        reason: "manual_opt_out",
      });
    });

    fireEvent.click(screen.getByRole("button", { name: "Remove +15550100111 from DNC list" }));
    await waitFor(() => {
      expect(onRemoveDnc).toHaveBeenCalledWith("+15550100111");
    });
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
