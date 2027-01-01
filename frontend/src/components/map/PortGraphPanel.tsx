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
  useXAxisScale,
  useYAxisScale,
} from "recharts";
import type { Port, PortDayPoint, PortOverview } from "@/lib/types";
import { formatWaitHours } from "@/components/PortCongestionChart";
import type { DockSize } from "./VesselDetailPanel";

type CountMetric = "inside" | "waiting" | "inbound";
type TimeMetric = "time_in_port_hours" | "wait_hours";

// Fixed colour per line, checked for colour-blind separation on the dark panel.
// A line's height is how many ships; its thickness is how long they take.
const SERIES: { key: CountMetric; label: string; color: string; time?: { key: TimeMetric; label: string } }[] = [
  { key: "inside", label: "Inside", color: "#338ced", time: { key: "time_in_port_hours", label: "Time in port" } },
  { key: "waiting", label: "Waiting", color: "#e76624", time: { key: "wait_hours", label: "Wait time" } },
  { key: "inbound", label: "Coming", color: "#9887ef" },
];

// Thickness of a line whose time is normal, and its limits
const NORMAL_WIDTH = 5;
const MIN_WIDTH = 1.5;
const MAX_WIDTH = 16;
// Everything is drawn against the port's own median ("normal" = 100), so ships and hours share one scale
const NORMAL = 100;
const TOP = 300;
const Y_NAMES: Record<number, string> = { 0: "0", [NORMAL]: "Normal", 200: "2×", [TOP]: "3×" };

interface Row {
  date: string;
  [series: string]: number | string | null;
}

/** A port in its first week has no normal yet: its lines then show plain numbers of ships. */
const isLearning = (overview: PortOverview) => !overview.inside.median && !overview.waiting.median;

/** An average below 10 ships needs its decimal: 1.4 is not 1. */
const formatShips = (ships: number) =>
  ships < 9.95 && !Number.isInteger(ships) ? ships.toFixed(1) : String(Math.round(ships));

const middle = (values: (number | null)[]) => {
  const sorted = values.filter((value) => value != null).sort((a, b) => a - b);
  return sorted.length ? sorted[Math.floor(sorted.length / 2)] : null;
};

function toRows(overview: PortOverview): Row[] {
  const learning = isLearning(overview);
  // A day with no departure or berthing of its own takes the 7-day average
  const hours = (day: PortDayPoint, key: TimeMetric) => day[key] ?? day[`${key}_7d`];
  // With no normal yet, a line is thicker than usual against the days there are
  const normalHours = (key: TimeMetric) =>
    learning ? middle(overview.daily.map((day) => hours(day, key))) : overview[key].median;
  // Anything beyond the top of the chart is drawn at the top
  const scale = (value: number | null, normal: number | null) =>
    value != null && normal ? Math.min(TOP, (value / normal) * NORMAL) : null;

  // A new port's graph starts at its first day with data, not with an empty month
  const firstDay = learning ? Math.max(0, overview.daily.findIndex((day) => day.inside != null)) : 0;

  return overview.daily.slice(firstDay).map((day) => {
    const row: Row = { date: day.date };
    for (const { key, time } of SERIES) {
      row[key] = learning ? day[key] : scale(day[key], overview[key].median);
      if (time) row[time.key] = scale(hours(day, time.key), normalHours(time.key));
    }
    // The figures written on the hover card's bars
    for (const { key, time } of SERIES) {
      row[`${key}Text`] = day[key] == null ? "No data" : formatShips(day[key]);
      if (!time) continue;
      const value = hours(day, time.key);
      row[`${time.key}Text`] =
        value == null ? "No data" : `${formatWaitHours(value)}${day[time.key] == null ? " (7d avg)" : ""}`;
    }
    return row;
  });
}

const lineWidth = (time: number) => Math.min(MAX_WIDTH, Math.max(MIN_WIDTH, (time / NORMAL) * NORMAL_WIDTH));

/** A line whose thickness changes by day. Each day owns the stretch halfway to its neighbours. */
function ThickLine({ rows, series }: { rows: Row[]; series: (typeof SERIES)[number] }) {
  const xScale = useXAxisScale();
  const yScale = useYAxisScale();
  if (!xScale || !yScale) return null;

  const points = rows.map((row) => {
    const value = row[series.key];
    return typeof value === "number" ? { x: Number(xScale(row.date)), y: Number(yScale(value)) } : null;
  });

  return (
    <g data-testid={`port-line-${series.key}`} stroke={series.color} fill="none" strokeOpacity={0.85}>
      {points.map((point, i) => {
        if (!point) return null;
        const halfway = (other: (typeof points)[number] | undefined) =>
          other ? `${(point.x + other.x) / 2},${(point.y + other.y) / 2}` : `${point.x},${point.y}`;
        // Dotted: how long ships took is unknown that day, so it must not look normal
        const time = series.time ? rows[i][series.time.key] : null;
        const unknownTime = series.time !== undefined && typeof time !== "number";
        if (!points[i - 1] && !points[i + 1]) {
          return <circle key={rows[i].date} cx={point.x} cy={point.y} r={3} fill={series.color} />;
        }
        return (
          <polyline
            key={rows[i].date}
            points={`${halfway(points[i - 1])} ${point.x},${point.y} ${halfway(points[i + 1])}`}
            strokeWidth={typeof time === "number" ? lineWidth(time) : 2.5}
            strokeDasharray={unknownTime ? "2 4" : undefined}
            strokeLinejoin="round"
          />
        );
      })}
    </g>
  );
}

const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "2-digit", month: "short", timeZone: "UTC" });

/** One bar per figure for the hovered or tapped day, with a mark where normal is (once there is one). */
function DayBars({ row, title, mostShips }: { row: Row; title: string; mostShips: number | null }) {
  const bars = SERIES.flatMap(({ key, label, color, time }) => [
    { key: key as string, label, color, top: mostShips ?? TOP },
    ...(time ? [{ key: time.key as string, label: time.label, color, top: TOP }] : []),
  ]);
  return (
    <div className="port-graph-hover">
      <strong>{title}</strong>
      {bars.map(({ key, label, color, top }) => {
        const value = row[key];
        return (
          <div key={key}>
            <span>{label}</span>
            <span className="port-graph-track">
              {typeof value === "number" && <b style={{ width: `${(value / top) * 100}%`, background: color }} />}
              {mostShips === null && <i style={{ left: `${(NORMAL / TOP) * 100}%` }} />}
              <em>{row[`${key}Text`]}</em>
            </span>
          </div>
        );
      })}
    </div>
  );
}

function Chart({ overview }: { overview: PortOverview }) {
  const rows = toRows(overview);
  const learning = isLearning(overview);
  const mostShips = learning
    ? Math.max(1, ...rows.flatMap((row) => SERIES.map(({ key }) => Number(row[key] ?? 0))))
    : null;
  const today = rows.at(-1)?.date;
  const dayName = (day: string) => (day === today ? "Now" : formatDay(day));
  const tick = { fill: "#94a3b8", fontSize: 10 };

  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={rows} margin={{ top: 6, right: 8, left: 0, bottom: 0 }}>
        {!learning && <ReferenceArea y1={NORMAL} y2={TOP} fill="#f87171" fillOpacity={0.07} />}
        <XAxis dataKey="date" tickFormatter={dayName} tick={tick} minTickGap={24} height={18} interval="preserveStartEnd" />
        <YAxis
          domain={[0, mostShips ?? TOP]}
          ticks={learning ? undefined : Object.keys(Y_NAMES).map(Number)}
          tickFormatter={learning ? undefined : (value) => Y_NAMES[value]}
          allowDecimals={false}
          tick={tick}
          width={46}
        />
        {!learning && <ReferenceLine y={NORMAL} stroke="#e2e8f0" strokeWidth={1.5} strokeDasharray="6 4" />}
        <Tooltip
          content={({ active, label }) => {
            const row = active ? rows.find((r) => r.date === label) : undefined;
            return row ? <DayBars row={row} title={dayName(row.date)} mostShips={mostShips} /> : null;
          }}
        />
        {SERIES.map((series) => (
          <ThickLine key={series.key} rows={rows} series={series} />
        ))}
        {/* Invisible: gives the hover its points */}
        {SERIES.map(({ key, color }) => (
          <Line
            key={key}
            dataKey={key}
            stroke="transparent"
            activeDot={{ r: 4, fill: color }}
            dot={false}
            isAnimationActive={false}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}

const hasLine = (overview: PortOverview, key: CountMetric) =>
  isLearning(overview) ? overview.daily.some((day) => day[key] != null) : Boolean(overview[key].median);

/** No ships counted now or on any day: there is no line to explain. */
const neverHeard = (overview: PortOverview) =>
  overview.daily.every((day) => day.inside == null && day.waiting == null && day.inbound == null);

/** The ships now, and why there is no line yet. */
function NoLineReason({ ships, median }: { ships: number | null; median: number | null }) {
  if (ships == null) return <>: no data</>;
  return <>{median === 0 ? `: ${ships} now` : `: ${ships} now, line after 7 days`}</>;
}

/** The selected port's last 30 days, docked under the map. */
export function PortGraphPanel({
  port,
  overview,
  failed,
  onClose,
  onShowSatellite,
  dockSize = "compact",
  onCycleDockSize,
}: {
  port: Port;
  overview: PortOverview | null;
  failed: boolean;
  onClose: () => void;
  onShowSatellite: () => void;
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
          <button
            type="button"
            onClick={onShowSatellite}
            style={{ fontSize: 11, color: "#38bdf8", background: "none", border: 0, padding: 0, cursor: "pointer" }}
          >
            🛰️ Satellite images
          </button>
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
              {SERIES.map(({ key, label, color, time }) => (
                // Faded: there is no line, and the label says why
                <span key={key} style={{ opacity: hasLine(overview, key) ? 1 : 0.6 }}>
                  <i style={{ borderTop: `3px solid ${color}` }} />
                  {label}
                  {!hasLine(overview, key) && <NoLineReason ships={overview[key].value} median={overview[key].median} />}
                  {time && <span className="visually-hidden">, thicker is longer {time.label.toLowerCase()}</span>}
                </span>
              ))}
              {/* A wedge growing from thin to thick: thicker line, longer time */}
              <span>
                <svg width="28" height="10" aria-hidden="true">
                  <polygon points="0,4.5 28,0 28,10 0,5.5" fill="currentColor" />
                </svg>
                &nbsp;⏱
              </span>
            </div>
            <div className="port-graph-note">
              {overview.inside.value == null && <strong>We hear no ships near this port, so we can&apos;t count them</strong>}
              {!neverHeard(overview) && (
                <>
                  <span>Ships: average over the day (UTC), last point: now</span>
                  <span>⏱ Times only: average that day (none: last 7 days)</span>
                  <span>{isLearning(overview) ? "Normal: after 7 days of data" : "Normal: median of last 30 days"}</span>
                </>
              )}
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
