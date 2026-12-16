"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getPortsTrends } from "@/lib/api";
import type { PortTrendPoint, PortTrendsResponse } from "@/lib/types";

const LineChart = dynamic(() => import("recharts").then((m) => m.LineChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

type MetricKey = Exclude<keyof PortTrendPoint, "date" | "port_id">;

const METRICS: { key: MetricKey; label: string; unit: string; decimals: number }[] = [
  { key: "avg_wait_hours", label: "Avg wait time", unit: "h", decimals: 1 },
  { key: "median_wait_hours", label: "Median wait time", unit: "h", decimals: 1 },
  { key: "anchored_waiting_count", label: "Waiting queue (tankers)", unit: "", decimals: 0 },
  { key: "berthed_count", label: "Berthed tankers", unit: "", decimals: 0 },
  { key: "total_count", label: "Total tankers", unit: "", decimals: 0 },
  { key: "utilization_pct", label: "Fullness (% of peak)", unit: "%", decimals: 0 },
];

const RANGES = [30, 90, 180];
const DEFAULT_TOP_N = 5;
const PALETTE = [
  "#f97316", "#38bdf8", "#a855f7", "#22c55e", "#facc15",
  "#f43f5e", "#14b8a6", "#818cf8", "#fb7185", "#84cc16",
  "#06b6d4", "#e879f9", "#fbbf24", "#60a5fa", "#34d399",
];

const btn = (active: boolean, color = "#22d3ee"): React.CSSProperties => ({
  padding: "4px 10px",
  fontSize: 11,
  fontWeight: 600,
  borderRadius: 6,
  cursor: "pointer",
  border: `1px solid ${active ? color : "var(--border)"}`,
  background: active ? "rgba(34, 211, 238, 0.12)" : "transparent",
  color: active ? color : "var(--text-muted)",
});

interface Props {
  onSelectPortId?: (portId: number) => void;
}

export default function PortTrendChart({ onSelectPortId }: Props) {
  const [mounted, setMounted] = useState(false);
  const [days, setDays] = useState(30);
  const [metric, setMetric] = useState<MetricKey>("avg_wait_hours");
  const [data, setData] = useState<PortTrendsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<number> | null>(null); // null = not yet initialised
  const [filter, setFilter] = useState("");

  useEffect(() => setMounted(true), []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getPortsTrends(days)
      .then((r) => !cancelled && setData(r))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "Failed to load"))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [days]);

  // Ports ranked by average waiting queue over the window; also gives stable colours.
  const rankedPorts = useMemo(() => {
    if (!data) return [];
    const sums = new Map<number, { s: number; n: number }>();
    for (const r of data.series) {
      const a = sums.get(r.port_id) ?? { s: 0, n: 0 };
      a.s += r.anchored_waiting_count;
      a.n += 1;
      sums.set(r.port_id, a);
    }
    const avg = (id: number) => {
      const a = sums.get(id);
      return a && a.n ? a.s / a.n : 0;
    };
    return [...data.ports]
      .sort((a, b) => avg(b.port_id) - avg(a.port_id) || a.name.localeCompare(b.name))
      .map((p, i) => ({ ...p, color: PALETTE[i % PALETTE.length] }));
  }, [data]);

  // Default selection: top 5 once data first arrives.
  useEffect(() => {
    if (selected === null && rankedPorts.length > 0) {
      setSelected(new Set(rankedPorts.slice(0, DEFAULT_TOP_N).map((p) => p.port_id)));
    }
  }, [rankedPorts, selected]);

  const sel = selected ?? new Set<number>();
  const meta = METRICS.find((m) => m.key === metric)!;

  const chartData = useMemo(() => {
    if (!data) return [];
    const byDate = new Map<string, Record<string, number | string | null>>();
    for (const r of data.series) {
      if (!sel.has(r.port_id)) continue;
      const row = byDate.get(r.date) ?? { date: r.date };
      row[`p${r.port_id}`] = r[metric] as number | null;
      byDate.set(r.date, row);
    }
    return [...byDate.values()].sort((a, b) => String(a.date).localeCompare(String(b.date)));
  }, [data, sel, metric]);

  const toggle = (id: number) => {
    const next = new Set(sel);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  const q = filter.trim().toLowerCase();
  const visibleChips = rankedPorts.filter(
    (p) => sel.has(p.port_id) || !q || p.name.toLowerCase().includes(q) || (p.country ?? "").toLowerCase().includes(q),
  );
  // Earliest day with any data vs. the requested window: tell the user when history is shorter than the range.
  const firstDate = data?.series.length ? data.series.reduce((m, r) => (r.date < m ? r.date : m), data.series[0].date) : null;
  const availableDays = firstDate ? Math.round((Date.now() - new Date(`${firstDate}T00:00:00Z`).getTime()) / 86_400_000) + 1 : 0;
  const historyShort = firstDate !== null && availableDays < days - 1;
  const fmt = (v: number) => `${v.toFixed(meta.decimals)}${meta.unit}`;

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="port-trend-chart">
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 12 }}>
        <div>
          <h3 style={{ margin: 0 }}>📈 Port Trends Over Time</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            One line per port · pick a metric and toggle ports on/off · default: top {DEFAULT_TOP_N} by waiting queue
          </span>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select
            aria-label="Metric"
            value={metric}
            onChange={(e) => setMetric(e.target.value as MetricKey)}
            style={{
              padding: "5px 8px",
              fontSize: 12,
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
              border: "1px solid var(--border)",
              borderRadius: 6,
            }}
          >
            {METRICS.map((m) => (
              <option key={m.key} value={m.key}>
                {m.label}
              </option>
            ))}
          </select>
          {RANGES.map((d) => (
            <button key={d} type="button" onClick={() => setDays(d)} style={btn(days === d)}>
              {d}d
            </button>
          ))}
        </div>
      </div>

      <div className="panel-body">
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center", marginBottom: 10 }}>
          <button type="button" style={btn(false)} onClick={() => setSelected(new Set(rankedPorts.slice(0, DEFAULT_TOP_N).map((p) => p.port_id)))}>
            Top {DEFAULT_TOP_N}
          </button>
          <button type="button" style={btn(false)} onClick={() => setSelected(new Set(rankedPorts.map((p) => p.port_id)))}>
            All
          </button>
          <button type="button" style={btn(false)} onClick={() => setSelected(new Set())}>
            None
          </button>
          <input
            type="search"
            placeholder="Find port…"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            style={{
              padding: "4px 8px",
              fontSize: 11,
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
              border: "1px solid var(--border)",
              borderRadius: 6,
              width: 130,
            }}
          />
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
            {sel.size} of {rankedPorts.length} selected
          </span>
        </div>

        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", maxHeight: 96, overflowY: "auto", marginBottom: 12 }}>
          {visibleChips.map((p) => {
            const on = sel.has(p.port_id);
            return (
              <button
                key={p.port_id}
                type="button"
                aria-pressed={on}
                onClick={() => toggle(p.port_id)}
                onDoubleClick={() => onSelectPortId?.(p.port_id)}
                title="Click to show/hide · double-click to open port details"
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "3px 9px",
                  fontSize: 11,
                  borderRadius: 999,
                  cursor: "pointer",
                  border: `1px solid ${on ? p.color : "var(--border)"}`,
                  background: on ? `${p.color}22` : "transparent",
                  color: on ? "var(--text-primary)" : "var(--text-muted)",
                  opacity: on ? 1 : 0.7,
                }}
              >
                <span style={{ width: 8, height: 8, borderRadius: "50%", background: on ? p.color : "transparent", border: `1px solid ${p.color}` }} />
                {p.name}
              </button>
            );
          })}
        </div>

        {historyShort && (
          <div style={{ fontSize: 11, color: "#fbbf24", marginBottom: 8 }} data-testid="port-trend-history-note">
            ℹ Daily port history only goes back to {firstDate} ({availableDays} days) — the {days}d range shows everything available.
          </div>
        )}

        {loading && !data ? (
          <div style={{ padding: 40, textAlign: "center" }}>
            <div className="loading-spinner" />
          </div>
        ) : error ? (
          <div style={{ padding: 32, textAlign: "center", color: "#f87171", fontSize: 12 }}>{error}</div>
        ) : sel.size === 0 ? (
          <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
            Select at least one port to draw its trend.
          </div>
        ) : chartData.length === 0 ? (
          <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
            No daily history yet for the selected ports.
          </div>
        ) : (
          mounted && (
            <ResponsiveContainer width="100%" height={340}>
              <LineChart data={chartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} minTickGap={24} />
                <YAxis
                  tick={{ fill: "#94a3b8", fontSize: 11 }}
                  allowDecimals={meta.decimals > 0}
                  unit={meta.unit}
                  domain={metric === "utilization_pct" ? [0, 100] : [0, "auto"]}
                />
                <RechartsTooltip
                  contentStyle={{
                    background: "rgba(15, 23, 42, 0.96)",
                    border: "1px solid var(--border)",
                    borderRadius: 8,
                    fontSize: 12,
                  }}
                  formatter={(v: unknown) => (typeof v === "number" ? fmt(v) : "—")}
                />
                {rankedPorts
                  .filter((p) => sel.has(p.port_id))
                  .map((p) => (
                    <Line
                      key={p.port_id}
                      type="monotone"
                      dataKey={`p${p.port_id}`}
                      name={p.name}
                      stroke={p.color}
                      strokeWidth={2}
                      dot={chartData.length <= 45 ? { r: 2.5 } : false}
                      activeDot={{ r: 5 }}
                      connectNulls
                      isAnimationActive={false}
                    />
                  ))}
              </LineChart>
            </ResponsiveContainer>
          )
        )}
      </div>
    </div>
  );
}
