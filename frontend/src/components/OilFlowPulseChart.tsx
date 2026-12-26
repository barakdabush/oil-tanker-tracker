"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import BargesHiddenNote from "@/components/BargesHiddenNote";
import { getApiUrl } from "@/lib/config";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Area = dynamic(() => import("recharts").then((m) => m.Area), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

type FlowStatus = "normal" | "elevated" | "tightening" | "disrupted" | "low_data";

interface OilFlowHeadline {
  estimated_oil_moved_24h_mbbl: number;
  baseline_30d_mbbl_d: number | null;
  baseline_days: number;
  delta_vs_30d_pct: number | null;
  status: FlowStatus;
  laden_transits_24h: number;
  ballast_transits_24h: number;
  unknown_transits_24h: number;
  laden_share_pct: number | null;
  coverage_pct: number | null;
  floating_storage_vessels: number;
  floating_storage_mbbl: number;
  in_transit_laden_vessels: number;
  in_transit_laden_mbbl: number;
}

interface ChokepointFlowRow {
  chokepoint_id: number;
  name: string;
  laden_mbbl_24h: number;
  laden_mbbl_7d_avg: number | null;
  baseline_30d_mbbl_d: number | null;
  baseline_days: number;
  delta_vs_30d_pct: number | null;
  status: FlowStatus;
  laden_vessels_24h: number;
  ballast_vessels_24h: number;
  unknown_vessels_24h: number;
  coverage_pct: number | null;
}

interface DailyFeaturePoint {
  date: string;
  is_partial_day: boolean;
  laden_mbbl: number;
  laden_transits: number;
  ballast_transits: number;
  unknown_transits: number;
  total_transits: number;
  laden_share_pct: number | null;
  coverage_pct: number | null;
  avg_laden_dwt_kt: number | null;
  cargo_events_mbbl: number;
  floating_storage_vessels: number | null;
  dark_vessels: number | null;
  brent_close: number | null;
}

interface OilFlowPulseResponse {
  as_of: string;
  days: number;
  chokepoint_id: number | null;
  headline: OilFlowHeadline;
  chokepoints: ChokepointFlowRow[];
  daily_series: DailyFeaturePoint[];
  /** The first day with the present cargo calculation; null when the series has no such step. */
  calculation_changed_at?: string | null;
  barges_hidden_from?: string | null;
}

type FeatureKey =
  | "laden_mbbl"
  | "laden_transits"
  | "ballast_transits"
  | "laden_share_pct"
  | "total_transits"
  | "avg_laden_dwt_kt"
  | "cargo_events_mbbl"
  | "floating_storage_vessels"
  | "dark_vessels";

interface FeatureDef {
  key: FeatureKey;
  label: string;
  shortLabel: string;
  unit: string;
  color: string;
  chartType: "area" | "bar";
  description: string;
  format: (v: number) => string;
}

const FEATURES: FeatureDef[] = [
  {
    key: "laden_mbbl",
    label: "Estimated Oil Moved (M bbl / day)",
    shortLabel: "Oil Moved (M bbl)",
    unit: "M bbl",
    color: "#06b6d4",
    chartType: "area",
    description: "Deduplicated commercial laden tanker barrels crossing tracked chokepoints per UTC day.",
    format: (v) => `${v.toFixed(2)}M bbl`,
  },
  {
    key: "laden_transits",
    label: "Laden Tankers / Day",
    shortLabel: "Laden Ships",
    unit: "ships",
    color: "#10b981",
    chartType: "bar",
    description: "Unique commercial tankers classified as laden (full) transiting chokepoints per day.",
    format: (v) => `${Math.round(v)} ships`,
  },
  {
    key: "ballast_transits",
    label: "Ballast (Empty) Tankers / Day",
    shortLabel: "Ballast Ships",
    unit: "ships",
    color: "#3b82f6",
    chartType: "bar",
    description: "Unique commercial tankers classified as ballast (empty) transiting chokepoints per day.",
    format: (v) => `${Math.round(v)} ships`,
  },
  {
    key: "laden_share_pct",
    label: "Laden Share (%)",
    shortLabel: "Laden %",
    unit: "%",
    color: "#34d399",
    chartType: "area",
    description: "Percentage of classified commercial transits carrying cargo (laden / (laden + ballast)).",
    format: (v) => `${v.toFixed(1)}%`,
  },
  {
    key: "total_transits",
    label: "Total Commercial Transits / Day",
    shortLabel: "Total Transits",
    unit: "ships",
    color: "#818cf8",
    chartType: "bar",
    description: "All deduplicated commercial tanker chokepoint transits per day (laden + ballast + unknown).",
    format: (v) => `${Math.round(v)} ships`,
  },
  {
    key: "avg_laden_dwt_kt",
    label: "Avg Laden Tanker Size (k DWT)",
    shortLabel: "Avg Size (k DWT)",
    unit: "k DWT",
    color: "#f59e0b",
    chartType: "area",
    description: "Average deadweight tonnage (thousands of metric tons) of laden tankers transiting each day. Ships with no published size are estimated.",
    format: (v) => `${v.toFixed(1)}k DWT`,
  },
  {
    key: "cargo_events_mbbl",
    label: "Port Cargo Activity (M bbl / day)",
    shortLabel: "Port Load/Unload",
    unit: "M bbl",
    color: "#22d3ee",
    chartType: "bar",
    description: "Estimated barrels from detected port loading and unloading draft-change events.",
    format: (v) => `${v.toFixed(2)}M bbl`,
  },
  {
    key: "floating_storage_vessels",
    label: "Floating Storage Tankers (≥7d)",
    shortLabel: "Floating Storage",
    unit: "ships",
    color: "#a855f7",
    chartType: "area",
    description: "Daily snapshot count of laden tankers held stationary for 7+ days.",
    format: (v) => `${Math.round(v)} ships`,
  },
  {
    key: "dark_vessels",
    label: "Dark / AIS-Off Tankers",
    shortLabel: "Dark Ships",
    unit: "ships",
    color: "#ef4444",
    chartType: "area",
    description: "Daily snapshot count of tracked tankers with AIS dark gaps (>6h).",
    format: (v) => `${Math.round(v)} ships`,
  },
];

const STATUS_STYLE: Record<FlowStatus, { label: string; color: string; bg: string; border: string }> = {
  normal: { label: "Normal", color: "#34d399", bg: "rgba(16,185,129,0.14)", border: "rgba(16,185,129,0.4)" },
  elevated: { label: "Elevated Flow", color: "#38bdf8", bg: "rgba(56,189,248,0.14)", border: "rgba(56,189,248,0.4)" },
  tightening: { label: "Tightening", color: "#fbbf24", bg: "rgba(245,158,11,0.15)", border: "rgba(245,158,11,0.42)" },
  disrupted: { label: "Disrupted", color: "#f87171", bg: "rgba(239,68,68,0.16)", border: "rgba(239,68,68,0.45)" },
  low_data: { label: "Building Baseline", color: "#94a3b8", bg: "rgba(148,163,184,0.14)", border: "rgba(148,163,184,0.35)" },
};

export default function OilFlowPulseChart() {
  const [data, setData] = useState<OilFlowPulseResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [mounted, setMounted] = useState(false);

  const [days, setDays] = useState<14 | 30 | 90>(30);
  const [chokepointId, setChokepointId] = useState<number | null>(null);
  const [selectedFeature, setSelectedFeature] = useState<FeatureKey>("laden_mbbl");
  const [overlayBrent, setOverlayBrent] = useState<boolean>(true);
  const [showChokepoints, setShowChokepoints] = useState<boolean>(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    const API = getApiUrl();
    const qs = new URLSearchParams({ days: String(days) });
    if (chokepointId !== null) qs.set("chokepoint_id", String(chokepointId));

    fetch(`${API}/api/analytics/oil-flow-pulse?${qs.toString()}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((json: OilFlowPulseResponse | null) => {
        if (!cancelled) {
          setData(json);
          setLoading(false);
        }
      })
      .catch(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [days, chokepointId]);

  const featureDef = useMemo(
    () => FEATURES.find((f) => f.key === selectedFeature) || FEATURES[0],
    [selectedFeature]
  );

  // Average of completed UTC days for the currently selected feature (for the reference line)
  const completedAvg = useMemo(() => {
    if (!data?.daily_series?.length) return null;
    const vals = data.daily_series
      .filter((d) => !d.is_partial_day)
      .map((d) => d[selectedFeature])
      .filter((v): v is number => typeof v === "number" && Number.isFinite(v) && (selectedFeature === "laden_mbbl" ? v > 0 : true));
    if (vals.length === 0) return null;
    return vals.reduce((a, b) => a + b, 0) / vals.length;
  }, [data, selectedFeature]);

  const hasBrent = useMemo(
    () => Boolean(data?.daily_series?.some((d) => d.brent_close != null)),
    [data]
  );

  const headline = data?.headline;
  const changedAt = selectedFeature === "laden_mbbl" ? data?.calculation_changed_at : null;
  const bargesHiddenFrom = selectedFeature === "dark_vessels" ? data?.barges_hidden_from : null;
  const st = STATUS_STYLE[headline?.status ?? "low_data"];
  const selectedCpName =
    chokepointId == null
      ? "All Tracked Chokepoints"
      : data?.chokepoints.find((c) => c.chokepoint_id === chokepointId)?.name || "Selected Chokepoint";

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }}>
      <div
        className="panel-header"
        style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 10 }}
      >
        <div>
          <h3 style={{ margin: 0 }}>🛢️ Seaborne Oil Flow Pulse & Daily Feature Explorer</h3>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
            {selectedCpName} · Commercial tankers (≥120m) deduplicated per strait · X = Days, Y = Selected Feature
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          {([14, 30, 90] as const).map((w) => (
            <button
              key={w}
              type="button"
              onClick={() => setDays(w)}
              style={{
                padding: "4px 10px",
                fontSize: 12,
                fontWeight: 600,
                borderRadius: 6,
                border: "1px solid var(--border)",
                background: days === w ? "rgba(6, 182, 212, 0.2)" : "transparent",
                color: days === w ? "#22d3ee" : "var(--text-muted)",
                cursor: "pointer",
              }}
            >
              {w}d
            </button>
          ))}
        </div>
      </div>

      <div className="panel-body">
        {/* 1-Parameter Headline Strip */}
        {headline && (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))",
              gap: 12,
              marginBottom: 18,
            }}
          >
            {/* Primary Single Parameter */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 10,
                background: "rgba(6, 182, 212, 0.08)",
                border: "1px solid rgba(6, 182, 212, 0.3)",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                <span style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "#22d3ee", letterSpacing: 0.4 }}>
                  Oil Moved (Last 24h)
                </span>
                <span
                  style={{
                    fontSize: 10.5,
                    fontWeight: 700,
                    padding: "2px 8px",
                    borderRadius: 999,
                    background: st.bg,
                    color: st.color,
                    border: `1px solid ${st.border}`,
                  }}
                >
                  {st.label}
                </span>
              </div>
              <div style={{ fontSize: 28, fontWeight: 800, marginTop: 4, fontVariantNumeric: "tabular-nums" }}>
                {headline.estimated_oil_moved_24h_mbbl.toFixed(1)}{" "}
                <span style={{ fontSize: 13, fontWeight: 600, color: "var(--text-muted)" }}>M bbl</span>
              </div>
              <div style={{ fontSize: 11.5, marginTop: 4, color: "var(--text-muted)" }}>
                {headline.delta_vs_30d_pct != null && headline.baseline_30d_mbbl_d != null ? (
                  <>
                    <strong style={{ color: headline.delta_vs_30d_pct < 0 ? "#f87171" : "#34d399" }}>
                      {headline.delta_vs_30d_pct >= 0 ? "+" : ""}
                      {headline.delta_vs_30d_pct.toFixed(1)}%
                    </strong>{" "}
                    vs {headline.baseline_days}d avg ({headline.baseline_30d_mbbl_d.toFixed(1)}M/d)
                  </>
                ) : (
                  "Building 30d baseline"
                )}
              </div>
            </div>

            {/* Laden vs Ballast Split */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 10,
                background: "rgba(15, 23, 42, 0.45)",
                border: "1px solid var(--border)",
              }}
            >
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--text-muted)" }}>
                Laden vs Ballast (24h)
              </div>
              <div style={{ fontSize: 22, fontWeight: 800, marginTop: 4, color: "#34d399", fontVariantNumeric: "tabular-nums" }}>
                {headline.laden_share_pct != null ? `${headline.laden_share_pct.toFixed(0)}% Laden` : "—"}
              </div>
              <div style={{ fontSize: 11.5, marginTop: 4, color: "var(--text-muted)" }}>
                <strong style={{ color: "#10b981" }}>{headline.laden_transits_24h}</strong> laden ·{" "}
                <strong style={{ color: "#60a5fa" }}>{headline.ballast_transits_24h}</strong> ballast
                {headline.coverage_pct != null ? ` · ${headline.coverage_pct.toFixed(0)}% classified` : ""}
              </div>
            </div>

            {/* Floating Storage */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 10,
                background: "rgba(15, 23, 42, 0.45)",
                border: "1px solid var(--border)",
              }}
            >
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--text-muted)" }}>
                Floating Storage (≥7d)
              </div>
              <div style={{ fontSize: 22, fontWeight: 800, marginTop: 4, color: "#c084fc", fontVariantNumeric: "tabular-nums" }}>
                {headline.floating_storage_mbbl.toFixed(1)}{" "}
                <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>M bbl</span>
              </div>
              <div style={{ fontSize: 11.5, marginTop: 4, color: "var(--text-muted)" }}>
                <strong>{headline.floating_storage_vessels}</strong> laden tankers stationary ≥7 days
              </div>
            </div>

            {/* Laden Underway Now */}
            <div
              style={{
                padding: "14px 16px",
                borderRadius: 10,
                background: "rgba(15, 23, 42, 0.45)",
                border: "1px solid var(--border)",
              }}
            >
              <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--text-muted)" }}>
                Laden Underway Now
              </div>
              <div style={{ fontSize: 22, fontWeight: 800, marginTop: 4, color: "#f8fafc", fontVariantNumeric: "tabular-nums" }}>
                {headline.in_transit_laden_mbbl.toFixed(1)}{" "}
                <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>M bbl</span>
              </div>
              <div style={{ fontSize: 11.5, marginTop: 4, color: "var(--text-muted)" }}>
                <strong>{headline.in_transit_laden_vessels}</strong> laden commercial tankers at sea
              </div>
            </div>
          </div>
        )}

        {/* Unified Feature Selector Controls */}
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: 10,
            alignItems: "center",
            justifyContent: "space-between",
            marginBottom: 10,
            padding: "10px 12px",
            borderRadius: 8,
            background: "rgba(15, 23, 42, 0.4)",
            border: "1px solid var(--border)",
          }}
        >
          <div style={{ display: "flex", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
            <label style={{ fontSize: 11.5, fontWeight: 700, color: "var(--text-muted)", marginRight: 4 }}>
              Y-Axis Feature:
            </label>
            <select
              aria-label="Select daily feature"
              value={selectedFeature}
              onChange={(e) => setSelectedFeature(e.target.value as FeatureKey)}
              style={{
                padding: "5px 10px",
                fontSize: 12.5,
                fontWeight: 600,
                borderRadius: 6,
                background: "#0f172a",
                color: "#f8fafc",
                border: "1px solid rgba(148,163,184,0.3)",
                cursor: "pointer",
              }}
            >
              {FEATURES.map((f) => (
                <option key={f.key} value={f.key}>
                  {f.label}
                </option>
              ))}
            </select>

            <select
              aria-label="Filter by chokepoint"
              value={chokepointId == null ? "" : String(chokepointId)}
              onChange={(e) => setChokepointId(e.target.value ? Number(e.target.value) : null)}
              style={{
                padding: "5px 10px",
                fontSize: 12.5,
                fontWeight: 600,
                borderRadius: 6,
                background: "#0f172a",
                color: "#f8fafc",
                border: "1px solid rgba(148,163,184,0.3)",
                cursor: "pointer",
              }}
            >
              <option value="">All Chokepoints</option>
              {(data?.chokepoints || []).map((cp) => (
                <option key={cp.chokepoint_id} value={String(cp.chokepoint_id)}>
                  {cp.name}
                </option>
              ))}
            </select>
          </div>

          {hasBrent && (
            <label
              style={{
                display: "flex",
                alignItems: "center",
                gap: 6,
                fontSize: 12,
                color: "#fbbf24",
                cursor: "pointer",
                userSelect: "none",
              }}
            >
              <input
                type="checkbox"
                checked={overlayBrent}
                onChange={(e) => setOverlayBrent(e.target.checked)}
              />
              Overlay Brent ($/bbl)
            </label>
          )}
        </div>

        <div style={{ fontSize: 11.5, color: "var(--text-muted)", marginBottom: 10 }}>
          {featureDef.description}
          {completedAvg != null && (
            <>
              {" "}
              · Period avg (completed days):{" "}
              <strong style={{ color: featureDef.color }}>{featureDef.format(completedAvg)}</strong>
            </>
          )}
        </div>

        {/* Unified Daily Feature Chart (X = Days, Y = Chosen Feature) */}
        <div className="chart-container" style={{ height: 310 }}>
          {loading ? (
            <div style={{ textAlign: "center", padding: 80, color: "var(--text-muted)", fontSize: 13 }}>
              Loading oil flow pulse…
            </div>
          ) : !data?.daily_series?.length ? (
            <div style={{ textAlign: "center", padding: 80, color: "var(--text-muted)", fontSize: 13 }}>
              No daily chokepoint data available yet.
            </div>
          ) : (
            mounted && (
              <ResponsiveContainer width="100%" height={300}>
                <ComposedChart data={data.daily_series} margin={{ top: 8, right: 16, left: 4, bottom: 4 }}>
                  <defs>
                    <linearGradient id="featureAreaGrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor={featureDef.color} stopOpacity={0.35} />
                      <stop offset="95%" stopColor={featureDef.color} stopOpacity={0.02} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#2a3548" />
                  <XAxis
                    dataKey="date"
                    tick={{ fill: "#94a3b8", fontSize: 11 }}
                    tickFormatter={(v: string) => v.slice(5)}
                    stroke="#2a3548"
                  />
                  <YAxis
                    yAxisId="left"
                    tick={{ fill: "#94a3b8", fontSize: 11 }}
                    stroke="#2a3548"
                    tickFormatter={(v: number) =>
                      featureDef.unit === "%" ? `${v}%` : featureDef.unit === "M bbl" ? `${v}M` : String(v)
                    }
                  />
                  {overlayBrent && hasBrent && (
                    <YAxis
                      yAxisId="right"
                      orientation="right"
                      domain={["auto", "auto"]}
                      tick={{ fill: "#fbbf24", fontSize: 11 }}
                      stroke="#2a3548"
                      tickFormatter={(v: number) => `$${v}`}
                    />
                  )}
                  <RechartsTooltip
                    contentStyle={{
                      background: "#0f172a",
                      border: "1px solid #2a3548",
                      borderRadius: 8,
                      color: "#f1f5f9",
                      fontSize: 12,
                    }}
                    labelFormatter={(label: unknown) => {
                      const d = String(label);
                      const pt = data.daily_series.find((p) => p.date === d);
                      return pt?.is_partial_day ? `${d} (Today · Partial UTC day)` : d;
                    }}
                    formatter={(value: unknown, name: unknown) => {
                      if (value == null) return ["—", String(name)];
                      const num = Number(value);
                      if (String(name) === "Brent ($/bbl)") return [`$${num.toFixed(2)}`, "Brent ($/bbl)"];
                      return [featureDef.format(num), featureDef.shortLabel];
                    }}
                  />
                  {completedAvg != null && (
                    <ReferenceLine
                      yAxisId="left"
                      y={completedAvg}
                      stroke={featureDef.color}
                      strokeDasharray="4 4"
                      strokeOpacity={0.7}
                    />
                  )}
                  {changedAt && (
                    <ReferenceLine yAxisId="left" x={changedAt.slice(0, 10)} stroke="#94a3b8" strokeDasharray="2 3" />
                  )}
                  {bargesHiddenFrom && (
                    <ReferenceLine yAxisId="left" x={bargesHiddenFrom} stroke="#94a3b8" strokeDasharray="2 3" />
                  )}
                  {featureDef.chartType === "bar" ? (
                    <Bar
                      yAxisId="left"
                      dataKey={selectedFeature}
                      name={featureDef.shortLabel}
                      fill={featureDef.color}
                      fillOpacity={0.82}
                      radius={[3, 3, 0, 0]}
                    />
                  ) : (
                    <Area
                      yAxisId="left"
                      type="monotone"
                      dataKey={selectedFeature}
                      name={featureDef.shortLabel}
                      stroke={featureDef.color}
                      strokeWidth={2.2}
                      fill="url(#featureAreaGrad)"
                      connectNulls
                    />
                  )}
                  {overlayBrent && hasBrent && (
                    <Line
                      yAxisId="right"
                      type="monotone"
                      dataKey="brent_close"
                      name="Brent ($/bbl)"
                      stroke="#fbbf24"
                      strokeWidth={1.8}
                      dot={false}
                      connectNulls
                    />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            )
          )}
        </div>

        {changedAt && (
          <p data-testid="oil-flow-pulse-changed" style={{ margin: "8px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
            Dotted line, {new Date(changedAt).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}: from here we
            work out the cargo of a loaded ship in a new way. Earlier passages keep their old numbers, so a jump at this line,
            and a difference from the 30-day average soon after it, can come from the new calculation.
          </p>
        )}

        <BargesHiddenNote from={bargesHiddenFrom} />

        {/* Per-Chokepoint Collapsible Breakdown */}
        {data && data.chokepoints.length > 0 && (
          <div style={{ marginTop: 12 }}>
            <button
              type="button"
              onClick={() => setShowChokepoints((v) => !v)}
              style={{
                padding: "5px 10px",
                fontSize: 12,
                fontWeight: 600,
                borderRadius: 6,
                border: "1px solid var(--border)",
                background: "transparent",
                color: "var(--text-secondary)",
                cursor: "pointer",
              }}
            >
              {showChokepoints
                ? `Hide Chokepoint Breakdown (${data.chokepoints.length}) ▲`
                : `By Chokepoint (${data.chokepoints.length}) ▼`}
            </button>
            {showChokepoints && (
              <div style={{ marginTop: 10, overflowX: "auto" }}>
                <table className="data-table" style={{ fontSize: 12 }}>
                  <thead>
                    <tr>
                      <th>Chokepoint</th>
                      <th>24h Oil Moved</th>
                      <th>30d Avg / Day</th>
                      <th>vs 30d</th>
                      <th>Laden / Ballast (24h)</th>
                      <th>Classified</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.chokepoints.map((cp) => {
                      const isSel = chokepointId === cp.chokepoint_id;
                      const cpSt = STATUS_STYLE[cp.status];
                      return (
                        <tr
                          key={cp.chokepoint_id}
                          onClick={() => setChokepointId(isSel ? null : cp.chokepoint_id)}
                          style={{
                            cursor: "pointer",
                            background: isSel ? "rgba(6, 182, 212, 0.12)" : undefined,
                          }}
                        >
                          <td style={{ fontWeight: isSel ? 700 : 600, color: isSel ? "#22d3ee" : undefined }}>
                            {cp.name}
                          </td>
                          <td style={{ fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                            {cp.laden_mbbl_24h.toFixed(2)}M bbl
                          </td>
                          <td style={{ color: "var(--text-muted)", fontVariantNumeric: "tabular-nums" }}>
                            {cp.baseline_30d_mbbl_d != null ? `${cp.baseline_30d_mbbl_d.toFixed(2)}M` : "—"}
                          </td>
                          <td style={{ fontVariantNumeric: "tabular-nums" }}>
                            {cp.delta_vs_30d_pct != null ? (
                              <span style={{ color: cpSt.color, fontWeight: 700 }}>
                                {cp.delta_vs_30d_pct >= 0 ? "+" : ""}
                                {cp.delta_vs_30d_pct.toFixed(1)}%
                              </span>
                            ) : (
                              <span style={{ color: "var(--text-muted)" }}>—</span>
                            )}
                          </td>
                          <td style={{ fontVariantNumeric: "tabular-nums" }}>
                            <span style={{ color: "#10b981", fontWeight: 600 }}>{cp.laden_vessels_24h}L</span>
                            {" / "}
                            <span style={{ color: "#60a5fa", fontWeight: 600 }}>{cp.ballast_vessels_24h}B</span>
                            {cp.unknown_vessels_24h > 0 && (
                              <span style={{ color: "var(--text-muted)" }}> · {cp.unknown_vessels_24h}?</span>
                            )}
                          </td>
                          <td style={{ color: "var(--text-muted)", fontVariantNumeric: "tabular-nums" }}>
                            {cp.coverage_pct != null ? `${cp.coverage_pct.toFixed(0)}%` : "—"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
