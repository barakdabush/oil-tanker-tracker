"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getPortVolumes } from "@/lib/api";
import type { PortVolumeDay, PortVolumesExternal, PortVolumesResponse } from "@/lib/types";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const ReferenceArea = dynamic(() => import("recharts").then((m) => m.ReferenceArea), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

// Validated dark-surface categorical slots 1-4 (dataviz palette), in fixed order.
const LOADED_COLOR = "#338ced";
const DISCHARGED_COLOR = "#e76624";
const EXT_LOADED_COLOR = "#00a888";
const EXT_DISCHARGED_COLOR = "#d28e05";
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

const formatRatio = (r: number | null) => (r === null ? "n/a" : `${Math.round(r * 100)}%`);

type ChartRow = PortVolumeDay & { discharged_neg: number; ext_discharged_neg: number | null };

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

function VolumeTooltip({
  active,
  payload,
  showExternal,
}: {
  active?: boolean;
  payload?: { payload: ChartRow }[];
  showExternal: boolean;
}) {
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
        minWidth: 220,
      }}
    >
      <div style={{ fontWeight: 700, marginBottom: 4 }}>{d.date}</div>
      <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Our estimate</div>
      <TooltipRow color={LOADED_COLOR} label="Loaded" value={`${formatBarrels(d.loaded_bbl)} bbl`} note={`${d.loading_events} ships`} />
      <TooltipRow color={DISCHARGED_COLOR} label="Discharged" value={`${formatBarrels(d.discharged_bbl)} bbl`} note={`${d.discharge_events} ships`} />
      <div style={{ color: "var(--text-muted)" }}>
        {d.calls_seen} port call{d.calls_seen === 1 ? "" : "s"} seen
      </div>
      {showExternal && (
        <>
          <div style={{ color: "var(--text-muted)", fontSize: 11, marginTop: 6 }}>IMF PortWatch</div>
          {d.ext_loaded_bbl === null || d.ext_loaded_bbl === undefined ? (
            <div style={{ color: "var(--text-muted)" }}>Not published yet</div>
          ) : (
            <>
              <TooltipRow color={EXT_LOADED_COLOR} label="Export" value={`${formatBarrels(d.ext_loaded_bbl)} bbl`} />
              <TooltipRow color={EXT_DISCHARGED_COLOR} label="Import" value={`${formatBarrels(d.ext_discharged_bbl ?? 0)} bbl`} />
              <div style={{ color: "var(--text-muted)" }}>{d.ext_tanker_calls ?? 0} tanker calls</div>
            </>
          )}
        </>
      )}
      {d.coverage === "blind" && (
        <div style={{ marginTop: 6, color: "var(--text-muted)" }}>⚠ Our tracker was blind this day: zero means not seen</div>
      )}
      {d.coverage === "partial" && (
        <div style={{ marginTop: 6, color: "var(--text-muted)" }}>Partial coverage: ours may be undercounted</div>
      )}
    </div>
  );
}

function TooltipRow({ color, label, value, note }: { color: string; label: string; value: string; note?: string }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6, justifyContent: "space-between" }}>
      <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
        <span style={{ width: 8, height: 8, borderRadius: 2, background: color }} />
        {label}
      </span>
      <span>
        {value}
        {note && <span style={{ color: "var(--text-muted)" }}> · {note}</span>}
      </span>
    </div>
  );
}

function LegendSwatch({ color, label, line = false }: { color: string; label: string; line?: boolean }) {
  return (
    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
      {line ? (
        <span style={{ width: 14, height: 2, background: color, position: "relative" }}>
          <span style={{ position: "absolute", left: 3, top: -3, width: 8, height: 8, borderRadius: 4, background: color }} />
        </span>
      ) : (
        <span style={{ width: 10, height: 10, borderRadius: 2, background: color }} />
      )}
      {label}
    </span>
  );
}

const toggleBtn: React.CSSProperties = {
  padding: "3px 9px",
  fontSize: 11,
  borderRadius: 6,
  cursor: "pointer",
  border: "1px solid var(--border)",
  background: "transparent",
  color: "var(--text-muted)",
};

export default function PortVolumeChart({ portId, days }: { portId: number; days: number }) {
  const [data, setData] = useState<PortVolumesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [showTable, setShowTable] = useState(false);
  const [showExternal, setShowExternal] = useState(true);
  const windowDays = Math.max(days, 7);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    getPortVolumes(portId, windowDays)
      .then((resp) => !cancelled && setData(resp))
      .catch(() => !cancelled && setData(null))
      .finally(() => !cancelled && setLoading(false));
    return () => {
      cancelled = true;
    };
  }, [portId, windowDays]);

  const rows: ChartRow[] = useMemo(
    () =>
      (data?.series ?? []).map((d) => ({
        ...d,
        discharged_neg: -d.discharged_bbl,
        ext_discharged_neg: d.ext_discharged_bbl === null || d.ext_discharged_bbl === undefined ? null : -d.ext_discharged_bbl,
      })),
    [data],
  );
  const blind = useMemo(() => blindRuns(data?.series ?? []), [data]);
  const s = data?.summary;
  const ext = data?.external ?? null;
  const hasEvents = !!s && s.calls_seen > 0;
  const hasExternal = rows.some((r) => (r.ext_loaded_bbl ?? 0) > 0 || (r.ext_discharged_bbl ?? 0) > 0);
  const drawExternal = hasExternal && showExternal;

  return (
    <div data-testid="port-volume-chart">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8, flexWrap: "wrap", marginBottom: 8 }}>
        <div style={{ fontSize: 13, fontWeight: 600 }}>🛢️ Barrels Loaded &amp; Discharged per Day ({windowDays}d)</div>
        {(hasEvents || hasExternal) && (
          <div style={{ display: "flex", gap: 6 }}>
            {hasExternal && (
              <button type="button" style={toggleBtn} onClick={() => setShowExternal((v) => !v)}>
                {showExternal ? "Hide PortWatch" : "Show PortWatch"}
              </button>
            )}
            <button type="button" style={toggleBtn} onClick={() => setShowTable((v) => !v)}>
              {showTable ? "Show chart" : "Show table"}
            </button>
          </div>
        )}
      </div>

      {loading ? (
        <div style={{ height: 200, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <div className="loading-spinner" />
        </div>
      ) : !data || !s ? (
        <EmptyNote text="Could not load cargo volumes for this port." />
      ) : !hasEvents && !hasExternal ? (
        <EmptyNote
          text={`No loading or discharge seen at ${data.port_name} in the last ${data.days} days, by us${ext ? " or by IMF PortWatch" : ""}. Either no tanker changed draft here, or AIS feeds do not reach this port.`}
        />
      ) : (
        <>
          <div data-testid="port-volume-summary" style={{ display: "flex", gap: 16, flexWrap: "wrap", fontSize: 12, marginBottom: 8 }}>
            <Kpi label="Loaded (ours)" value={`${formatBarrels(s.loaded_bbl)} bbl`} sub={`${s.loading_events} ships`} />
            <Kpi label="Discharged (ours)" value={`${formatBarrels(s.discharged_bbl)} bbl`} sub={`${s.discharge_events} ships`} />
            <Kpi
              label="Port calls seen"
              value={`${s.calls_seen}`}
              sub={`${s.loading_events + s.discharge_events} with a cargo change`}
            />
            <Kpi label="Port role (ours)" value={ROLE_LABEL[s.role]} />
            {s.blind_days > 0 && (
              <Kpi
                label="Blind days"
                value={`${s.blind_days}`}
                sub={
                  data?.tracked_since === null
                    ? "no tanker tracked at this port in this range"
                    : data?.tracked_since && data.tracked_since > (data.series[0]?.date ?? "")
                      ? `first tanker tracked here ${data.tracked_since}; earlier zeros mean not seen`
                      : "our zeros there mean not seen"
                }
              />
            )}
          </div>

          {showTable ? (
            <VolumeTable rows={rows} withExternal={hasExternal} />
          ) : (
            <>
              <div style={{ display: "flex", gap: 14, flexWrap: "wrap", fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
                <LegendSwatch color={LOADED_COLOR} label="Loaded, ours (above zero)" />
                <LegendSwatch color={DISCHARGED_COLOR} label="Discharged, ours (below zero)" />
                {drawExternal && <LegendSwatch line color={EXT_LOADED_COLOR} label="Export, PortWatch" />}
                {drawExternal && <LegendSwatch line color={EXT_DISCHARGED_COLOR} label="Import, PortWatch" />}
                {blind.length > 0 && <LegendSwatch color="rgba(239,68,68,0.35)" label="Our tracker blind" />}
              </div>
              <ResponsiveContainer width="100%" height={240}>
                <ComposedChart data={rows} stackOffset="sign" margin={{ top: 8, right: 12, left: 0, bottom: 4 }} barCategoryGap="20%">
                  <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                  {blind.map((r) => (
                    <ReferenceArea key={r.from} x1={r.from} x2={r.to} fill={BLIND_COLOR} fillOpacity={0.15} stroke="none" ifOverflow="hidden" />
                  ))}
                  <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} tickFormatter={(d: string) => d.slice(5)} minTickGap={16} />
                  <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} tickFormatter={(v: number) => formatBarrels(v)} width={48} />
                  <ReferenceLine y={0} stroke="rgba(148, 163, 184, 0.5)" />
                  <RechartsTooltip content={<VolumeTooltip showExternal={drawExternal} />} cursor={{ fill: "rgba(148, 163, 184, 0.08)" }} />
                  <Bar dataKey="loaded_bbl" name="Loaded" stackId="v" fill={LOADED_COLOR} radius={[4, 4, 0, 0]} isAnimationActive={false} />
                  <Bar dataKey="discharged_neg" name="Discharged" stackId="v" fill={DISCHARGED_COLOR} radius={[0, 0, 4, 4]} isAnimationActive={false} />
                  {drawExternal && (
                    <Line
                      dataKey="ext_loaded_bbl"
                      name="PortWatch export"
                      stroke={EXT_LOADED_COLOR}
                      strokeWidth={2}
                      dot={{ r: 4, strokeWidth: 2, stroke: "var(--bg-card)", fill: EXT_LOADED_COLOR }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  )}
                  {drawExternal && (
                    <Line
                      dataKey="ext_discharged_neg"
                      name="PortWatch import"
                      stroke={EXT_DISCHARGED_COLOR}
                      strokeWidth={2}
                      dot={{ r: 4, strokeWidth: 2, stroke: "var(--bg-card)", fill: EXT_DISCHARGED_COLOR }}
                      connectNulls={false}
                      isAnimationActive={false}
                    />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </>
          )}

          <ExternalComparison external={ext} />

          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 6 }}>
            Ours: each port call (berth and anchorage zones) compares the tanker&apos;s draft before arrival with the draft reported
            after it sailed; deeper means it loaded. An empty tanker carries ballast water (sea water that keeps it stable), which is not
            counted as oil. Barrels are estimates, counted on the departure day. The last 5 days can still rise, as many crews report
            the new draft late.
            {ext && ` PortWatch is the IMF's own estimate from satellite AIS (tonnes, converted at ${ext.barrels_per_tonne} bbl/t): a second opinion, not official statistics.`}
          </div>
        </>
      )}
    </div>
  );
}

function ExternalComparison({ external }: { external: PortVolumesExternal | null }) {
  if (!external) {
    return <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 8 }}>No IMF PortWatch match for this port.</div>;
  }
  const c = external.comparison;
  return (
    <div
      data-testid="port-volume-comparison"
      style={{ marginTop: 8, padding: "8px 10px", borderRadius: 8, background: "rgba(15,23,42,0.4)", fontSize: 12 }}
    >
      <div style={{ fontWeight: 600, marginBottom: 4 }}>
        Ours vs IMF PortWatch{external.portname ? ` (${external.portname})` : ""}
      </div>
      {c ? (
        <>
          <div style={{ color: "var(--text-muted)", marginBottom: 4 }}>
            {c.from} to {c.to}: {c.days} day{c.days === 1 ? "" : "s"} both sources cover (our blind days left out)
          </div>
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap" }}>
            <Kpi
              label="Loaded vs export"
              value={`${formatBarrels(c.ours_loaded_bbl)} vs ${formatBarrels(c.ext_loaded_bbl)} bbl`}
              sub={`ours = ${formatRatio(c.loaded_ratio)} of PortWatch`}
            />
            <Kpi
              label="Discharged vs import"
              value={`${formatBarrels(c.ours_discharged_bbl)} vs ${formatBarrels(c.ext_discharged_bbl)} bbl`}
              sub={`ours = ${formatRatio(c.discharged_ratio)} of PortWatch`}
            />
            <Kpi
              label="Port calls, ours vs PortWatch"
              value={`${c.ours_calls_seen} vs ${c.ext_tanker_calls}`}
              sub={`we saw ${formatRatio(c.ext_tanker_calls > 0 ? c.ours_calls_seen / c.ext_tanker_calls : null)} of them`}
            />
          </div>
        </>
      ) : (
        <div style={{ color: "var(--text-muted)" }}>No overlapping days yet.</div>
      )}
      <div style={{ color: "var(--text-muted)", marginTop: 4, fontSize: 11 }}>
        {external.latest_date
          ? `PortWatch data runs to ${external.latest_date}; it is published about a week late, so recent days show only our estimate.`
          : "PortWatch data has not been fetched yet."}
      </div>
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

const bblCell = (v: number | null | undefined) => (v === null || v === undefined ? "—" : Math.round(v).toLocaleString());

function VolumeTable({ rows, withExternal }: { rows: ChartRow[]; withExternal: boolean }) {
  const shown = rows.filter(
    (r) =>
      r.calls_seen > 0 ||
      r.coverage === "blind" ||
      (withExternal && ((r.ext_loaded_bbl ?? 0) > 0 || (r.ext_discharged_bbl ?? 0) > 0)),
  );
  return (
    <div style={{ maxHeight: 240, overflowY: "auto" }}>
      <table className="data-table" style={{ width: "100%", fontSize: 12 }}>
        <thead>
          <tr>
            <th>Date</th>
            <th style={{ textAlign: "right" }}>Loaded, ours (bbl)</th>
            <th style={{ textAlign: "right" }}>Discharged, ours (bbl)</th>
            <th style={{ textAlign: "right" }}>Calls seen</th>
            {withExternal && <th style={{ textAlign: "right" }}>Export, PortWatch (bbl)</th>}
            {withExternal && <th style={{ textAlign: "right" }}>Import, PortWatch (bbl)</th>}
            <th>Our coverage</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((r) => (
            <tr key={r.date}>
              <td>{r.date}</td>
              <td style={{ textAlign: "right" }}>{bblCell(r.loaded_bbl)}</td>
              <td style={{ textAlign: "right" }}>{bblCell(r.discharged_bbl)}</td>
              <td style={{ textAlign: "right" }}>{r.calls_seen}</td>
              {withExternal && <td style={{ textAlign: "right" }}>{bblCell(r.ext_loaded_bbl)}</td>}
              {withExternal && <td style={{ textAlign: "right" }}>{bblCell(r.ext_discharged_bbl)}</td>}
              <td>{r.coverage}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
