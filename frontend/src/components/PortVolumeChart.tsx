"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getPortVolumes } from "@/lib/api";
import type { PortVolumeDay, PortVolumesResponse } from "@/lib/types";

const BarChart = dynamic(() => import("recharts").then((m) => m.BarChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const ReferenceArea = dynamic(() => import("recharts").then((m) => m.ReferenceArea), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

// Validated dark-surface categorical slots 1 and 2 (dataviz palette).
const LOADED_COLOR = "#338ced";
const DISCHARGED_COLOR = "#e76624";
const BLIND_COLOR = "#ef4444";

const ROLE_LABEL: Record<PortVolumesResponse["summary"]["role"], string> = {
  export: "Mostly loading (export)",
  import: "Mostly discharging (import)",
  mixed: "Loads and discharges",
  idle: "No cargo moves seen",
};

function formatBarrels(bbl: number): string {
  const abs = Math.abs(bbl);
  if (abs >= 1_000_000) return `${(bbl / 1_000_000).toFixed(abs >= 10_000_000 ? 0 : 1)}M`;
  if (abs >= 1_000) return `${Math.round(bbl / 1_000)}k`;
  return `${Math.round(bbl)}`;
}

type ChartRow = PortVolumeDay & { discharged_neg: number };

function blindRuns(series: PortVolumeDay[]): { from: string; to: string }[] {
  const runs: { from: string; to: string }[] = [];
  series.forEach((d, i) => {
    if (d.coverage !== "blind") return;
    const last = runs[runs.length - 1];
    if (last && i > 0 && series[i - 1].date === last.to) last.to = d.date;
    else runs.push({ from: d.date, to: d.date });
  });
  return runs;
}

function VolumeTooltip({ active, payload }: { active?: boolean; payload?: { payload: ChartRow }[] }) {
  if (!active || !payload?.length) return null;
  const d = payload[0].payload;
  return (
    <div
      style={{
        background: "rgba(15, 23, 42, 0.96)",
        border: "1px solid var(--border)",
        borderRadius: 8,
        padding: "8px 10px",
        fontSize: 12,
        color: "var(--text-primary)",
        minWidth: 190,
      }}
    >
      <div style={{ fontWeight: 700, marginBottom: 4 }}>{d.date}</div>
      <TooltipRow color={LOADED_COLOR} label="Loaded" bbl={d.loaded_bbl} events={d.loading_events} />
      <TooltipRow color={DISCHARGED_COLOR} label="Discharged" bbl={d.discharged_bbl} events={d.discharge_events} />
      <div style={{ marginTop: 4, color: "var(--text-muted)" }}>
        Net {d.net_bbl >= 0 ? "+" : ""}
        {formatBarrels(d.net_bbl)} bbl
      </div>
      {d.coverage === "blind" && (
        <div style={{ marginTop: 4, color: "var(--text-muted)" }}>⚠ Tracker was blind this day: zero means not seen</div>
      )}
      {d.coverage === "partial" && (
        <div style={{ marginTop: 4, color: "var(--text-muted)" }}>Partial coverage: may be undercounted</div>
      )}
    </div>
  );
}

function TooltipRow({ color, label, bbl, events }: { color: string; label: string; bbl: number; events: number }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6, justifyContent: "space-between" }}>
      <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <span style={{ width: 8, height: 8, borderRadius: 2, background: color }} />
        {label}
      </span>
      <span>
        {formatBarrels(bbl)} bbl <span style={{ color: "var(--text-muted)" }}>· {events} ship{events === 1 ? "" : "s"}</span>
      </span>
    </div>
  );
}

function LegendSwatch({ color, label }: { color: string; label: string }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      <span style={{ width: 10, height: 10, borderRadius: 2, background: color }} />
      {label}
    </span>
  );
}

export default function PortVolumeChart({ portId, days }: { portId: number; days: number }) {
  const [data, setData] = useState<PortVolumesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [showTable, setShowTable] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getPortVolumes(portId, Math.max(days, 7))
      .then((resp) => !cancelled && setData(resp))
      .catch(() => !cancelled && setData(null))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [portId, days]);

  const rows: ChartRow[] = useMemo(
    () => (data?.series ?? []).map((d) => ({ ...d, discharged_neg: -d.discharged_bbl })),
    [data],
  );
  const blind = useMemo(() => blindRuns(data?.series ?? []), [data]);
  const s = data?.summary;
  const hasEvents = !!s && s.loading_events + s.discharge_events > 0;

  return (
    <div data-testid="port-volume-chart">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
        <div style={{ fontSize: 13, fontWeight: 600 }}>🛢️ Barrels Loaded &amp; Discharged per Day ({Math.max(days, 7)}d)</div>
        {hasEvents && (
          <button
            type="button"
            onClick={() => setShowTable((v) => !v)}
            style={{
              padding: "3px 9px",
              fontSize: 11,
              borderRadius: 6,
              cursor: "pointer",
              border: "1px solid var(--border)",
              background: "transparent",
              color: "var(--text-muted)",
            }}
          >
            {showTable ? "Show chart" : "Show table"}
          </button>
        )}
      </div>

      {loading ? (
        <div style={{ height: 200, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <div className="loading-spinner" />
        </div>
      ) : !data || !s ? (
        <EmptyNote text="Could not load cargo volumes for this port." />
      ) : !hasEvents ? (
        <EmptyNote
          text={`No loading or discharge seen at ${data.port_name} in the last ${data.days} days. Either no tanker changed draft here, or our AIS feeds do not reach this port.`}
        />
      ) : (
        <>
          <div data-testid="port-volume-summary" style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: 12, marginBottom: 8 }}>
            <Kpi label="Loaded" value={`${formatBarrels(s.loaded_bbl)} bbl`} sub={`${s.loading_events} ships`} />
            <Kpi label="Discharged" value={`${formatBarrels(s.discharged_bbl)} bbl`} sub={`${s.discharge_events} ships`} />
            <Kpi label="Port role" value={ROLE_LABEL[s.role]} />
            {s.blind_days > 0 && <Kpi label="Blind days" value={`${s.blind_days}`} sub="zeros there mean not seen" />}
          </div>

          {showTable ? (
            <VolumeTable rows={rows} />
          ) : (
            <>
              <div style={{ display: "flex", gap: 14, fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                <LegendSwatch color={LOADED_COLOR} label="Loaded (above zero)" />
                <LegendSwatch color={DISCHARGED_COLOR} label="Discharged (below zero)" />
                {blind.length > 0 && <LegendSwatch color="rgba(239,68,68,0.35)" label="Tracker blind" />}
              </div>
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={rows} stackOffset="sign" margin={{ top: 8, right: 12, left: 0, bottom: 4 }} barCategoryGap="20%">
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                  {blind.map((r) => (
                    <ReferenceArea key={r.from} x1={r.from} x2={r.to} fill={BLIND_COLOR} fillOpacity={0.15} stroke="none" ifOverflow="hidden" />
                  ))}
                  <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} tickFormatter={(d: string) => d.slice(5)} minTickGap={16} />
                  <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} tickFormatter={(v: number) => formatBarrels(v)} width={48} />
                  <ReferenceLine y={0} stroke="rgba(148, 163, 184, 0.5)" />
                  <RechartsTooltip content={<VolumeTooltip />} cursor={{ fill: "rgba(148, 163, 184, 0.08)" }} />
                  <Bar dataKey="loaded_bbl" name="Loaded" stackId="v" fill={LOADED_COLOR} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  <Bar dataKey="discharged_neg" name="Discharged" stackId="v" fill={DISCHARGED_COLOR} radius={[0, 0, 4, 4]} isAnimationActive={false} />
                </BarChart>
              </ResponsiveContainer>
            </>
          )}
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 6 }}>
            Estimated from how much deeper or shallower each tanker sat in the water when it left the port, corrected for oil being lighter than seawater.
            Counted on the day the tanker departed.
          </div>
        </>
      )}
    </div>
  );
}

function Kpi({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div>
      <div style={{ color: "var(--text-muted)", fontSize: 11 }}>{label}</div>
      <div style={{ fontWeight: 700 }}>{value}</div>
      {sub && <div style={{ color: "var(--text-muted)", fontSize: 11 }}>{sub}</div>}
    </div>
  );
}

function EmptyNote({ text }: { text: string }) {
  return (
    <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 12, background: "rgba(15,23,42,0.4)", borderRadius: 8 }}>
      {text}
    </div>
  );
}

function VolumeTable({ rows }: { rows: ChartRow[] }) {
  const withActivity = rows.filter((r) => r.loading_events + r.discharge_events > 0 || r.coverage === "blind");
  return (
    <div style={{ maxHeight: 220, overflowY: "auto" }}>
      <table className="data-table" style={{ width: "100%", fontSize: 12 }}>
        <thead>
          <tr>
            <th>Date</th>
            <th style={{ textAlign: "right" }}>Loaded (bbl)</th>
            <th style={{ textAlign: "right" }}>Discharged (bbl)</th>
            <th style={{ textAlign: "right" }}>Ships</th>
            <th>Coverage</th>
          </tr>
        </thead>
        <tbody>
          {withActivity.map((r) => (
            <tr key={r.date}>
              <td>{r.date}</td>
              <td style={{ textAlign: "right" }}>{Math.round(r.loaded_bbl).toLocaleString()}</td>
              <td style={{ textAlign: "right" }}>{Math.round(r.discharged_bbl).toLocaleString()}</td>
              <td style={{ textAlign: "right" }}>{r.loading_events + r.discharge_events}</td>
              <td>{r.coverage}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
