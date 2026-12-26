"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getPortsTrends } from "@/lib/api";
import type { CoverageStatus, DataCoverageDay, PortTrendPoint, PortTrendsResponse } from "@/lib/types";

const LineChart = dynamic(() => import("recharts").then((m) => m.LineChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ReferenceArea = dynamic(() => import("recharts").then((m) => m.ReferenceArea), { ssr: false });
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

const RANGES: { days: number; label: string }[] = [
  { days: 30, label: "30d" },
  { days: 90, label: "90d" },
  { days: 180, label: "180d" },
  { days: 400, label: "All" },
];
const DAY_MS = 86_400_000;
const dayMs = (d: string) => Date.parse(`${d}T00:00:00Z`);
const isoDay = (ms: number) => new Date(ms).toISOString().slice(0, 10);
const COVERAGE_STYLE: Record<Exclude<CoverageStatus, "ok">, { color: string; label: string; opacity: number }> = {
  blind: { color: "#ef4444", label: "Blind — no data collected", opacity: 0.2 },
  partial: { color: "#f59e0b", label: "Partial / reduced coverage", opacity: 0.14 },
};
const REASON_LABEL: Record<string, string> = {
  no_positions: "no AIS positions received",
  ais_outage: "AIS outage (<6 h of data)",
  gaps_in_day: "gaps in the day (<20 h of data)",
  reduced_footprint: "far fewer vessels seen than recently",
};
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

  const coverage: DataCoverageDay[] = useMemo(() => data?.coverage ?? [], [data]);
  const coverageByDate = useMemo(() => new Map(coverage.map((c) => [c.date, c])), [coverage]);

  // Full daily axis (one row per UTC day, null where a port has no row) so lines break across blind days.
  const { chartData, startMs, endMs } = useMemo(() => {
    if (!data) return { chartData: [] as Record<string, number | string | boolean | null>[], startMs: 0, endMs: 0 };
    const todayMs = dayMs(new Date().toISOString().slice(0, 10));
    const firstKnown = Math.min(
      ...data.series.map((r) => dayMs(r.date)),
      ...coverage.map((c) => dayMs(c.date)),
      todayMs,
    );
    const start = Math.max(todayMs - (days - 1) * DAY_MS, firstKnown);
    const rows = new Map<number, Record<string, number | string | boolean | null>>();
    for (let t = start; t <= todayMs; t += DAY_MS) rows.set(t, { t, date: isoDay(t), cov: 0 });
    for (const r of data.series) {
      if (!sel.has(r.port_id)) continue;
      const row = rows.get(dayMs(r.date));
      if (!row) continue;
      row[`p${r.port_id}`] = r[metric] as number | null;
      row[`b${r.port_id}`] = r.data_source === "backfill";
    }
    return { chartData: [...rows.values()], startMs: start, endMs: todayMs };
  }, [data, sel, metric, days, coverage]);

  // Contiguous runs of blind / partial days, drawn as shaded bands and listed under the chart.
  const gapRuns = useMemo(() => {
    const out: { status: Exclude<CoverageStatus, "ok">; from: string; to: string; n: number; reason: string | null }[] = [];
    for (const c of coverage) {
      const t = dayMs(c.date);
      if (c.status === "ok" || t < startMs || t > endMs) continue;
      const last = out[out.length - 1];
      if (last && last.status === c.status && dayMs(last.to) + DAY_MS === t) {
        last.to = c.date;
        last.n += 1;
      } else out.push({ status: c.status, from: c.date, to: c.date, n: 1, reason: c.reason });
    }
    return out;
  }, [coverage, startMs, endMs]);
  const blindDays = gapRuns.filter((g) => g.status === "blind").reduce((a, g) => a + g.n, 0);
  const partialDays = gapRuns.filter((g) => g.status === "partial").reduce((a, g) => a + g.n, 0);
  const hasBackfill = !!data?.series.some((r) => r.data_source === "backfill");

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
  const fmt = (v: number) => `${v.toFixed(meta.decimals)}${meta.unit}`;

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="port-trend-chart">
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 12 }}>
        <div>
          <h3 style={{ margin: 0 }}>📈 Port Trends Over Time</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            One line per port · pick a metric and toggle ports on/off · shaded bands = dates we were blind or partially blind · ships at midnight UTC, river barges included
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
          {RANGES.map((r) => (
            <button key={r.days} type="button" onClick={() => setDays(r.days)} style={btn(days === r.days)}>
              {r.label}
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
                {gapRuns.map((g, i) => (
                  <ReferenceArea
                    key={`${g.from}-${i}`}
                    x1={dayMs(g.from)}
                    x2={dayMs(g.to) + DAY_MS}
                    fill={COVERAGE_STYLE[g.status].color}
                    fillOpacity={COVERAGE_STYLE[g.status].opacity}
                    stroke="none"
                    ifOverflow="hidden"
                  />
                ))}
                <XAxis
                  dataKey="t"
                  type="number"
                  scale="time"
                  domain={[startMs, endMs + DAY_MS]}
                  tickFormatter={(t: number) => isoDay(t)}
                  tick={{ fill: "#94a3b8", fontSize: 11 }}
                  minTickGap={40}
                />
                <YAxis
                  tick={{ fill: "#94a3b8", fontSize: 11 }}
                  allowDecimals={meta.decimals > 0}
                  unit={meta.unit}
                  domain={metric === "utilization_pct" ? [0, 100] : [0, "auto"]}
                />
                <RechartsTooltip
                  content={(tp: { active?: boolean; label?: number | string; activeIndex?: number | string | null; payload?: readonly { name?: string | number; value?: unknown; color?: string }[] }) => {
                    if (!tp.active) return null;
                    // Over blind days every port value is null, so recharts passes no label/payload: use the active row.
                    const rowT = tp.label != null ? Number(tp.label) : Number(chartData[Number(tp.activeIndex)]?.t);
                    if (!Number.isFinite(rowT)) return null;
                    const date = isoDay(rowT);
                    const cov = coverageByDate.get(date);
                    const items = (tp.payload ?? []).filter((x) => typeof x.value === "number" && x.name !== "__cov");
                    return (
                      <div style={{ background: "rgba(15,23,42,0.96)", border: "1px solid var(--border)", borderRadius: 8, padding: "8px 10px", fontSize: 12 }}>
                        <div style={{ fontWeight: 700, marginBottom: 4 }}>{date}</div>
                        {cov && cov.status !== "ok" && (
                          <div style={{ color: COVERAGE_STYLE[cov.status].color, marginBottom: 4 }}>
                            {cov.status === "blind" ? "⚠ Blind day" : "⚠ Partial coverage"} — {REASON_LABEL[cov.reason ?? ""] ?? cov.reason}
                            {cov.vessels > 0 && ` (${cov.vessels} vessels${cov.baseline_vessels ? ` vs ~${cov.baseline_vessels} typical` : ""}, ${cov.active_hours}h of data)`}
                          </div>
                        )}
                        {cov?.port_stats_source === "backfill" && (
                          <div style={{ color: "var(--text-muted)", marginBottom: 4 }}>Reconstructed from stored positions (backfill)</div>
                        )}
                        {items.length === 0 ? (
                          <div style={{ color: "var(--text-muted)" }}>No port data this day</div>
                        ) : (
                          items.map((x) => (
                            <div key={String(x.name)} style={{ color: x.color }}>
                              {x.name}: <b>{fmt(x.value as number)}</b>
                            </div>
                          ))
                        )}
                      </div>
                    );
                  }}
                />
                {/* Invisible always-present series so the tooltip also fires over blind days (all port values null). */}
                <Line dataKey="cov" name="__cov" stroke="transparent" dot={false} activeDot={false} legendType="none" isAnimationActive={false} />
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
                      dot={(dp: { cx?: number; cy?: number; index?: number; payload?: Record<string, unknown>; value?: unknown }) => {
                        const { cx, cy, payload, index } = dp;
                        if (cx == null || cy == null || dp.value == null || chartData.length > 120) return <g key={`d${p.port_id}-${index}`} />;
                        const bf = payload?.[`b${p.port_id}`] === true;
                        return (
                          <circle
                            key={`d${p.port_id}-${index}`}
                            cx={cx}
                            cy={cy}
                            r={2.8}
                            fill={bf ? "#0f172a" : p.color}
                            stroke={p.color}
                            strokeWidth={1.5}
                          />
                        );
                      }}
                      activeDot={{ r: 5 }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  ))}
              </LineChart>
            </ResponsiveContainer>
          )
        )}

        {data && (
          <div style={{ marginTop: 10, fontSize: 11 }} data-testid="port-trend-coverage">
            <div style={{ display: "flex", gap: 14, flexWrap: "wrap", color: "var(--text-secondary)", alignItems: "center" }}>
              <span><span style={{ display: "inline-block", width: 12, height: 12, background: "#ef4444", opacity: 0.45, borderRadius: 3, verticalAlign: "-2px", marginRight: 5 }} />Blind — no data collected{blindDays > 0 ? ` (${blindDays} days)` : ""}</span>
              <span><span style={{ display: "inline-block", width: 12, height: 12, background: "#f59e0b", opacity: 0.4, borderRadius: 3, verticalAlign: "-2px", marginRight: 5 }} />Partial / reduced coverage{partialDays > 0 ? ` (${partialDays} days)` : ""}</span>
              {hasBackfill && chartData.length <= 120 && (
                <span><span style={{ display: "inline-block", width: 9, height: 9, border: "1.5px solid #94a3b8", borderRadius: "50%", verticalAlign: "-1px", marginRight: 5 }} />Hollow marker = reconstructed from stored positions</span>
              )}
            </div>
            {coverage.length === 0 ? (
              <div style={{ color: "var(--text-muted)", marginTop: 6 }}>Data-coverage ledger is still being built — blind dates will appear here.</div>
            ) : gapRuns.length === 0 ? (
              <div style={{ color: "#4ade80", marginTop: 6 }}>✓ No blind or partial days in this range.</div>
            ) : (
              <details style={{ marginTop: 6 }}>
                <summary style={{ cursor: "pointer", color: "var(--text-secondary)" }}>
                  {gapRuns.length} gap period{gapRuns.length === 1 ? "" : "s"} — click for dates
                </summary>
                <ul style={{ margin: "6px 0 0 16px", padding: 0, color: "var(--text-muted)" }}>
                  {gapRuns.map((g) => (
                    <li key={`${g.status}-${g.from}`} style={{ color: COVERAGE_STYLE[g.status].color }}>
                      {g.status === "blind" ? "Blind" : "Partial"}: {g.from === g.to ? g.from : `${g.from} → ${g.to}`} ({g.n} day{g.n === 1 ? "" : "s"}
                      {g.reason ? `, ${REASON_LABEL[g.reason] ?? g.reason}` : ""})
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
