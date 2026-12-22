"use client";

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

type Metric = Exclude<keyof PortDayPoint, "date">;

// Fixed colour per metric, checked for colour-blind separation on the dark panel
const COUNT_SERIES: { key: "inside" | "waiting"; label: string; color: string }[] = [
  { key: "inside", label: "Inside", color: "#338ced" },
  { key: "waiting", label: "Waiting", color: "#e76624" },
];
const HOUR_SERIES: { key: "time_in_port_hours" | "wait_hours"; label: string; color: string }[] = [
  { key: "time_in_port_hours", label: "Avg time in port", color: "#00a888" },
  { key: "wait_hours", label: "Avg wait time", color: "#d28e05" },
];

const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

function Panel({
  title,
  unit,
  series,
  overview,
}: {
  title: string;
  unit: string;
  series: { key: Metric; label: string; color: string }[];
  overview: PortOverview;
}) {
  return (
    <div>
      <div style={{ fontSize: 12, fontWeight: 700, margin: "8px 0 2px 4px" }}>{title}</div>
      <ResponsiveContainer width="100%" height={210}>
        <LineChart data={overview.daily} syncId="port-daily" margin={{ top: 4, right: 16, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
          <XAxis dataKey="date" tickFormatter={formatDay} tick={{ fill: "#94a3b8", fontSize: 10 }} minTickGap={24} />
          <YAxis tick={{ fill: "#94a3b8", fontSize: 10 }} unit={unit} width={44} allowDecimals={false} />
          <Tooltip
            contentStyle={{ background: "#0f172a", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
            itemStyle={{ color: "#e2e8f0" }}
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
              dot={{ r: 3, fill: color, strokeWidth: 0 }}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export default function PortDailyChart({ overview, onClose }: { overview: PortOverview; onClose: () => void }) {
  return (
    <div
      role="dialog"
      aria-label="Port by day"
      onClick={onClose}
      style={{ position: "fixed", inset: 0, zIndex: 2000, background: "rgba(2,6,23,0.7)", display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}
    >
      <div
        className="panel"
        onClick={(e) => e.stopPropagation()}
        style={{ width: "min(900px, 100%)", maxHeight: "94vh", overflowY: "auto", background: "var(--bg-secondary)" }}
      >
        <div className="panel-header">
          <div>
            <h3 style={{ margin: 0 }}>⚓ {overview.name} · last 30 days</h3>
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>Dashed lines are the medians · UTC days</span>
          </div>
          <button type="button" className="dock-close-btn" style={{ display: "inline-flex" }} onClick={onClose} aria-label="Close graph">
            ✕
          </button>
        </div>
        <div className="panel-body">
          <Panel title="Ships" unit="" series={COUNT_SERIES} overview={overview} />
          <Panel title="Hours" unit="h" series={HOUR_SERIES} overview={overview} />
        </div>
      </div>
    </div>
  );
}
