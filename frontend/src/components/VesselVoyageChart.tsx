"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getVesselVoyageProfile } from "@/lib/api";
import type { VoyageProfileResponse, VoyageState } from "@/lib/types";

const LineChart = dynamic(() => import("recharts").then((m) => m.LineChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ReferenceArea = dynamic(() => import("recharts").then((m) => m.ReferenceArea), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const STATE_META: Record<VoyageState, { label: string; color: string }> = {
  at_port: { label: "In port (berth zone)", color: "#38bdf8" },
  anchorage: { label: "Anchorage / near port", color: "#f97316" },
  approaching: { label: "Approaching destination", color: "#facc15" },
  in_transit: { label: "In transit", color: "#64748b" },
};

const RANGES: { label: string; hours: number }[] = [
  { label: "24h", hours: 24 },
  { label: "3d", hours: 72 },
  { label: "7d", hours: 168 },
  { label: "30d", hours: 720 },
];

interface Row {
  t: number;
  speed: number | null;
  draft: number | null;
  dist: number | null;
  state: VoyageState;
  port: string | null;
}

const fmtTick = (t: number) =>
  new Date(t).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

interface Props {
  mmsi: number;
  vesselName?: string | null;
  onClose: () => void;
}

export default function VesselVoyageChart({ mmsi, vesselName, onClose }: Props) {
  const [hours, setHours] = useState(168);
  const [data, setData] = useState<VoyageProfileResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [mounted, setMounted] = useState(false);
  useEffect(() => setMounted(true), []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getVesselVoyageProfile(mmsi, hours)
      .then((r) => !cancelled && setData(r))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "Failed to load"))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [mmsi, hours]);

  const rows: Row[] = useMemo(
    () =>
      (data?.points ?? []).map((p) => ({
        t: new Date(p.time).getTime(),
        speed: p.speed_knots,
        draft: p.draft_m,
        dist: p.distance_to_dest_nm,
        state: p.state,
        port: p.port_name,
      })),
    [data],
  );

  // Contiguous runs of the same derived state, drawn as coloured bands behind every panel.
  const bands = useMemo(() => {
    const out: { x1: number; x2: number; state: VoyageState }[] = [];
    rows.forEach((r, i) => {
      const last = out[out.length - 1];
      const next = rows[i + 1]?.t ?? r.t;
      if (last && last.state === r.state) last.x2 = next;
      else out.push({ x1: r.t, x2: next, state: r.state });
    });
    return out;
  }, [rows]);

  const hasDraft = rows.some((r) => r.draft != null);
  const hasDist = rows.some((r) => r.dist != null);
  const domain: [number, number] | ["dataMin", "dataMax"] = rows.length
    ? [rows[0].t, rows[rows.length - 1].t]
    : ["dataMin", "dataMax"];

  const panel = (
    key: "draft" | "speed" | "dist",
    title: string,
    unit: string,
    color: string,
    opts: { step?: boolean; height: number; showX?: boolean; domainY?: [number | string, number | string] },
  ) => (
    <div key={key}>
      <div style={{ fontSize: 11, fontWeight: 700, color, margin: "6px 0 0 4px" }}>{title}</div>
      <ResponsiveContainer width="100%" height={opts.height}>
        <LineChart data={rows} syncId="voyage" margin={{ top: 4, right: 16, left: 0, bottom: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="rgba(148,163,184,0.12)" vertical={false} />
          {bands.map((b, i) => (
            <ReferenceArea
              key={i}
              x1={b.x1}
              x2={b.x2}
              fill={STATE_META[b.state].color}
              fillOpacity={b.state === "in_transit" ? 0.05 : 0.16}
              stroke="none"
              ifOverflow="hidden"
            />
          ))}
          <XAxis
            dataKey="t"
            type="number"
            scale="time"
            domain={domain}
            tickFormatter={fmtTick}
            tick={{ fill: "#94a3b8", fontSize: 10 }}
            hide={!opts.showX}
            minTickGap={40}
          />
          <YAxis
            tick={{ fill: "#94a3b8", fontSize: 10 }}
            unit={unit}
            width={52}
            domain={opts.domainY ?? [0, "auto"]}
          />
          <RechartsTooltip
            contentStyle={{ background: "rgba(15,23,42,0.96)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
            labelFormatter={(t) => `${fmtTick(Number(t))} UTC`}
            formatter={(v: unknown, _n: unknown, item: { payload?: Row }) => {
              const st = item?.payload ? STATE_META[item.payload.state].label : "";
              const port = item?.payload?.port ? ` · ${item.payload.port}` : "";
              return [typeof v === "number" ? `${v}${unit}` : "—", `${title} (${st}${port})`];
            }}
          />
          <Line
            type={opts.step ? "stepAfter" : "monotone"}
            dataKey={key}
            stroke={color}
            strokeWidth={2}
            dot={key === "draft" ? { r: 3, fill: color } : false}
            activeDot={{ r: 5 }}
            connectNulls
            isAnimationActive={false}
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );

  return (
    <div
      role="dialog"
      aria-label="Voyage profile"
      onClick={onClose}
      style={{ position: "fixed", inset: 0, zIndex: 2000, background: "rgba(2,6,23,0.7)", display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}
    >
      <div
        className="panel"
        onClick={(e) => e.stopPropagation()}
        style={{ width: "min(1000px, 100%)", maxHeight: "94vh", overflowY: "auto" }}
      >
        <div className="panel-header" style={{ flexWrap: "wrap", gap: 10 }}>
          <div>
            <h3 style={{ margin: 0 }}>🚢 Voyage profile — {vesselName || data?.name || mmsi}</h3>
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Draft, speed and distance to destination over time · shaded bands = state derived from position vs. port zones
              {data?.destination?.name ? ` · destination: ${data.destination.name}` : data?.destination?.raw ? ` · destination: ${data.destination.raw} (unresolved)` : ""}
            </span>
          </div>
          <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
            {RANGES.map((r) => (
              <button
                key={r.hours}
                type="button"
                onClick={() => setHours(r.hours)}
                style={{
                  padding: "4px 10px", fontSize: 11, fontWeight: 600, borderRadius: 6, cursor: "pointer",
                  border: `1px solid ${hours === r.hours ? "#22d3ee" : "var(--border)"}`,
                  background: hours === r.hours ? "rgba(34,211,238,0.12)" : "transparent",
                  color: hours === r.hours ? "#22d3ee" : "var(--text-muted)",
                }}
              >
                {r.label}
              </button>
            ))}
            <button type="button" onClick={onClose} aria-label="Close" style={{ padding: "4px 10px", cursor: "pointer", background: "transparent", color: "var(--text-muted)", border: "1px solid var(--border)", borderRadius: 6 }}>
              ✕
            </button>
          </div>
        </div>

        <div className="panel-body">
          <div style={{ display: "flex", gap: 14, flexWrap: "wrap", fontSize: 11, marginBottom: 6 }}>
            {(Object.keys(STATE_META) as VoyageState[]).map((k) => (
              <span key={k} style={{ display: "inline-flex", alignItems: "center", gap: 5, color: "var(--text-secondary)" }}>
                <span style={{ width: 12, height: 12, borderRadius: 3, background: STATE_META[k].color, opacity: k === "in_transit" ? 0.5 : 0.8 }} />
                {STATE_META[k].label}
              </span>
            ))}
          </div>

          {loading && !data ? (
            <div style={{ padding: 40, textAlign: "center" }}>
              <div className="loading-spinner" />
            </div>
          ) : error ? (
            <div style={{ padding: 32, textAlign: "center", color: "#f87171", fontSize: 12 }}>{error}</div>
          ) : rows.length === 0 ? (
            <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
              No position history in this window.
            </div>
          ) : (
            mounted && (
              <>
                {hasDraft ? (
                  panel("draft", "Draft (m) — AIS-reported", " m", "#a855f7", { step: true, height: 170, domainY: ["auto", "auto"] })
                ) : (
                  <div style={{ fontSize: 12, color: "var(--text-muted)", padding: "8px 4px" }}>
                    No draft values for this vessel in this window.{" "}
                    {data?.current_draft_m == null
                      ? `It has never broadcast a draft${data?.last_source ? ` (position source: ${data.last_source}, which may not carry AIS static data)` : ""}.`
                      : `Latest known draft: ${data.current_draft_m} m.`}
                  </div>
                )}
                {panel("speed", "Speed over ground (kn)", " kn", "#22d3ee", { height: 150 })}
                {hasDist
                  ? panel("dist", "Distance to destination (nm)", " nm", "#facc15", { height: 150, showX: true })
                  : (
                    <div style={{ fontSize: 12, color: "var(--text-muted)", padding: "8px 4px" }}>
                      Destination not resolved — distance unavailable (states use nearest-port zones only).
                    </div>
                  )}
                <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 6 }}>
                  {rows.length} positions · times in UTC · AIS draft is crew-entered and updates infrequently, so steps may lag the real loading/discharge.
                </div>
              </>
            )
          )}
        </div>
      </div>
    </div>
  );
}
