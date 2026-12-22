"use client";

import React from "react";
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { PortDayPoint, PortOverview } from "@/lib/types";
import type { DockSize } from "./VesselDetailPanel";

type Metric = Exclude<keyof PortDayPoint, "date">;
interface Series {
  key: Metric;
  label: string;
  color: string;
}

// Fixed colour per metric, checked for colour-blind separation on the dark panel
const COUNT_SERIES: Series[] = [
  { key: "inside", label: "Inside", color: "#338ced" },
  { key: "waiting", label: "Waiting", color: "#e76624" },
  { key: "inbound", label: "In transit", color: "#9887ef" },
];
const HOUR_SERIES: Series[] = [
  { key: "time_in_port_hours", label: "Avg time in port", color: "#00a888" },
  { key: "wait_hours", label: "Avg wait time", color: "#d28e05" },
];

const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

function Chart({ title, unit, series, overview }: { title: string; unit: string; series: Series[]; overview: PortOverview }) {
  return (
    <div className="port-graph-chart">
      <div style={{ fontSize: 11, fontWeight: 700, paddingLeft: 4 }}>{title}</div>
      <div style={{ flex: 1, minHeight: 0 }}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={overview.daily} syncId="port-daily" margin={{ top: 4, right: 8, left: 0, bottom: 0 }}>
            <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
            <XAxis dataKey="date" tickFormatter={formatDay} tick={{ fill: "#94a3b8", fontSize: 10 }} minTickGap={24} height={18} />
            <YAxis tick={{ fill: "#94a3b8", fontSize: 10 }} unit={unit} width={38} allowDecimals={false} />
            <Tooltip
              contentStyle={{ background: "#0f172a", border: "1px solid var(--border)", borderRadius: 8, fontSize: 11 }}
              itemStyle={{ color: "#e2e8f0", padding: 0 }}
              labelFormatter={(day) => formatDay(String(day))}
              formatter={(value) => `${value}${unit}`}
            />
            <Legend
              wrapperStyle={{ fontSize: 11 }}
              formatter={(label) => <span style={{ color: "var(--text-secondary)" }}>{label}</span>}
            />
            {series.map(({ key, color }) => {
              const median = overview[key].median;
              return median == null ? null : (
                <ReferenceLine key={`median-${key}`} y={median} stroke={color} strokeDasharray="5 4" strokeOpacity={0.7} />
              );
            })}
            {series.map(({ key, label, color }) => (
              <Line
                key={key}
                dataKey={key}
                name={label}
                stroke={color}
                strokeWidth={2}
                dot={{ r: 2.5, fill: color, strokeWidth: 0 }}
                isAnimationActive={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** The selected port's last 30 days, docked under the map. */
export function PortGraphPanel({
  overview,
  onClose,
  dockSize = "compact",
  onCycleDockSize,
}: {
  overview: PortOverview;
  onClose: () => void;
  dockSize?: DockSize;
  onCycleDockSize?: () => void;
}) {
  return (
    <div className="detail-panel-shell" data-testid="port-graph-panel">
      <div
        className="detail-panel-header"
        style={{
          background: "var(--bg-card)",
          padding: "6px 16px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexShrink: 0,
        }}
      >
        <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap", minWidth: 0 }}>
          <h3 style={{ margin: 0, fontSize: 13, fontWeight: 700 }}>⚓ {overview.name} · last 30 days</h3>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Dashed lines are the medians · UTC days</span>
        </div>
        <div className="detail-panel-actions">
          {onCycleDockSize && (
            <button type="button" className="dock-resize-btn" onClick={onCycleDockSize} aria-label="Resize panel" title="Resize panel">
              {dockSize === "expanded" ? "▼" : "▲"}
            </button>
          )}
          <button type="button" className="dock-close-btn" onClick={onClose} aria-label="Close graph">
            ✕
          </button>
        </div>
      </div>
      <div className="detail-panel-body port-graph-body">
        <Chart title="Ships" unit="" series={COUNT_SERIES} overview={overview} />
        <Chart title="Hours" unit="h" series={HOUR_SERIES} overview={overview} />
      </div>
    </div>
  );
}
