"use client";

import { useState } from "react";
import { Cpu, Database, Loader2, Phone, Play, Radio, ShieldCheck } from "lucide-react";
import { DEFAULT_WS_BASE_URL } from "@/lib/api";
import type {
  AuthUser,
  DashboardStats,
  HealthInfo,
  ReadyzInfo,
  SimulatorResult,
} from "@/lib/types";
import { hasRole } from "@/lib/types";
import { cn } from "@/lib/utils";

interface SimulatorAndSystemPanelProps {
  healthInfo: HealthInfo | null;
  readyzInfo: ReadyzInfo | null;
  stats?: DashboardStats | null;
  wsUrl?: string;
  user: AuthUser | null;
  onRunDiagnostics: () => Promise<Record<string, unknown>>;
  onRunSimulator: (payload: {
    calls: number;
    concurrency: number;
    seed: number;
  }) => Promise<SimulatorResult>;
}

export function SimulatorAndSystemPanel({
  healthInfo,
  readyzInfo,
  stats = null,
  wsUrl,
  user,
  onRunDiagnostics,
  onRunSimulator,
}: SimulatorAndSystemPanelProps) {
  const [diagLoading, setDiagLoading] = useState(false);
  const [diagResults, setDiagResults] = useState<Record<string, unknown> | null>(null);

  const [simCalls, setSimCalls] = useState(5);
  const [simConcurrency, setSimConcurrency] = useState(2);
  const [simSeed, setSimSeed] = useState(42);
  const [simRunning, setSimRunning] = useState(false);
  const [simResult, setSimResult] = useState<SimulatorResult | null>(null);
  const [simError, setSimError] = useState<string | null>(null);

  const canOperate = hasRole(user, "operator");
  const isProd = (healthInfo?.env ?? "").toLowerCase() === "production";
  const ttsLabel = healthInfo?.tts_provider
    ? `${healthInfo.tts_provider.toUpperCase()} TTS`
    : "Edge TTS";
  const wsStreamEndpoint = `${(wsUrl ?? DEFAULT_WS_BASE_URL).replace(/\/+$/, "")}/api/v1/ws/twilio`;
  const activeCalls = stats?.active_calls ?? 0;
  const liveLatency = stats?.latency;

  const handleDiagnostics = async () => {
    setDiagLoading(true);
    setDiagResults(null);
    try {
      const res = await onRunDiagnostics();
      setDiagResults(res);
    } catch (err) {
      setDiagResults({
        error: err instanceof Error ? err.message : "Diagnostics failed",
      });
    } finally {
      setDiagLoading(false);
    }
  };

  const handleSimulator = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canOperate) {
      setSimError("Operator or admin role required to trigger simulator runs.");
      return;
    }
    setSimRunning(true);
    setSimError(null);
    try {
      const res = await onRunSimulator({
        calls: simCalls,
        concurrency: simConcurrency,
        seed: simSeed,
      });
      setSimResult(res);
    } catch (err) {
      setSimError(err instanceof Error ? err.message : "Simulator run failed.");
    } finally {
      setSimRunning(false);
    }
  };

  const providers = [
    { name: "LLM Provider", label: healthInfo?.llm_provider || "offline", ok: Boolean(healthInfo) },
    { name: "STT Provider", label: healthInfo?.stt_provider || "offline", ok: Boolean(healthInfo) },
    { name: "TTS Engine", label: healthInfo?.tts_provider || "edge", ok: Boolean(healthInfo) },
    {
      name: "Twilio Telephony",
      label: healthInfo?.twilio_configured ? "live" : "offline simulator",
      ok: Boolean(healthInfo?.twilio_configured),
    },
    {
      name: "Database & CRM",
      label: healthInfo?.db_crm_ready ? "ready" : healthInfo?.db_connected ? "partial" : "disabled",
      ok: Boolean(healthInfo?.db_crm_ready),
    },
  ];

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
      <div className="space-y-6 lg:col-span-2">
        <section aria-labelledby="sim-heading" className="glass-panel space-y-5 p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 id="sim-heading" className="text-lg font-bold text-white">
                Offline Synthetic Audio WebSocket Simulator
              </h3>
              <p className="text-xs text-zinc-300">
                Drives real 8 kHz G.711 μ-law WebSocket frames against{" "}
                <code className="font-mono">/api/v1/ws/twilio</code> without paid keys.
              </p>
            </div>
          </div>

          <form onSubmit={handleSimulator} className="grid grid-cols-1 gap-4 sm:grid-cols-4">
            <div>
              <label htmlFor="sim-calls" className="mb-1 block text-xs font-semibold text-zinc-300">
                Calls (1–50)
              </label>
              <input
                id="sim-calls"
                type="number"
                min={1}
                max={50}
                value={simCalls}
                onChange={(e) => setSimCalls(Number(e.target.value) || 5)}
                className="glass-input py-2 text-sm"
              />
            </div>
            <div>
              <label
                htmlFor="sim-concurrency"
                className="mb-1 block text-xs font-semibold text-zinc-300"
              >
                Concurrency (1–10)
              </label>
              <input
                id="sim-concurrency"
                type="number"
                min={1}
                max={10}
                value={simConcurrency}
                onChange={(e) => setSimConcurrency(Number(e.target.value) || 2)}
                className="glass-input py-2 text-sm"
              />
            </div>
            <div>
              <label htmlFor="sim-seed" className="mb-1 block text-xs font-semibold text-zinc-300">
                Seed
              </label>
              <input
                id="sim-seed"
                type="number"
                value={simSeed}
                onChange={(e) => setSimSeed(Number(e.target.value) || 42)}
                className="glass-input py-2 text-sm"
              />
            </div>
            <div className="flex items-end">
              <button
                type="submit"
                disabled={!canOperate || simRunning}
                className="btn-primary w-full py-2.5 text-xs"
              >
                {simRunning ? (
                  <>
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                    <span>Running…</span>
                  </>
                ) : (
                  <>
                    <Play className="h-4 w-4" aria-hidden="true" />
                    <span>Run Simulator</span>
                  </>
                )}
              </button>
            </div>
          </form>

          {simError && (
            <p role="alert" className="text-xs font-medium text-rose-300">
              {simError}
            </p>
          )}

          {simResult && (
            <div className="space-y-3 border-t border-white/10 pt-4">
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                  <p className="text-xs text-zinc-300">Task Completion</p>
                  <p className="mt-1 font-mono text-lg font-bold text-emerald-300">
                    {Math.round(simResult.task_completion_rate * 100)}%
                  </p>
                  <p className="text-xs text-zinc-300">
                    {simResult.completed_calls}/{simResult.total_calls} calls
                  </p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                  <p className="text-xs text-zinc-300">Barge-in Stop P50</p>
                  <p className="mt-1 font-mono text-lg font-bold text-indigo-200">
                    {simResult.p50_barge_in_stop_ms}ms
                  </p>
                  <p className="text-xs text-zinc-300">Events: {simResult.barge_in_count}</p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                  <p className="text-xs text-zinc-300">Barge-in Stop P95</p>
                  <p className="mt-1 font-mono text-lg font-bold text-indigo-200">
                    {simResult.p95_barge_in_stop_ms}ms
                  </p>
                  <p className="text-xs text-zinc-300">Target &le; 300ms</p>
                </div>
                <div className="rounded-xl border border-white/10 bg-white/5 p-3">
                  <p className="text-xs text-zinc-300">Turn Latency P95</p>
                  <p className="mt-1 font-mono text-lg font-bold text-white">
                    {simResult.p95_total_ms}ms
                  </p>
                  <p className="text-xs text-zinc-300">Wall: {simResult.wall_time_seconds}s</p>
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-white/10 bg-white/5 px-3 py-2 font-mono text-xs text-zinc-200">
                <span>STT avg: {simResult.avg_stt_ms}ms</span>
                <span>LLM avg: {simResult.avg_llm_ms}ms</span>
                <span>TTS avg: {simResult.avg_tts_ms}ms</span>
                <span>Playback avg: {simResult.avg_playback_ms}ms</span>
                <span>Total P50: {simResult.p50_total_ms}ms</span>
              </div>
              {simResult.errors.length > 0 && (
                <p role="alert" className="text-xs text-rose-300">
                  Simulator warnings: {simResult.errors.join("; ")}
                </p>
              )}
            </div>
          )}
        </section>

        <section aria-labelledby="diag-heading" className="glass-panel space-y-5 p-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h3 id="diag-heading" className="text-lg font-bold text-white">
                System Health &amp; Readiness Diagnostics
              </h3>
              <p className="text-xs text-zinc-300">
                Probes <code className="font-mono">/health</code>,{" "}
                <code className="font-mono">/healthz</code>,{" "}
                <code className="font-mono">/readyz</code>
                {isProd ? " (debug probes disabled in production)" : " and non-prod debug probes"}.
              </p>
            </div>
            <button
              type="button"
              onClick={handleDiagnostics}
              disabled={diagLoading}
              className="btn-primary text-xs"
            >
              {diagLoading ? "Scanning…" : "Run Full Scan"}
            </button>
          </div>

          <div className="space-y-3">
            <div className="flex items-start gap-4 rounded-xl border border-indigo-400/20 bg-indigo-500/10 p-4">
              <Cpu className="mt-1 h-5 w-5 text-indigo-300" aria-hidden="true" />
              <div className="space-y-1">
                <p className="text-sm font-bold text-white">Groq LLM &amp; STT</p>
                <p className="text-xs text-zinc-200">
                  {healthInfo?.groq_configured
                    ? "API key configured. Live Groq inference ready."
                    : "Offline Simulator mode active (no GROQ_API_KEY configured)."}
                </p>
              </div>
              <span
                className={cn(
                  "ml-auto text-xs font-bold uppercase",
                  healthInfo?.groq_configured ? "text-emerald-300" : "text-amber-300"
                )}
              >
                {healthInfo?.groq_configured ? "Live" : "Offline Sim"}
              </span>
            </div>

            <div className="flex items-start gap-4 rounded-xl border border-amber-400/20 bg-amber-500/10 p-4">
              <Database className="mt-1 h-5 w-5 text-amber-300" aria-hidden="true" />
              <div className="space-y-1">
                <p className="text-sm font-bold text-white">Readiness &amp; Circuit Breakers</p>
                <p className="text-xs text-zinc-200">
                  Readiness: {readyzInfo?.status || "unknown"} · DB:{" "}
                  {readyzInfo?.checks?.database_ok === false ? "degraded" : "ok"} · LLM breaker:{" "}
                  {readyzInfo?.checks?.llm_circuit_breaker || "closed"} · STT breaker:{" "}
                  {readyzInfo?.checks?.stt_circuit_breaker || "closed"}
                </p>
              </div>
              <span
                className={cn(
                  "ml-auto text-xs font-bold uppercase",
                  readyzInfo?.status === "ready" ? "text-emerald-300" : "text-amber-300"
                )}
              >
                {readyzInfo?.status === "ready" ? "Ready" : "Check"}
              </span>
            </div>

            <div className="flex items-start gap-4 rounded-xl border border-emerald-400/20 bg-emerald-500/10 p-4">
              <Radio className="mt-1 h-5 w-5 text-emerald-300" aria-hidden="true" />
              <div className="min-w-0 flex-1 space-y-1">
                <p className="text-sm font-bold text-white">WebSocket &amp; Live Telemetry</p>
                <p className="truncate font-mono text-xs text-zinc-200">{wsStreamEndpoint}</p>
                <p className="text-xs text-zinc-200">
                  Active streams: {activeCalls} · Latency samples: {liveLatency?.sample_count ?? 0}
                  {liveLatency && liveLatency.sample_count > 0
                    ? ` · P50 ${Math.round(liveLatency.p50_total_ms ?? 0)}ms / P95 ${Math.round(
                        liveLatency.p95_total_ms
                      )}ms (STT ${Math.round(liveLatency.avg_stt_ms)}ms · LLM ${Math.round(
                        liveLatency.avg_llm_ms
                      )}ms · TTS ${Math.round(liveLatency.avg_tts_ms)}ms)`
                    : " · Polling every 15s"}
                </p>
              </div>
              <span
                className={cn(
                  "ml-auto shrink-0 text-xs font-bold uppercase",
                  activeCalls > 0
                    ? "text-emerald-300"
                    : healthInfo?.status === "ok"
                      ? "text-indigo-200"
                      : "text-zinc-300"
                )}
              >
                {activeCalls > 0 ? "Streaming" : healthInfo?.status === "ok" ? "Standby" : "Offline"}
              </span>
            </div>
          </div>

          {diagResults && (
            <pre className="max-h-80 overflow-auto rounded-xl border border-white/10 bg-black/50 p-4 font-mono text-xs text-indigo-200">
              {JSON.stringify(diagResults, null, 2)}
            </pre>
          )}
        </section>
      </div>

      <aside className="space-y-5">
        <h3 className="px-1 text-xs font-bold uppercase tracking-widest text-zinc-300">
          Provider &amp; Runtime Status
        </h3>
        <div className="space-y-3">
          {providers.map((provider) => (
            <div
              key={provider.name}
              className="glass-panel flex items-center justify-between p-4 text-xs"
            >
              <div>
                <p className="font-bold uppercase text-white">{provider.name}</p>
                <p className="mt-0.5 font-mono text-zinc-300">{provider.label}</p>
              </div>
              <span
                className={cn(
                  "inline-flex items-center gap-1 font-bold uppercase",
                  provider.ok ? "text-emerald-300" : "text-amber-300"
                )}
              >
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
                {provider.ok ? "Active" : "Offline"}
              </span>
            </div>
          ))}
        </div>

        <div className="relative overflow-hidden rounded-2xl bg-indigo-600 p-6">
          <div className="relative z-10 space-y-3">
            <h4 className="font-bold leading-tight text-white">
              4-Layer Bilingual Voice Architecture
            </h4>
            <p className="text-xs text-indigo-100">
              Twilio / Offline Simulator · Groq / Offline LLM · {ttsLabel} · Docker Compose
            </p>
          </div>
          <Phone
            className="pointer-events-none absolute -bottom-6 -right-6 h-32 w-32 -rotate-12 text-indigo-400/30"
            aria-hidden="true"
          />
        </div>
      </aside>
    </div>
  );
}
