"use client";

import { useState } from "react";
import { Cpu, Database, Loader2, Phone, Play, ShieldCheck } from "lucide-react";
import type { AuthUser, HealthInfo, ReadyzInfo, SimulatorResult } from "@/lib/types";
import { hasRole } from "@/lib/types";
import { cn } from "@/lib/utils";

interface SimulatorAndSystemPanelProps {
  healthInfo: HealthInfo | null;
  readyzInfo: ReadyzInfo | null;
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
            <div className="grid grid-cols-2 gap-3 border-t border-white/10 pt-4 sm:grid-cols-4">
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
                  Readiness: {readyzInfo?.status || "unknown"} · LLM breaker:{" "}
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
