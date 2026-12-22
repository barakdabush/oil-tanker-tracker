"use client";

import React from "react";
import Link from "next/link";
import {
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Port, PortOverview } from "@/lib/types";
import type { DockSize } from "./VesselDetailPanel";

type Metric = "inside" | "waiting" | "inbound" | "time_in_port_hours" | "wait_hours";

// Fixed colour per metric, checked for colour-blind separation on the dark panel.
// The hour metrics draw their 7-day average as the line and each day as a faint dot.
const SERIES: { key: Metric; label: string; color: string; hours?: boolean }[] = [
  { key: "inside", label: "Inside", color: "#338ced" },
  { key: "waiting", label: "Waiting", color: "#e76624" },
  { key: "inbound", label: "Coming", color: "#9887ef" },
  { key: "time_in_port_hours", label: "Time in port", color: "#00a888", hours: true },
  { key: "wait_hours", label: "Wait time", color: "#d28e05", hours: true },
];

// Everything is drawn against the port's own median ("normal" = 100), so ships and hours share one scale
const NORMAL = 100;
const TOP = 300;
const Y_NAMES: Record<number, string> = { 0: "0", [NORMAL]: "Normal", 200: "2×", [TOP]: "3×" };

interface Row {
  date: string;
  [series: string]: number | string | null;
}

function toRows(overview: PortOverview): Row[] {
  return overview.daily.map((day) => {
    const row: Row = { date: day.date };
    for (const { key } of SERIES) {
      const median = overview[key].median;
      // Anything beyond the top of the chart is drawn at the top
      const scale = (value: number | null) =>
        value != null && median ? Math.min(TOP, (value / median) * NORMAL) : null;
      if (key === "time_in_port_hours" || key === "wait_hours") {
        row[key] = scale(day[`${key}_7d`]);
        row[`${key}_day`] = scale(day[key]);
      } else {
        row[key] = scale(day[key]);
      }
    }
    return row;
  });
}

const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

/** One bar per metric for the hovered day, with a mark where normal is. */
function DayBars({ row, title }: { row: Row; title: string }) {
  return (
    <div className="port-graph-hover">
      <strong>{title}</strong>
      {SERIES.map(({ key, label, color }) => {
        const value = row[key];
        return (
          <div key={key}>
            <span>{label}</span>
            <span className="port-graph-track">
              {typeof value === "number" && <b style={{ width: `${(value / TOP) * 100}%`, background: color }} />}
              <i style={{ left: `${(NORMAL / TOP) * 100}%` }} />
            </span>
          </div>
        );
      })}
    </div>
  );
}

function Chart({ overview }: { overview: PortOverview }) {
  const rows = toRows(overview);
  const today = rows.at(-1)?.date;
  const dayName = (day: string) => (day === today ? "Today" : formatDay(day));
  const tick = { fill: "#94a3b8", fontSize: 10 };

  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={rows} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
        <ReferenceArea y1={NORMAL} y2={TOP} fill="#f87171" fillOpacity={0.07} />
        <XAxis dataKey="date" tickFormatter={dayName} tick={tick} minTickGap={24} height={18} interval="preserveStartEnd" />
        <YAxis
          domain={[0, TOP]}
          ticks={Object.keys(Y_NAMES).map(Number)}
          tickFormatter={(value) => Y_NAMES[value]}
          tick={tick}
          width={46}
        />
        <ReferenceLine y={NORMAL} stroke="#e2e8f0" strokeWidth={1.5} strokeDasharray="6 4" />
        <Tooltip
          content={({ active, label }) => {
            const row = active ? rows.find((r) => r.date === label) : undefined;
            return row ? <DayBars row={row} title={dayName(row.date)} /> : null;
          }}
        />
        {SERIES.filter((s) => s.hours).map(({ key, color }) => (
          <Line
            key={`${key}_day`}
            dataKey={`${key}_day`}
            stroke="none"
            dot={{ r: 2.5, fill: color, fillOpacity: 0.4, strokeWidth: 0 }}
            activeDot={false}
            isAnimationActive={false}
          />
        ))}
        {SERIES.map(({ key, color }) => (
          <Line key={key} dataKey={key} stroke={color} strokeWidth={2.5} dot={false} isAnimationActive={false} />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

/** The selected port's last 30 days, docked under the map. */
export function PortGraphPanel({
  port,
  overview,
  failed,
  onClose,
  dockSize = "compact",
  onCycleDockSize,
}: {
  port: Port;
  overview: PortOverview | null;
  failed: boolean;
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
          <h3 style={{ margin: 0, fontSize: 13, fontWeight: 700 }}>⚓ {port.name}</h3>
          <Link href={`/ports?port_id=${port.id}`} style={{ fontSize: 11, color: "#38bdf8" }}>
            More →
          </Link>
        </div>
        <div className="detail-panel-actions">
          {onCycleDockSize && (
            <button type="button" className="dock-resize-btn" onClick={onCycleDockSize} aria-label="Resize panel" title="Resize panel">
              {dockSize === "expanded" ? "▼" : "▲"}
            </button>
          )}
          <button type="button" className="dock-close-btn" onClick={onClose} aria-label="Close port">
            ✕
          </button>
        </div>
      </div>
      <div className="detail-panel-body port-graph-body">
        {!overview ? (
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {failed ? "Could not load this port. Retrying every minute." : "Loading port…"}
          </div>
        ) : (
          <>
            <div className="port-graph-legend">
              {SERIES.map(({ key, label, color }) => (
                // Faded: not enough history yet to know what is normal, so there is no line
                <span key={key} style={{ opacity: overview[key].median ? 1 : 0.35 }}>
                  <i style={{ borderTop: `3px solid ${color}` }} />
                  {label}
                </span>
              ))}
            </div>
            <div style={{ flex: 1, minHeight: 0 }}>
              <Chart overview={overview} />
            </div>
          </>
        )}
      </div>
    </div>
  );
}
