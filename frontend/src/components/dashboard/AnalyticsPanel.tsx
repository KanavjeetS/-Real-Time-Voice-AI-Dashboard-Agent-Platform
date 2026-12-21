"use client";

import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { DashboardStats } from "@/lib/types";
import { INTENT_COLORS } from "@/lib/types";

interface AnalyticsPanelProps {
  stats: DashboardStats | null;
}

const chartTooltipStyle = {
  backgroundColor: "#18181b",
  border: "1px solid rgba(255,255,255,0.15)",
  borderRadius: 8,
  fontSize: 12,
  color: "#f4f4f5",
};

export function AnalyticsPanel({ stats }: AnalyticsPanelProps) {
  const intentEntries = stats ? Object.entries(stats.intent_breakdown) : [];
  const totalIntentCount = intentEntries.reduce((acc, [, v]) => acc + v, 0);

  const intentChartData = intentEntries.map(([name, value]) => ({
    rawName: name,
    name: name.replace(/_/g, " "),
    value,
    pct: totalIntentCount > 0 ? Math.round((value / totalIntentCount) * 100) : 0,
    color: INTENT_COLORS[name] || "#a1a1aa",
  }));

  const latencyChartData =
    stats?.latency?.recent?.map((row, idx) => ({
      turn: `T${idx + 1}`,
      stt_ms: row.stt_ms ?? 0,
      llm_ms: row.llm_ms ?? 0,
      tts_ms: row.tts_ms ?? 0,
      playback_ms: row.playback_ms ?? 0,
      total_ms:
        row.total_ms ??
        (row.stt_ms ?? 0) + (row.llm_ms ?? 0) + (row.tts_ms ?? 0) + (row.playback_ms ?? 0),
    })) ?? [];

  const escalatedCount =
    stats?.recent_calls?.filter((c) => Boolean(c.transfer_status) || c.intent === "angry").length ??
    0;

  return (
    <div className="space-y-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="glass-panel p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Qualified Calls
          </p>
          <p className="mt-1 text-2xl font-bold text-white">
            {stats?.conversion_metrics?.qualified_calls ?? 0}
          </p>
          <p className="mt-1 text-xs text-zinc-300">Interested + High-Ticket</p>
        </div>
        <div className="glass-panel p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Conversion Rate
          </p>
          <p className="mt-1 text-2xl font-bold text-emerald-300">
            {stats?.conversion_metrics?.conversion_rate_percent ?? 0}%
          </p>
          <p className="mt-1 text-xs text-zinc-300">Of daily call volume</p>
        </div>
        <div className="glass-panel p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Escalations / Angry
          </p>
          <p className="mt-1 text-2xl font-bold text-amber-300">{escalatedCount}</p>
          <p className="mt-1 text-xs text-zinc-300">Warm transfer or angry intent</p>
        </div>
        <div className="glass-panel p-5">
          <p className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Turn Latency P50 / P95
          </p>
          <p className="mt-1 text-2xl font-bold text-indigo-200">
            {Math.round(stats?.latency?.p50_total_ms ?? 0)}ms /{" "}
            {Math.round(stats?.latency?.p95_total_ms ?? 0)}ms
          </p>
          <p className="mt-1 text-xs text-zinc-300">
            Samples: {stats?.latency?.sample_count ?? 0}
          </p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <section aria-labelledby="intent-heading" className="glass-panel space-y-5 p-6">
          <div>
            <h3 id="intent-heading" className="text-lg font-bold text-white">
              Intent Breakdown
            </h3>
            <p className="mt-1 text-xs uppercase tracking-widest text-zinc-300">
              AI classification distribution
            </p>
          </div>

          <div className="h-[240px] w-full">
            {intentChartData.length === 0 ? (
              <div className="flex h-full items-center justify-center text-sm text-zinc-300">
                No intent data yet
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={intentChartData}
                    innerRadius={56}
                    outerRadius={84}
                    paddingAngle={4}
                    dataKey="value"
                  >
                    {intentChartData.map((entry) => (
                      <Cell key={entry.rawName} fill={entry.color} />
                    ))}
                  </Pie>
                  <Tooltip contentStyle={chartTooltipStyle} />
                </PieChart>
              </ResponsiveContainer>
            )}
          </div>

          {intentChartData.length > 0 && (
            <div className="overflow-x-auto border-t border-white/10 pt-4">
              <table className="w-full text-left text-xs">
                <caption className="sr-only">Intent classification counts and percentages</caption>
                <thead className="text-zinc-300">
                  <tr>
                    <th className="py-1.5 font-semibold">Intent</th>
                    <th className="py-1.5 font-semibold">Count</th>
                    <th className="py-1.5 text-right font-semibold">Share</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-white/10 text-zinc-200">
                  {intentChartData.map((item) => (
                    <tr key={item.rawName}>
                      <td className="flex items-center gap-2 py-1.5 capitalize">
                        <span
                          className="inline-block h-2.5 w-2.5 rounded-full"
                          style={{ backgroundColor: item.color }}
                          aria-hidden="true"
                        />
                        {item.name}
                      </td>
                      <td className="py-1.5 font-mono">{item.value}</td>
                      <td className="py-1.5 text-right font-mono">{item.pct}%</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section aria-labelledby="latency-heading" className="glass-panel space-y-5 p-6">
          <div>
            <h3 id="latency-heading" className="text-lg font-bold text-white">
              Per-Turn Latency Breakdown
            </h3>
            <p className="mt-1 text-xs uppercase tracking-widest text-zinc-300">
              STT · LLM · TTS · Playback (ms)
            </p>
          </div>

          <div className="h-[240px] w-full">
            {latencyChartData.length === 0 ? (
              <div className="flex h-full items-center justify-center text-sm text-zinc-300">
                Latency samples appear after calls or simulator runs
              </div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={latencyChartData}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#ffffff18" />
                  <XAxis dataKey="turn" stroke="#d4d4d8" fontSize={12} />
                  <YAxis stroke="#d4d4d8" fontSize={12} />
                  <Tooltip contentStyle={chartTooltipStyle} />
                  <Bar dataKey="stt_ms" stackId="a" fill="#818cf8" name="STT (ms)" />
                  <Bar dataKey="llm_ms" stackId="a" fill="#6366f1" name="LLM (ms)" />
                  <Bar dataKey="tts_ms" stackId="a" fill="#34d399" name="TTS (ms)" />
                  <Bar
                    dataKey="playback_ms"
                    stackId="a"
                    fill="#f59e0b"
                    radius={[4, 4, 0, 0]}
                    name="Playback (ms)"
                  />
                </BarChart>
              </ResponsiveContainer>
            )}
          </div>

          {stats?.latency && (
            <div className="space-y-3 border-t border-white/10 pt-4">
              <div className="flex flex-wrap justify-between gap-2 text-xs font-semibold uppercase text-zinc-300">
                <span>Avg STT: {Math.round(stats.latency.avg_stt_ms)}ms</span>
                <span>Avg LLM: {Math.round(stats.latency.avg_llm_ms)}ms</span>
                <span>Avg TTS: {Math.round(stats.latency.avg_tts_ms)}ms</span>
                <span>Avg Playback: {Math.round(stats.latency.avg_playback_ms ?? 0)}ms</span>
              </div>
              {latencyChartData.length > 0 && (
                <div className="max-h-40 overflow-y-auto">
                  <table className="w-full text-left text-xs">
                    <caption className="sr-only">Per-turn latency samples in milliseconds</caption>
                    <thead className="text-zinc-300">
                      <tr>
                        <th className="py-1 font-semibold">Turn</th>
                        <th className="py-1 font-semibold">STT</th>
                        <th className="py-1 font-semibold">LLM</th>
                        <th className="py-1 font-semibold">TTS</th>
                        <th className="py-1 font-semibold">Playback</th>
                        <th className="py-1 text-right font-semibold">Total</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/10 font-mono text-zinc-200">
                      {latencyChartData.map((row) => (
                        <tr key={row.turn}>
                          <td className="py-1">{row.turn}</td>
                          <td className="py-1">{row.stt_ms}ms</td>
                          <td className="py-1">{row.llm_ms}ms</td>
                          <td className="py-1">{row.tts_ms}ms</td>
                          <td className="py-1">{row.playback_ms}ms</td>
                          <td className="py-1 text-right">{row.total_ms}ms</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
