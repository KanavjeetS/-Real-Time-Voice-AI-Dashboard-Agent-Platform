"use client";

import { useCallback, useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import {
  Activity,
  AlertCircle,
  BarChart3,
  Clock,
  History,
  Mic,
  Phone,
  Plus,
  RefreshCcw,
  Settings,
  ShieldCheck,
  Users,
} from "lucide-react";
import { AgentsPanel } from "@/components/dashboard/AgentsPanel";
import { AnalyticsPanel } from "@/components/dashboard/AnalyticsPanel";
import { AuthBar } from "@/components/dashboard/AuthBar";
import { CallsTable } from "@/components/dashboard/CallsTable";
import { DialAndDncPanel } from "@/components/dashboard/DialAndDncPanel";
import { LoginModal } from "@/components/dashboard/LoginModal";
import { SimulatorAndSystemPanel } from "@/components/dashboard/SimulatorAndSystemPanel";
import { StatCard } from "@/components/dashboard/StatCard";
import { TabBar, type TabDefinition } from "@/components/dashboard/TabBar";
import { apiClient, DEFAULT_API_BASE_URL } from "@/lib/api";
import type {
  AgentCreate,
  AgentProfile,
  AgentUpdate,
  AuthUser,
  CallbackBooking,
  CallRecord,
  DashboardStats,
  DncEntry,
  HealthInfo,
  InitiateCallRequest,
  LoginRequest,
  ReadyzInfo,
  TabId,
  UserRole,
} from "@/lib/types";
import { formatDuration } from "@/lib/types";
import { cn } from "@/lib/utils";

const TOKEN_STORAGE_KEY = "vahanai_access_token";

const TABS: TabDefinition<TabId>[] = [
  { id: "dial", label: "Dial & DNC", icon: Plus },
  { id: "calls", label: "Call Log", icon: History },
  { id: "analytics", label: "Analytics", icon: BarChart3 },
  { id: "agents", label: "Agents", icon: Users },
  { id: "system", label: "Simulator & System", icon: Settings },
];

export default function Dashboard() {
  const prefersReducedMotion = useReducedMotion();

  const [activeTab, setActiveTab] = useState<TabId>("dial");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loginOpen, setLoginOpen] = useState(false);

  const [healthStatus, setHealthStatus] = useState<"ok" | "error" | "checking">("checking");
  const [healthInfo, setHealthInfo] = useState<HealthInfo | null>(null);
  const [readyzInfo, setReadyzInfo] = useState<ReadyzInfo | null>(null);

  const [agents, setAgents] = useState<AgentProfile[]>([]);
  const [selectedAgent, setSelectedAgent] = useState<string>("");
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [dncEntries, setDncEntries] = useState<DncEntry[]>([]);
  const [dncLoading, setDncLoading] = useState(false);
  const [callbacks, setCallbacks] = useState<CallbackBooking[]>([]);
  const [fetchError, setFetchError] = useState<string | null>(null);

  const handleLogout = useCallback(() => {
    apiClient.setToken(null);
    if (typeof window !== "undefined") {
      window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
    setUser(null);
  }, []);

  const checkHealth = useCallback(async () => {
    setHealthStatus("checking");
    try {
      const [h, r] = await Promise.all([apiClient.getHealth(), apiClient.getReadyz()]);
      setHealthInfo(h);
      setReadyzInfo(r.payload);
      setHealthStatus(h.status === "ok" ? "ok" : "error");
    } catch {
      setHealthStatus("error");
      setHealthInfo(null);
      setReadyzInfo(null);
    }
  }, []);

  const fetchProtectedData = useCallback(async () => {
    try {
      const [agentList, statsData, dncList, cbList] = await Promise.all([
        apiClient.listAgents(),
        apiClient.getDashboardStats(),
        apiClient.listDnc(),
        apiClient.listCallbacks(),
      ]);
      setAgents(agentList);
      if (agentList.length > 0) {
        setSelectedAgent((prev) => prev || agentList[0].id);
      }
      setStats(statsData);
      setDncEntries(dncList);
      setCallbacks(cbList);
      setFetchError(statsData._warning || null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to sync dashboard data.";
      setFetchError(msg);
    } finally {
      setDncLoading(false);
    }
  }, []);

  const fetchDncOnly = useCallback(async () => {
    setDncLoading(true);
    try {
      const list = await apiClient.listDnc();
      setDncEntries(list);
    } catch (err) {
      setFetchError(err instanceof Error ? err.message : "Failed to load DNC list.");
    } finally {
      setDncLoading(false);
    }
  }, []);

  const syncAll = useCallback(() => {
    void checkHealth();
    void fetchProtectedData();
  }, [checkHealth, fetchProtectedData]);

  useEffect(() => {
    apiClient.setOnUnauthorized(() => {
      handleLogout();
    });

    const restoreSession = async () => {
      if (typeof window !== "undefined") {
        const stored = window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
        if (stored) {
          apiClient.setToken(stored);
          try {
            const me = await apiClient.getMe();
            setUser({
              user_id: me.user_id,
              username: me.username,
              role: (me.role as UserRole) || "viewer",
              tenant_id: me.tenant_id,
              auth_method: me.auth_method,
            });
          } catch {
            handleLogout();
          }
        }
      }
      await Promise.all([checkHealth(), fetchProtectedData()]);
    };

    void restoreSession();
    const statsTimer = setInterval(() => void fetchProtectedData(), 15_000);
    const healthTimer = setInterval(() => void checkHealth(), 30_000);
    return () => {
      clearInterval(statsTimer);
      clearInterval(healthTimer);
    };
  }, [checkHealth, fetchProtectedData, handleLogout]);

  const handleLogin = async (credentials: LoginRequest) => {
    const res = await apiClient.login(credentials);
    apiClient.setToken(res.access_token);
    if (typeof window !== "undefined") {
      window.sessionStorage.setItem(TOKEN_STORAGE_KEY, res.access_token);
    }
    setUser({
      user_id: res.user_id,
      username: res.username,
      role: (res.role as UserRole) || "viewer",
      tenant_id: res.tenant_id,
      auth_method: "jwt",
    });
    setFetchError(null);
    await fetchProtectedData();
  };

  const handleInitiateCall = async (payload: InitiateCallRequest) => {
    const res = await apiClient.initiateCall(payload);
    setTimeout(() => void fetchProtectedData(), 1_500);
    return res;
  };

  const handleAddDnc = async (payload: { phone_number: string; reason: string }) => {
    await apiClient.addDnc(payload);
    await fetchDncOnly();
  };

  const handleWarmTransfer = async (call: CallRecord) => {
    const res = await apiClient.warmTransferCall(call.call_sid || call.id);
    await fetchProtectedData();
    return `Warm transfer (${res.transfer_status}) for ${call.phone}${
      res.escalated_to ? ` to ${res.escalated_to}` : ""
    }.`;
  };

  const handleBookCallback = async (call: CallRecord, slotIso: string, notes: string) => {
    await apiClient.bookCallback(call.call_sid || call.id, {
      slot_iso: slotIso,
      phone_number: call.phone,
      notes,
    });
    await fetchProtectedData();
  };

  const handleCreateAgent = async (payload: AgentCreate) => {
    await apiClient.createAgent(payload);
    await fetchProtectedData();
  };

  const handleUpdateAgent = async (agentId: string, payload: AgentUpdate) => {
    await apiClient.updateAgent(agentId, payload);
    await fetchProtectedData();
  };

  const handleDeactivateAgent = async (agentId: string) => {
    await apiClient.deactivateAgent(agentId);
    await fetchProtectedData();
  };

  const handleRunSimulator = async (payload: {
    calls: number;
    concurrency: number;
    seed: number;
  }) => {
    const result = await apiClient.runSimulator(payload);
    await fetchProtectedData();
    return result;
  };

  const isNonProduction = (healthInfo?.env ?? "").toLowerCase() !== "production";

  return (
    <div className="min-h-screen selection:bg-indigo-500/30">
      <div className="bg-aurora" aria-hidden="true">
        <div className="aurora-blur -left-20 -top-20 bg-indigo-500/10" />
        <div className="aurora-blur -right-40 top-1/2 bg-purple-500/5" />
      </div>

      <header className="fixed top-0 z-50 flex h-16 w-full items-center justify-between border-b border-white/10 bg-black/60 px-4 backdrop-blur-md sm:px-6">
        <div className="flex items-center gap-3">
          <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 shadow-lg shadow-indigo-500/20">
            <Mic className="h-5 w-5 text-white" aria-hidden="true" />
          </div>
          <div>
            <h1 className="text-base font-bold leading-none tracking-tight text-white sm:text-lg">
              AI Calling Agent
            </h1>
            <p className="mt-1 text-xs font-semibold uppercase tracking-widest text-indigo-300">
              Bilingual Voice Ops
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 sm:gap-3">
          <div className="hidden items-center gap-3 glass-pill md:flex">
            <div className="flex items-center gap-1.5 border-r border-white/10 pr-3">
              <span
                className={cn(
                  "h-2 w-2 rounded-full",
                  healthStatus === "ok" ? "bg-emerald-400" : "bg-rose-400"
                )}
              />
              <span
                className={cn(
                  "text-xs font-bold uppercase",
                  healthStatus === "ok" ? "text-emerald-300" : "text-rose-300"
                )}
              >
                {healthStatus === "checking" ? "Syncing" : healthStatus === "ok" ? "API Ready" : "API Offline"}
              </span>
            </div>
            <span className="flex items-center gap-1 text-xs font-semibold uppercase text-zinc-300">
              {healthInfo?.llm_provider || "offline"}
              <ShieldCheck
                className={cn(
                  "h-3.5 w-3.5",
                  healthInfo?.groq_configured ? "text-emerald-400" : "text-zinc-300"
                )}
                aria-hidden="true"
              />
            </span>
            <span className="flex items-center gap-1 text-xs font-semibold uppercase text-zinc-300">
              {healthInfo?.tts_provider || "edge"} TTS
            </span>
          </div>

          <AuthBar
            user={user}
            onOpenLogin={() => setLoginOpen(true)}
            onLogout={handleLogout}
          />

          <button
            type="button"
            onClick={syncAll}
            aria-label="Sync dashboard data"
            className="cursor-pointer rounded-lg border border-white/10 bg-white/5 p-2 text-zinc-200 transition-colors hover:bg-white/10 hover:text-white"
          >
            <RefreshCcw
              className={cn(
                "h-4 w-4",
                healthStatus === "checking" && !prefersReducedMotion && "animate-spin"
              )}
              aria-hidden="true"
            />
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-8 px-4 pb-16 pt-24 sm:px-6">
        {fetchError && (
          <div
            role="alert"
            className="flex items-start justify-between gap-3 rounded-xl border border-amber-400/30 bg-amber-500/10 p-4 text-sm text-amber-100"
          >
            <div className="flex items-start gap-3">
              <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-amber-300" aria-hidden="true" />
              <span>{fetchError}</span>
            </div>
            {!user && (
              <button
                type="button"
                onClick={() => setLoginOpen(true)}
                className="shrink-0 cursor-pointer rounded-lg border border-amber-300/30 bg-amber-500/20 px-3 py-1 text-xs font-semibold text-amber-100 hover:bg-amber-500/30"
              >
                Sign In
              </button>
            )}
          </div>
        )}

        <section
          aria-label="Key telemetry summary"
          className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4"
        >
          <StatCard
            icon={Phone}
            label="Calls Today"
            value={stats?.total_calls_today ?? "—"}
            sublabel="Daily outbound volume"
          />
          <StatCard
            icon={Activity}
            label="Active Now"
            value={stats?.active_calls ?? 0}
            sublabel="Active sessions"
            active={(stats?.active_calls ?? 0) > 0}
          />
          <StatCard
            icon={Clock}
            label="Avg Duration"
            value={stats ? formatDuration(stats.avg_duration_seconds) : "—"}
            sublabel="Per completed call"
          />
          <StatCard
            icon={Users}
            label="Intent FP Rate"
            value={
              stats?.intent_false_positive_rate_percent != null
                ? `${stats.intent_false_positive_rate_percent}%`
                : "—"
            }
            sublabel="Estimated misclassification"
          />
        </section>

        <TabBar tabs={TABS} activeTab={activeTab} onSelect={setActiveTab} />

        <motion.section
          key={activeTab}
          id={`panel-${activeTab}`}
          role="tabpanel"
          aria-labelledby={`tab-${activeTab}`}
          tabIndex={0}
          initial={prefersReducedMotion ? false : { opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: prefersReducedMotion ? 0 : 0.2 }}
          className="min-h-[460px] outline-none"
        >
          {activeTab === "dial" && (
            <DialAndDncPanel
              key={user ? `${user.tenant_id}:${user.user_id}:${user.auth_method}` : "signed-out"}
              agents={agents}
              selectedAgent={selectedAgent}
              onSelectAgent={setSelectedAgent}
              user={user}
              activeCallsCount={stats?.active_calls ?? 0}
              dncEntries={dncEntries}
              dncLoading={dncLoading}
              onInitiateCall={handleInitiateCall}
              onAddDnc={handleAddDnc}
              onApproveContactPermission={(receipt) => apiClient.approveContactPermission(receipt)}
              onGetContactPermissionStatus={(phone) => apiClient.getContactPermissionStatus(phone)}
              onGetContactPermissionAudit={(id) => apiClient.getContactPermissionAudit(id)}
              onRevokeContactPermission={(id, ref) => apiClient.revokeContactPermission(id, ref)}
              onRefreshDnc={() => void fetchDncOnly()}
            />
          )}

          {activeTab === "calls" && (
            <CallsTable
              calls={stats?.recent_calls ?? []}
              callbacks={callbacks}
              user={user}
              onRefresh={() => void fetchProtectedData()}
              onWarmTransfer={handleWarmTransfer}
              onBookCallback={handleBookCallback}
              loadTurns={async (callId) => {
                const res = await apiClient.getCallTurns(callId);
                return res.turns;
              }}
            />
          )}

          {activeTab === "analytics" && <AnalyticsPanel stats={stats} />}

          {activeTab === "agents" && (
            <AgentsPanel
              agents={agents}
              user={user}
              onSelectForCall={(agentId) => {
                setSelectedAgent(agentId);
                setActiveTab("dial");
              }}
              onCreateAgent={handleCreateAgent}
              onUpdateAgent={handleUpdateAgent}
              onDeactivateAgent={handleDeactivateAgent}
            />
          )}

          {activeTab === "system" && (
            <SimulatorAndSystemPanel
              healthInfo={healthInfo}
              readyzInfo={readyzInfo}
              stats={stats}
              user={user}
              onRunDiagnostics={() => apiClient.runDiagnostics(healthInfo?.env)}
              onRunSimulator={handleRunSimulator}
            />
          )}
        </motion.section>
      </main>

      <footer className="flex h-20 items-center justify-center border-t border-white/10 px-4">
        <p className="text-center text-xs font-semibold uppercase tracking-[0.25em] text-zinc-300">
          AI Calling Agent · Twilio / Offline Simulator · Edge TTS · Docker
        </p>
      </footer>

      {healthStatus === "error" && (
        <div
          role="alert"
          className="fixed bottom-6 left-1/2 z-[90] flex -translate-x-1/2 items-center gap-4 rounded-xl bg-rose-700 px-6 py-4 text-white shadow-2xl"
        >
          <AlertCircle className="h-6 w-6 shrink-0" aria-hidden="true" />
          <div>
            <p className="text-sm font-bold">Backend offline</p>
            <p className="text-xs text-rose-100">
              Check {DEFAULT_API_BASE_URL} or Docker service status.
            </p>
          </div>
          <button
            type="button"
            onClick={syncAll}
            className="ml-2 cursor-pointer rounded-lg border border-white/20 px-3 py-1 text-xs font-bold uppercase hover:bg-white/20"
          >
            Retry
          </button>
        </div>
      )}

      <LoginModal
        open={loginOpen}
        isNonProduction={isNonProduction}
        onClose={() => setLoginOpen(false)}
        onSubmit={handleLogin}
      />
    </div>
  );
}
