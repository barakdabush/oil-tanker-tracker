"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import type { PortCongestionItem } from "@/lib/types";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const Legend = dynamic(() => import("recharts").then((m) => m.Legend), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

export type PortSortKey = "queue" | "wait" | "total" | "fullness" | "dwt";
type ViewMode = "counts_wait" | "wait_fullness";

interface PortCongestionChartProps {
  data: PortCongestionItem[];
  sortBy: PortSortKey;
  onSortChange: (key: PortSortKey) => void;
  selectedPortId?: number | null;
  onSelectPort?: (port: PortCongestionItem) => void;
  maxPorts?: number;
}

export function formatWaitHours(hours: number | null | undefined): string {
  if (hours == null || !Number.isFinite(hours)) return "—";
  if (hours >= 48) return `${(hours / 24).toFixed(1)}d (${hours.toFixed(0)}h)`;
  return `${hours.toFixed(1)}h`;
}

export function formatDwtCompact(dwt: number | null | undefined): string {
  if (!dwt || dwt <= 0) return "—";
  if (dwt >= 1_000_000) return `${(dwt / 1_000_000).toFixed(2)}M t`;
  if (dwt >= 1_000) return `${(dwt / 1_000).toFixed(0)}K t`;
  return `${Math.round(dwt)} t`;
}

function shortPortLabel(name: string): string {
  return name.length > 16 ? `${name.slice(0, 15)}…` : name;
}

interface CustomTooltipProps {
  active?: boolean;
  payload?: Array<{ payload: PortCongestionItem }>;
}

function PortCongestionTooltip({ active, payload }: CustomTooltipProps) {
  if (!active || !payload || payload.length === 0) return null;
  const p = payload[0].payload;
  const total = p.total_count ?? p.berthed_count + p.anchored_waiting_count;
  const cargoKnown = (p.laden_waiting_count ?? 0) + (p.ballast_waiting_count ?? 0);
  const dwtKnown = p.dwt_known_waiting_count;
  const peakLabel =
    p.history_days && p.history_days > 0
      ? `Fullness (vs ${p.history_days}d Peak)`
      : "Fullness (vs Peak)";

  return (
    <div
      style={{
        background: "rgba(15, 23, 42, 0.96)",
        border: "1px solid var(--border)",
        borderRadius: 8,
        padding: "10px 12px",
        fontSize: 12,
        color: "var(--text-primary)",
        boxShadow: "0 8px 24px rgba(0, 0, 0, 0.45)",
        minWidth: 235,
      }}
    >
      <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 2 }}>{p.name}</div>
      <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 8 }}>
        {[
          p.country && p.country.trim().toLowerCase() !== p.name.trim().toLowerCase() ? p.country : null,
          p.region,
        ]
          .filter(Boolean)
          .join(" · ") || "Oil Terminal"}
      </div>

      <div style={{ display: "grid", gridTemplateColumns: "1fr auto", gap: "4px 14px" }}>
        <span style={{ color: "#f97316" }}>Anchored (Waiting)</span>
        <span style={{ fontWeight: 700, color: "#f97316", fontVariantNumeric: "tabular-nums" }}>
          {p.anchored_waiting_count}
          {cargoKnown > 0
            ? ` (${p.laden_waiting_count ?? 0} laden / ${cargoKnown} known)`
            : p.anchored_waiting_count > 0 && p.unknown_cargo_waiting_count != null
            ? " (cargo unknown)"
            : ""}
        </span>

        <span style={{ color: "#38bdf8" }}>Berthed (At Port)</span>
        <span style={{ fontWeight: 700, color: "#38bdf8", fontVariantNumeric: "tabular-nums" }}>
          {p.berthed_count}
        </span>

        <span style={{ color: "var(--text-secondary)" }}>Total Tankers</span>
        <span style={{ fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>{total}</span>

        {p.median_wait_hours != null && (
          <>
            <span style={{ color: "#22d3ee" }}>Median Wait (P50)</span>
            <span style={{ fontWeight: 700, color: "#22d3ee", fontVariantNumeric: "tabular-nums" }}>
              {formatWaitHours(p.median_wait_hours)}
            </span>
          </>
        )}

        <span style={{ color: "#06b6d4" }}>Avg Wait Time</span>
        <span style={{ fontWeight: 700, color: "#06b6d4", fontVariantNumeric: "tabular-nums" }}>
          {formatWaitHours(p.avg_wait_hours)}
        </span>

        {!!p.finished_berthings_7d && (
          <>
            <span style={{ color: "#a3e635" }}>Finished Wait (7d avg)</span>
            <span style={{ fontWeight: 700, color: "#a3e635", fontVariantNumeric: "tabular-nums" }}>
              {formatWaitHours(p.finished_avg_wait_hours_7d)} ({p.finished_berthings_7d} berthed)
            </span>
          </>
        )}

        {p.max_wait_hours != null && (
          <>
            <span style={{ color: "#f87171" }}>Max Wait Time</span>
            <span style={{ fontWeight: 600, color: "#f87171", fontVariantNumeric: "tabular-nums" }}>
              {formatWaitHours(p.max_wait_hours)}
            </span>
          </>
        )}

        <span style={{ color: "#a855f7" }}>{peakLabel}</span>
        <span style={{ fontWeight: 600, color: "#a855f7", fontVariantNumeric: "tabular-nums" }}>
          {p.utilization_pct != null ? `${p.utilization_pct.toFixed(0)}%` : "—"}
        </span>

        {p.total_dwt_waiting != null && p.total_dwt_waiting > 0 && (
          <>
            <span style={{ color: "var(--text-muted)" }}>Waiting DWT (est.)</span>
            <span style={{ fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>
              {formatDwtCompact(p.total_dwt_waiting)}
              {dwtKnown != null && p.anchored_waiting_count > 0 && dwtKnown < p.anchored_waiting_count
                ? ` (${dwtKnown}/${p.anchored_waiting_count} from sources)`
                : ""}
            </span>
          </>
        )}
      </div>

      <div style={{ marginTop: 8, fontSize: 10, color: "var(--text-muted)", borderTop: "1px solid rgba(148,163,184,0.15)", paddingTop: 5 }}>
        Click bar to inspect port history &amp; waiting tankers
      </div>
    </div>
  );
}

const SORT_OPTIONS: { key: PortSortKey; label: string }[] = [
  { key: "queue", label: "Most Waiting" },
  { key: "wait", label: "Longest Wait" },
  { key: "total", label: "Most Tankers" },
  { key: "fullness", label: "Fullness %" },
  { key: "dwt", label: "Waiting DWT" },
];

export default function PortCongestionChart({
  data,
  sortBy,
  onSortChange,
  onSelectPort,
  maxPorts = 15,
}: PortCongestionChartProps) {
  const [mounted, setMounted] = useState(false);
  const [viewMode, setViewMode] = useState<ViewMode>("counts_wait");

  useEffect(() => {
    setMounted(true);
  }, []);

  const chartData = useMemo(() => {
    return data.slice(0, maxPorts).map((p) => ({
      ...p,
      shortName: shortPortLabel(p.name),
      total_count: p.total_count ?? p.berthed_count + p.anchored_waiting_count,
      typical_wait_hours: p.active_median_wait_hours ?? p.median_wait_hours ?? p.avg_wait_hours,
    }));
  }, [data, maxPorts]);

  const handleBarClick = (entry: unknown) => {
    if (!onSelectPort || !entry || typeof entry !== "object") return;
    const payload = (entry as { payload?: PortCongestionItem }).payload ?? (entry as PortCongestionItem);
    if (payload && typeof payload.port_id === "number") {
      onSelectPort(payload);
    }
  };

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }}>
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 12 }}>
        <div>
          <h3 style={{ margin: 0 }}>📊 Port Queue, Wait Times &amp; Fullness (Top {Math.min(maxPorts, data.length)} Ports)</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Compare anchored waiting vs. berthed tankers alongside live average wait hours · click any port to drill down
          </span>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
          <div
            style={{
              display: "inline-flex",
              background: "var(--bg-secondary)",
              border: "1px solid var(--border)",
              borderRadius: 6,
              padding: 2,
              gap: 2,
            }}
          >
            <button
              type="button"
              onClick={() => setViewMode("counts_wait")}
              style={{
                padding: "4px 10px",
                fontSize: 11,
                fontWeight: 600,
                borderRadius: 4,
                border: "none",
                cursor: "pointer",
                background: viewMode === "counts_wait" ? "rgba(6, 182, 212, 0.2)" : "transparent",
                color: viewMode === "counts_wait" ? "#22d3ee" : "var(--text-muted)",
              }}
            >
              Tankers &amp; Avg Wait
            </button>
            <button
              type="button"
              onClick={() => setViewMode("wait_fullness")}
              style={{
                padding: "4px 10px",
                fontSize: 11,
                fontWeight: 600,
                borderRadius: 4,
                border: "none",
                cursor: "pointer",
                background: viewMode === "wait_fullness" ? "rgba(168, 85, 247, 0.22)" : "transparent",
                color: viewMode === "wait_fullness" ? "#c084fc" : "var(--text-muted)",
              }}
            >
              Wait &amp; Fullness %
            </button>
          </div>

          <div style={{ display: "inline-flex", gap: 4, flexWrap: "wrap" }}>
            {SORT_OPTIONS.map((opt) => (
              <button
                key={opt.key}
                type="button"
                onClick={() => onSortChange(opt.key)}
                style={{
                  padding: "4px 8px",
                  fontSize: 11,
                  fontWeight: 600,
                  borderRadius: 6,
                  cursor: "pointer",
                  border: sortBy === opt.key ? "1px solid #f97316" : "1px solid var(--border)",
                  background: sortBy === opt.key ? "rgba(249, 115, 22, 0.16)" : "transparent",
                  color: sortBy === opt.key ? "#fb923c" : "var(--text-muted)",
                }}
              >
                {opt.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="panel-body">
        {chartData.length === 0 ? (
          <div style={{ textAlign: "center", padding: 40, color: "var(--text-muted)", fontSize: 13 }}>
            No ports match the current filter, or the vessel state classifier is still warming up.
          </div>
        ) : (
          mounted && (
            <ResponsiveContainer width="100%" height={340}>
              <ComposedChart data={chartData} margin={{ top: 10, right: 18, left: 0, bottom: 60 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                <XAxis
                  dataKey="shortName"
                  angle={-30}
                  textAnchor="end"
                  interval={0}
                  height={66}
                  tick={{ fill: "#94a3b8", fontSize: 11 }}
                  axisLine={{ stroke: "rgba(148, 163, 184, 0.2)" }}
                  tickLine={false}
                />

                {viewMode === "counts_wait" ? (
                  <>
                    <YAxis
                      yAxisId="left"
                      allowDecimals={false}
                      tick={{ fill: "#94a3b8", fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      label={{
                        value: "Tankers",
                        angle: -90,
                        position: "insideLeft",
                        fill: "#94a3b8",
                        fontSize: 11,
                        offset: 10,
                      }}
                    />
                    <YAxis
                      yAxisId="right"
                      orientation="right"
                      tick={{ fill: "#06b6d4", fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      unit="h"
                      label={{
                        value: "Median Wait (h)",
                        angle: 90,
                        position: "insideRight",
                        fill: "#06b6d4",
                        fontSize: 11,
                        offset: 10,
                      }}
                    />
                    <RechartsTooltip content={<PortCongestionTooltip />} />
                    <Legend wrapperStyle={{ fontSize: 12, paddingTop: 4 }} />
                    <Bar
                      yAxisId="left"
                      dataKey="anchored_waiting_count"
                      name="Anchored (Waiting)"
                      stackId="vessels"
                      fill="#f97316"
                      maxBarSize={34}
                      cursor="pointer"
                      onClick={handleBarClick}
                    />
                    <Bar
                      yAxisId="left"
                      dataKey="berthed_count"
                      name="Berthed (At Port)"
                      stackId="vessels"
                      fill="#38bdf8"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={34}
                      cursor="pointer"
                      onClick={handleBarClick}
                    />
                    <Line
                      yAxisId="right"
                      type="monotone"
                      dataKey="typical_wait_hours"
                      name="Median Wait (h)"
                      stroke="#06b6d4"
                      strokeWidth={2.5}
                      dot={{ r: 4, fill: "#06b6d4", stroke: "#0f172a", strokeWidth: 1.5 }}
                      activeDot={{ r: 6 }}
                      connectNulls={false}
                    />
                  </>
                ) : (
                  <>
                    <YAxis
                      yAxisId="left"
                      tick={{ fill: "#f97316", fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      unit="h"
                      label={{
                        value: "Wait Hours",
                        angle: -90,
                        position: "insideLeft",
                        fill: "#f97316",
                        fontSize: 11,
                        offset: 10,
                      }}
                    />
                    <YAxis
                      yAxisId="right"
                      orientation="right"
                      domain={[0, 100]}
                      tick={{ fill: "#a855f7", fontSize: 11 }}
                      axisLine={false}
                      tickLine={false}
                      unit="%"
                      label={{
                        value: "Fullness %",
                        angle: 90,
                        position: "insideRight",
                        fill: "#a855f7",
                        fontSize: 11,
                        offset: 10,
                      }}
                    />
                    <RechartsTooltip content={<PortCongestionTooltip />} />
                    <Legend wrapperStyle={{ fontSize: 12, paddingTop: 4 }} />
                    <Bar
                      yAxisId="left"
                      dataKey="typical_wait_hours"
                      name="Median Wait (h)"
                      fill="#06b6d4"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={30}
                      cursor="pointer"
                      onClick={handleBarClick}
                    />
                    <Line
                      yAxisId="left"
                      type="monotone"
                      dataKey="p90_wait_hours"
                      name="P90 Wait (h)"
                      stroke="#f97316"
                      strokeWidth={2}
                      strokeDasharray="4 3"
                      dot={{ r: 3.5, fill: "#f97316" }}
                      connectNulls={false}
                    />
                    <Line
                      yAxisId="right"
                      type="monotone"
                      dataKey="utilization_pct"
                      name="Fullness (vs Peak %)"
                      stroke="#a855f7"
                      strokeWidth={2.5}
                      dot={{ r: 4, fill: "#a855f7", stroke: "#0f172a", strokeWidth: 1.5 }}
                      connectNulls={false}
                    />
                  </>
                )}
              </ComposedChart>
            </ResponsiveContainer>
          )
        )}
      </div>
    </div>
  );
}
