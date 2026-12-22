"use client";

import React from "react";
import Link from "next/link";
import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Port, PortDayPoint, PortOverview } from "@/lib/types";
import type { DockSize } from "./VesselDetailPanel";

type Metric = "inside" | "waiting" | "inbound" | "time_in_port_hours" | "wait_hours";

// Fixed colour per metric, checked for colour-blind separation on the dark panel.
// Ships read off the left axis as solid lines, hours off the right axis as dashed lines.
const SERIES: { key: Metric; label: string; color: string; axis: "ships" | "hours" }[] = [
  { key: "inside", label: "Inside", color: "#338ced", axis: "ships" },
  { key: "waiting", label: "Waiting", color: "#e76624", axis: "ships" },
  { key: "inbound", label: "In transit", color: "#9887ef", axis: "ships" },
  { key: "time_in_port_hours", label: "Avg time in port", color: "#00a888", axis: "hours" },
  { key: "wait_hours", label: "Avg wait time", color: "#d28e05", axis: "hours" },
];

const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

function Chart({ overview }: { overview: PortOverview }) {
  const percentOfMedian = (value: number | null, key: Metric) => {
    const median = overview[key].median;
    return value != null && median ? ` (${Math.round((value / median) * 100)}% of median)` : "";
  };
  // Ship counts compare the day itself. Hours compare the 7 days ending on it, which is
  // what their median is made of (weekly averages).
  const describe = (value: number | null, key: Metric, day: PortDayPoint) => {
    if (key === "time_in_port_hours" || key === "wait_hours") {
      const week = day[`${key}_7d`];
      const daily = value == null ? "—" : `${value}h`;
      return week == null ? daily : `${daily} · 7-day ${week}h${percentOfMedian(week, key)}`;
    }
    return value == null ? "—" : `${value}${percentOfMedian(value, key)}`;
  };
  const tick = { fill: "#94a3b8", fontSize: 10 };
  const today = overview.daily.at(-1)?.date;
  const dayName = (day: string) => (day === today ? "Today" : formatDay(day));

  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={overview.daily} margin={{ top: 14, right: 0, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
        <XAxis dataKey="date" tickFormatter={dayName} tick={tick} minTickGap={24} interval="preserveStartEnd" height={18} />
        <YAxis
          yAxisId="ships"
          tick={tick}
          width={34}
          allowDecimals={false}
          label={{ value: "Ships", position: "top", offset: 4, fill: "#94a3b8", fontSize: 10 }}
        />
        <YAxis
          yAxisId="hours"
          orientation="right"
          tick={tick}
          unit="h"
          width={40}
          label={{ value: "Hours", position: "top", offset: 4, fill: "#94a3b8", fontSize: 10 }}
        />
        <Tooltip
          contentStyle={{ background: "#0f172a", border: "1px solid var(--border)", borderRadius: 8, fontSize: 11 }}
          itemStyle={{ color: "#e2e8f0", padding: 0 }}
          labelFormatter={(day) => (day === today ? "Today so far" : formatDay(String(day)))}
          // Keep a row on days with no call of their own: the 7-day figure still applies
          filterNull={false}
          formatter={(value, _name, item) =>
            describe(typeof value === "number" ? value : null, item.dataKey as Metric, item.payload as PortDayPoint)
          }
        />
        {SERIES.map(({ key, label, color, axis }) => (
          <Line
            key={key}
            yAxisId={axis}
            dataKey={key}
            name={label}
            stroke={color}
            strokeWidth={2}
            strokeDasharray={axis === "hours" ? "6 3" : undefined}
            dot={{ r: 2.5, fill: color, strokeWidth: 0 }}
            isAnimationActive={false}
          />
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
          <h3 style={{ margin: 0, fontSize: 13, fontWeight: 700 }}>⚓ {port.name} · last 30 days and today</h3>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Solid: ships (left) · dashed: hours (right) · UTC days</span>
          <Link href={`/ports?port_id=${port.id}`} style={{ fontSize: 11, color: "#38bdf8" }}>
            View Port Stats →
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
              {SERIES.map(({ key, label, color, axis }) => (
                <span key={key}>
                  <i style={{ borderTop: `2px ${axis === "hours" ? "dashed" : "solid"} ${color}` }} />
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
