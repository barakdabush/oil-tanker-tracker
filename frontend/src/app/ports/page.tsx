"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import type {
  CargoEvent,
  PortCongestionItem,
  PortHistoryResponse,
  PortStatusLevel,
  PortsSummaryResponse,
  PortVesselsResponse,
} from "@/lib/types";
import {
  getPortActivity,
  getPortCongestion,
  getPortHistory,
  getPortsSummary,
  getPortVessels,
} from "@/lib/api";
import PortTrendChart from "@/components/PortTrendChart";
import PortVolumeChart from "@/components/PortVolumeChart";
import {
  formatDwtCompact,
  formatWaitHours,
  type PortSortKey,
} from "@/components/PortCongestionChart";
import { getStateReasonMeta } from "@/components/map/utils";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Area = dynamic(() => import("recharts").then((m) => m.Area), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const Legend = dynamic(() => import("recharts").then((m) => m.Legend), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const STATUS_META: Record<
  PortStatusLevel,
  { label: string; color: string; bg: string; border: string }
> = {
  congested: {
    label: "Congested",
    color: "#f87171",
    bg: "rgba(239, 68, 68, 0.16)",
    border: "rgba(239, 68, 68, 0.45)",
  },
  elevated: {
    label: "Elevated",
    color: "#fbbf24",
    bg: "rgba(245, 158, 11, 0.16)",
    border: "rgba(245, 158, 11, 0.45)",
  },
  normal: {
    label: "Normal",
    color: "#34d399",
    bg: "rgba(16, 185, 129, 0.14)",
    border: "rgba(16, 185, 129, 0.4)",
  },
  low_data: {
    label: "Low Data",
    color: "#94a3b8",
    bg: "rgba(148, 163, 184, 0.14)",
    border: "rgba(148, 163, 184, 0.35)",
  },
};

function formatBarrels(b: number | null | undefined): string {
  if (!b || b <= 0) return "—";
  if (b >= 1_000_000) return `${(b / 1_000_000).toFixed(2)}M bbl`;
  if (b >= 1_000) return `${(b / 1_000).toFixed(0)}K bbl`;
  return `${Math.round(b)} bbl`;
}

function formatDateShort(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return `${d.toLocaleString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })} UTC`;
}

function formatDeltaBadge(
  delta: number | null | undefined,
  deltaPct: number | null | undefined,
  baselineDays?: number
) {
  if (delta == null) {
    if (baselineDays != null && baselineDays < 4) {
      return (
        <span style={{ fontSize: 11, color: "var(--text-muted)" }} title="Need at least 4 past days for a 7-day baseline">
          Not enough history
        </span>
      );
    }
    return <span style={{ fontSize: 11, color: "var(--text-muted)" }}>—</span>;
  }
  const sign = delta > 0 ? "+" : "";
  const isUp = delta > 0;
  const isDown = delta < 0;
  const color = isUp ? "#f97316" : isDown ? "#34d399" : "var(--text-muted)";
  const pctStr = deltaPct != null ? ` (${sign}${deltaPct.toFixed(0)}%)` : "";
  const windowLabel =
    baselineDays != null && baselineDays > 0 && baselineDays < 7
      ? `vs ${baselineDays}d`
      : "vs 7d";
  return (
    <span style={{ fontSize: 11, fontWeight: 600, color, fontVariantNumeric: "tabular-nums" }}>
      {sign}
      {Math.round(delta)}
      {pctStr} {windowLabel}
    </span>
  );
}

function StatusBadge({ status }: { status?: PortStatusLevel }) {
  const key: PortStatusLevel = status && STATUS_META[status] ? status : "normal";
  const meta = STATUS_META[key];
  return (
    <span
      className="badge"
      style={{
        background: meta.bg,
        color: meta.color,
        border: `1px solid ${meta.border}`,
        fontWeight: 700,
        fontSize: 11,
        whiteSpace: "nowrap",
      }}
    >
      {meta.label}
    </span>
  );
}

function deriveFallbackStatus(p: PortCongestionItem): PortStatusLevel {
  if (p.status) return p.status;
  const total = p.total_count ?? p.berthed_count + p.anchored_waiting_count;
  if (total < 3) return "low_data";
  const wait = p.active_median_wait_hours ?? p.median_wait_hours ?? p.avg_wait_hours;
  if (p.anchored_waiting_count >= 5 && wait != null && wait >= 24) return "congested";
  if (p.anchored_waiting_count >= 3 && wait != null && wait >= 12) return "elevated";
  return "normal";
}

export default function PortsPage() {
  const [summary, setSummary] = useState<PortsSummaryResponse | null>(null);
  const [ports, setPorts] = useState<PortCongestionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [mounted, setMounted] = useState(false);

  const [regionFilter, setRegionFilter] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<"" | PortStatusLevel>("");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [sortBy, setSortBy] = useState<PortSortKey>("queue");

  const [selectedPort, setSelectedPort] = useState<PortCongestionItem | null>(null);
  const [historyDays, setHistoryDays] = useState<7 | 30 | 90>(30);
  const [portHistory, setPortHistory] = useState<PortHistoryResponse | null>(null);
  const [portVessels, setPortVessels] = useState<PortVesselsResponse | null>(null);
  const [portActivity, setPortActivity] = useState<CargoEvent[]>([]);
  const [loadingDetail, setLoadingDetail] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  const refreshAll = useCallback(async () => {
    setLoading(true);
    try {
      const sum = await getPortsSummary(14);
      if (sum && Array.isArray(sum.ports)) {
        setSummary(sum);
        setPorts(sum.ports);
        setLoading(false);
        return;
      }
    } catch {
      // Fall back below
    }
    try {
      const rows = await getPortCongestion({ limit: 150 });
      setSummary(null);
      setPorts(Array.isArray(rows) ? rows : []);
    } catch (err) {
      console.error("Failed to load port congestion", err);
      setSummary(null);
      setPorts([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  // Support deep-linking from Live Map via /ports?port_id=<id>
  useEffect(() => {
    if (ports.length === 0) return;
    const params = new URLSearchParams(window.location.search);
    const portIdParam = params.get("port_id");
    if (!portIdParam) return;
    const targetId = Number(portIdParam);
    if (!Number.isFinite(targetId)) return;
    const match = ports.find((p) => p.port_id === targetId);
    if (match) {
      setSelectedPort(match);
    }
  }, [ports]);

  // Load drill-down data when a port is selected
  useEffect(() => {
    if (!selectedPort) {
      setPortHistory(null);
      setPortVessels(null);
      setPortActivity([]);
      return;
    }
    let cancelled = false;
    setLoadingDetail(true);
    Promise.all([
      getPortHistory(selectedPort.port_id, historyDays).catch(() => null),
      getPortVessels(selectedPort.port_id, 100).catch(() => null),
      getPortActivity(selectedPort.port_id, 30).catch(() => []),
    ]).then(([hist, ves, act]) => {
      if (cancelled) return;
      setPortHistory(hist);
      setPortVessels(ves);
      setPortActivity(Array.isArray(act) ? act : []);
      setLoadingDetail(false);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedPort, historyDays]);

  const regions = useMemo(() => {
    const set = new Set<string>();
    for (const p of ports) {
      if (p.region) set.add(p.region);
    }
    return Array.from(set).sort();
  }, [ports]);

  const filteredSortedPorts = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const filtered = ports.filter((p) => {
      if (regionFilter && p.region !== regionFilter) return false;
      if (statusFilter && deriveFallbackStatus(p) !== statusFilter) return false;
      if (q) {
        const hay = `${p.name} ${p.country ?? ""} ${p.region ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const statusRank: Record<PortStatusLevel, number> = {
      congested: 0,
      elevated: 1,
      normal: 2,
      low_data: 3,
    };

    return filtered.sort((a, b) => {
      if (sortBy === "wait") {
        const wa = a.active_median_wait_hours ?? a.median_wait_hours ?? a.avg_wait_hours ?? -1;
        const wb = b.active_median_wait_hours ?? b.median_wait_hours ?? b.avg_wait_hours ?? -1;
        return wb - wa || b.anchored_waiting_count - a.anchored_waiting_count;
      }
      if (sortBy === "total") {
        const totA = a.total_count ?? a.berthed_count + a.anchored_waiting_count;
        const totB = b.total_count ?? b.berthed_count + b.anchored_waiting_count;
        return totB - totA;
      }
      if (sortBy === "fullness") {
        return (b.utilization_pct ?? -1) - (a.utilization_pct ?? -1);
      }
      if (sortBy === "dwt") {
        return (b.total_dwt_waiting ?? 0) - (a.total_dwt_waiting ?? 0);
      }
      // Default: prioritize status severity, then waiting queue size, then median wait
      return (
        statusRank[deriveFallbackStatus(a)] - statusRank[deriveFallbackStatus(b)] ||
        b.anchored_waiting_count - a.anchored_waiting_count ||
        (b.active_median_wait_hours ?? b.median_wait_hours ?? b.avg_wait_hours ?? -1) -
          (a.active_median_wait_hours ?? a.median_wait_hours ?? a.avg_wait_hours ?? -1)
      );
    });
  }, [ports, regionFilter, statusFilter, searchQuery, sortBy]);

  // Global KPIs: prefer server-computed /api/ports/summary, fallback gracefully to client calc
  const globalKpis = useMemo(() => {
    if (summary?.kpis) return summary.kpis;
    let totalWaiting = 0;
    let totalLongStay = 0;
    let totalBerthed = 0;
    let congested = 0;
    let elevated = 0;
    let normal = 0;
    let lowData = 0;
    const waits: number[] = [];
    for (const p of ports) {
      totalWaiting += p.anchored_waiting_count;
      totalLongStay += p.long_stay_count ?? 0;
      totalBerthed += p.berthed_count;
      const st = deriveFallbackStatus(p);
      if (st === "congested") congested++;
      else if (st === "elevated") elevated++;
      else if (st === "low_data") lowData++;
      else normal++;
      const w = p.active_median_wait_hours ?? p.median_wait_hours ?? p.avg_wait_hours;
      if (w != null && p.anchored_waiting_count > 0) waits.push(w);
    }
    waits.sort((a, b) => a - b);
    const medWait =
      waits.length > 0
        ? waits.length % 2 === 1
          ? waits[Math.floor(waits.length / 2)]
          : (waits[waits.length / 2 - 1] + waits[waits.length / 2]) / 2
        : null;
    return {
      active_ports_count: ports.length,
      congested_count: congested,
      elevated_count: elevated,
      normal_count: normal,
      low_data_count: lowData,
      total_waiting: totalWaiting,
      total_active_waiting: Math.max(0, totalWaiting - totalLongStay),
      total_long_stay: totalLongStay,
      total_berthed: totalBerthed,
      global_median_wait_hours: medWait,
      waiting_delta_7d: null,
      waiting_delta_pct_7d: null,
      berthed_delta_7d: null,
      berthed_delta_pct_7d: null,
      comparable_ports_count: 0,
      dwt_known_waiting_count: 0,
    };
  }, [summary, ports]);

  const globalStatus: PortStatusLevel =
    summary?.global_status ??
    (globalKpis.congested_count >= 4
      ? "congested"
      : globalKpis.congested_count >= 1 || globalKpis.elevated_count >= 4
      ? "elevated"
      : ports.length === 0
      ? "low_data"
      : "normal");

  const globalMeta = STATUS_META[globalStatus];
  const globalHeadline =
    summary?.headline ??
    (ports.length === 0
      ? "Loading worldwide oil port status..."
      : `${globalKpis.active_ports_count} active terminals · ${globalKpis.total_waiting} tankers waiting, ${globalKpis.total_berthed} berthed.`);

  const handleSelectPort = (port: PortCongestionItem) => {
    setSelectedPort(port);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("port_id", String(port.port_id));
      window.history.replaceState({}, "", url.toString());
    }
  };

  const handleCloseDetail = () => {
    setSelectedPort(null);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.delete("port_id");
      window.history.replaceState({}, "", url.toString());
    }
  };

  const drilldownHistorySeries = useMemo(() => {
    if (!portHistory?.series) return [];
    return portHistory.series.map((pt) => ({
      ...pt,
      typical_wait_hours: pt.median_wait_hours ?? pt.avg_wait_hours,
    }));
  }, [portHistory]);

  return (
    <>
      <div className="page-header" style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
        <div>
          <h2>⚓ Ports Intelligence</h2>
          <p>Worldwide oil terminal status, typical median wait times, and today vs. past-days trends</p>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search port or country..."
            aria-label="Search ports"
            style={{
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
              border: "1px solid var(--border)",
              borderRadius: 6,
              padding: "6px 10px",
              fontSize: 12,
              minWidth: 180,
            }}
          />

          <select
            value={regionFilter}
            onChange={(e) => setRegionFilter(e.target.value)}
            aria-label="Filter by region"
            style={{
              background: "var(--bg-secondary)",
              color: "var(--text-primary)",
              border: "1px solid var(--border)",
              borderRadius: 6,
              padding: "6px 10px",
              fontSize: 12,
            }}
          >
            <option value="">All Regions ({ports.length} ports)</option>
            {regions.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={refreshAll}
            disabled={loading}
            style={{
              background: "rgba(6, 182, 212, 0.14)",
              color: "var(--accent-cyan)",
              border: "1px solid rgba(6, 182, 212, 0.35)",
              borderRadius: 6,
              padding: "6px 12px",
              fontSize: 12,
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            {loading ? "Refreshing..." : "↻ Refresh"}
          </button>
        </div>
      </div>

      <div className="page-body">
        {/* 1. Worldwide Status Verdict Banner */}
        <div
          className="panel animate-in"
          data-testid="ports-global-verdict"
          style={{
            marginBottom: 20,
            border: `1px solid ${globalMeta.border}`,
            background: `linear-gradient(135deg, ${globalMeta.bg}, rgba(15, 23, 42, 0.72))`,
          }}
        >
          <div style={{ padding: "16px 20px", display: "flex", flexDirection: "column", gap: 10 }}>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
              <span
                className="badge"
                style={{
                  background: globalMeta.bg,
                  color: globalMeta.color,
                  border: `1px solid ${globalMeta.border}`,
                  fontWeight: 800,
                  fontSize: 11,
                  letterSpacing: "0.04em",
                  textTransform: "uppercase",
                }}
              >
                ● Worldwide: {globalMeta.label}
              </span>
              <span style={{ fontSize: 15, fontWeight: 700, color: "var(--text-primary)" }}>
                {globalHeadline}
              </span>
            </div>

            {summary?.conclusions && summary.conclusions.length > 0 && (
              <ul
                style={{
                  margin: 0,
                  paddingLeft: 18,
                  display: "flex",
                  flexDirection: "column",
                  gap: 4,
                  fontSize: 12.5,
                  color: "var(--text-secondary)",
                }}
              >
                {summary.conclusions.map((c, idx) => (
                  <li key={idx}>{c}</li>
                ))}
              </ul>
            )}
          </div>
        </div>

        {/* 2. Simple Worldwide KPI Strip (Today vs. Past 7 Days) */}
        <div className="stats-grid" style={{ marginBottom: 22 }}>
          <div className="stat-card">
            <div className="stat-card-label">Worldwide Queue (Waiting)</div>
            <div className="stat-card-value" style={{ color: "#f97316" }}>
              {globalKpis.total_waiting}
            </div>
            <div style={{ marginTop: 4, display: "flex", flexDirection: "column", gap: 2 }}>
              {formatDeltaBadge(globalKpis.waiting_delta_7d, globalKpis.waiting_delta_pct_7d)}
              {globalKpis.total_long_stay > 0 && (
                <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  {globalKpis.total_active_waiting} active · {globalKpis.total_long_stay} parked ≥7d
                </span>
              )}
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Berthed (At Terminals)</div>
            <div className="stat-card-value" style={{ color: "#38bdf8" }}>
              {globalKpis.total_berthed}
            </div>
            <div style={{ marginTop: 4, display: "flex", flexDirection: "column", gap: 2 }}>
              {formatDeltaBadge(globalKpis.berthed_delta_7d, globalKpis.berthed_delta_pct_7d)}
              <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                Across {globalKpis.active_ports_count} active terminals
              </span>
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Typical Wait (Median P50)</div>
            <div className="stat-card-value" style={{ color: "#22d3ee" }}>
              {formatWaitHours(globalKpis.global_median_wait_hours)}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              Active queue median (≥7d parked ships excluded)
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Terminal Status Breakdown</div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
              <span className="badge" style={{ background: STATUS_META.congested.bg, color: STATUS_META.congested.color, border: `1px solid ${STATUS_META.congested.border}` }}>
                {globalKpis.congested_count} Congested
              </span>
              <span className="badge" style={{ background: STATUS_META.elevated.bg, color: STATUS_META.elevated.color, border: `1px solid ${STATUS_META.elevated.border}` }}>
                {globalKpis.elevated_count} Elevated
              </span>
              <span className="badge" style={{ background: STATUS_META.normal.bg, color: STATUS_META.normal.color, border: `1px solid ${STATUS_META.normal.border}` }}>
                {globalKpis.normal_count} Normal
              </span>
              {globalKpis.low_data_count > 0 && (
                <span className="badge" style={{ background: STATUS_META.low_data.bg, color: STATUS_META.low_data.color, border: `1px solid ${STATUS_META.low_data.border}` }}>
                  {globalKpis.low_data_count} Low Data
                </span>
              )}
            </div>
          </div>
        </div>

        {/* 3. Worldwide Today vs Past 14 Days Trend + Regional Status Grid */}
        {summary && (summary.global_trend.length > 0 || summary.regions.length > 0) && (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
              gap: 18,
              marginBottom: 22,
            }}
          >
            {/* Worldwide 14d Trend */}
            <div className="panel animate-in">
              <div className="panel-header">
                <div>
                  <h3 style={{ margin: 0 }}>🌍 Worldwide Queue: Today vs. Past 14 Days</h3>
                  <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    Daily global anchored queue, berthed tankers, and median port wait time
                  </span>
                  {(() => {
                    const counts = summary.global_trend
                      .map((t) => t.active_ports_count)
                      .filter((n) => n > 0);
                    if (counts.length < 2) return null;
                    const minP = Math.min(...counts);
                    const maxP = Math.max(...counts);
                    if (maxP - minP < 3) return null;
                    return (
                      <div style={{ fontSize: 11, color: "#fbbf24", marginTop: 3 }}>
                        ℹ Monitored active ports expanded from {minP} → {maxP} during this window (step-ups reflect added coverage, not sudden global congestion).
                      </div>
                    );
                  })()}
                </div>
              </div>
              <div className="panel-body">
                {mounted && summary.global_trend.length > 0 ? (
                  <ResponsiveContainer width="100%" height={240}>
                    <ComposedChart data={summary.global_trend} margin={{ top: 8, right: 12, left: 0, bottom: 4 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                      <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                      <YAxis yAxisId="left" allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                      <YAxis yAxisId="right" orientation="right" unit="h" tick={{ fill: "#22d3ee", fontSize: 11 }} />
                      <RechartsTooltip
                        contentStyle={{
                          background: "rgba(15, 23, 42, 0.96)",
                          border: "1px solid var(--border)",
                          borderRadius: 8,
                          fontSize: 12,
                        }}
                      />
                      <Legend wrapperStyle={{ fontSize: 12 }} />
                      <Area
                        yAxisId="left"
                        type="monotone"
                        dataKey="anchored_waiting_count"
                        name="Waiting Queue"
                        stroke="#f97316"
                        fill="rgba(249, 115, 22, 0.22)"
                        strokeWidth={2}
                      />
                      <Area
                        yAxisId="left"
                        type="monotone"
                        dataKey="berthed_count"
                        name="Berthed"
                        stroke="#38bdf8"
                        fill="rgba(56, 189, 248, 0.14)"
                        strokeWidth={2}
                      />
                      <Line
                        yAxisId="right"
                        type="monotone"
                        dataKey="median_wait_hours"
                        name="Median Wait (h)"
                        stroke="#22d3ee"
                        strokeWidth={2.5}
                        dot={{ r: 3 }}
                      />
                    </ComposedChart>
                  </ResponsiveContainer>
                ) : (
                  <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
                    Not enough historical daily snapshots yet.
                  </div>
                )}
              </div>
            </div>

            {/* Regional Status Overview */}
            <div className="panel animate-in">
              <div className="panel-header">
                <div>
                  <h3 style={{ margin: 0 }}>🗺️ Status by Region</h3>
                  <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    Click a region to filter the port table below
                  </span>
                </div>
                {regionFilter && (
                  <button
                    type="button"
                    onClick={() => setRegionFilter("")}
                    style={{
                      background: "transparent",
                      border: "1px solid var(--border)",
                      color: "var(--accent-cyan)",
                      borderRadius: 6,
                      padding: "4px 8px",
                      fontSize: 11,
                      cursor: "pointer",
                    }}
                  >
                    Clear Filter
                  </button>
                )}
              </div>
              <div className="panel-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(175px, 1fr))", gap: 10 }}>
                {summary.regions.map((r) => {
                  const isSelected = regionFilter === r.region;
                  const meta = STATUS_META[r.status] ?? STATUS_META.normal;
                  return (
                    <button
                      key={r.region}
                      type="button"
                      onClick={() => setRegionFilter(isSelected ? "" : r.region)}
                      style={{
                        textAlign: "left",
                        padding: "10px 12px",
                        borderRadius: 8,
                        cursor: "pointer",
                        background: isSelected ? "rgba(6, 182, 212, 0.16)" : "rgba(15, 23, 42, 0.45)",
                        border: `1px solid ${isSelected ? "var(--accent-cyan)" : "var(--border)"}`,
                        color: "var(--text-primary)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 4,
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6 }}>
                        <span style={{ fontWeight: 700, fontSize: 12.5 }}>{r.region}</span>
                        <span style={{ fontSize: 10, fontWeight: 700, color: meta.color }}>
                          ● {meta.label}
                        </span>
                      </div>
                      <div style={{ fontSize: 12, fontVariantNumeric: "tabular-nums" }}>
                        <strong style={{ color: "#f97316" }}>{r.anchored_waiting_count}</strong> waiting ·{" "}
                        <strong style={{ color: "#38bdf8" }}>{r.berthed_count}</strong> berthed
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)", display: "flex", justifyContent: "space-between", gap: 6 }}>
                        <span>Med: {formatWaitHours(r.median_wait_hours)}</span>
                        {r.queue_delta_vs_7d != null ? (
                          <span style={{ color: r.queue_delta_vs_7d > 0 ? "#f97316" : "#34d399", fontWeight: 600 }}>
                            {r.queue_delta_vs_7d > 0 ? "+" : ""}
                            {Math.round(r.queue_delta_vs_7d)} vs 7d
                          </span>
                        ) : (
                          <span>&lt;4d hist</span>
                        )}
                      </div>
                    </button>
                  );
                })}
              </div>
            </div>
          </div>
        )}

        {/* 4. Anomalies & Data Quality Callouts */}
        {summary?.anomalies && summary.anomalies.length > 0 && (
          <div className="panel animate-in" style={{ marginBottom: 22 }}>
            <div className="panel-header">
              <div>
                <h3 style={{ margin: 0 }}>⚡ Key Anomalies &amp; Data Notes</h3>
                <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  Bottlenecks, queue surges vs. 7d median, long-stay outliers (≥7d), and missing-data disclosures
                </span>
              </div>
            </div>
            <div className="panel-body" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))", gap: 10 }}>
              {summary.anomalies.map((a, idx) => {
                const borderColor =
                  a.severity === "high"
                    ? "rgba(239, 68, 68, 0.45)"
                    : a.severity === "medium"
                    ? "rgba(245, 158, 11, 0.45)"
                    : "rgba(148, 163, 184, 0.28)";
                const titleColor =
                  a.severity === "high"
                    ? "#f87171"
                    : a.severity === "medium"
                    ? "#fbbf24"
                    : "#94a3b8";
                const matchedPort = a.port_id != null ? ports.find((p) => p.port_id === a.port_id) : null;
                return (
                  <div
                    key={idx}
                    onClick={matchedPort ? () => handleSelectPort(matchedPort) : undefined}
                    style={{
                      padding: "10px 12px",
                      borderRadius: 8,
                      border: `1px solid ${borderColor}`,
                      background: "rgba(15, 23, 42, 0.48)",
                      cursor: matchedPort ? "pointer" : "default",
                    }}
                  >
                    <div style={{ fontSize: 12.5, fontWeight: 700, color: titleColor, marginBottom: 3 }}>
                      {a.title}
                    </div>
                    <div style={{ fontSize: 11.5, color: "var(--text-muted)", lineHeight: 1.4 }}>
                      {a.detail}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* 5. Selected Port Drill-Down Section */}
        {selectedPort && (
          <div
            className="panel animate-in"
            data-testid="port-drilldown-panel"
            style={{
              marginBottom: 24,
              border: "1px solid rgba(6, 182, 212, 0.45)",
            }}
          >
            <div className="panel-header" style={{ flexWrap: "wrap", gap: 12 }}>
              <div>
                <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
                  <h3 style={{ margin: 0 }}>
                    🔍 {selectedPort.name}
                    {selectedPort.country &&
                    selectedPort.country.trim().toLowerCase() !== selectedPort.name.trim().toLowerCase()
                      ? ` · ${selectedPort.country}`
                      : ""}
                  </h3>
                  <StatusBadge status={deriveFallbackStatus(selectedPort)} />
                </div>
                <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
                  {selectedPort.status_reason ||
                    [
                      selectedPort.region,
                      `${selectedPort.anchored_waiting_count} waiting`,
                      `${selectedPort.berthed_count} berthed`,
                      `median wait ${formatWaitHours(selectedPort.active_median_wait_hours ?? selectedPort.median_wait_hours ?? selectedPort.avg_wait_hours)}`,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                </div>
                {selectedPort.data_notes && selectedPort.data_notes.length > 0 && (
                  <div style={{ fontSize: 11, color: "#fbbf24", marginTop: 4 }}>
                    ℹ {selectedPort.data_notes.join(" · ")}
                  </div>
                )}
              </div>

              <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                {([7, 30, 90] as const).map((d) => (
                  <button
                    key={d}
                    type="button"
                    onClick={() => setHistoryDays(d)}
                    style={{
                      padding: "4px 9px",
                      fontSize: 11,
                      fontWeight: 600,
                      borderRadius: 6,
                      cursor: "pointer",
                      border: historyDays === d ? "1px solid var(--accent-cyan)" : "1px solid var(--border)",
                      background: historyDays === d ? "rgba(6, 182, 212, 0.18)" : "transparent",
                      color: historyDays === d ? "var(--accent-cyan)" : "var(--text-muted)",
                    }}
                  >
                    {d}d
                  </button>
                ))}
                <button
                  type="button"
                  onClick={handleCloseDetail}
                  aria-label="Close port details"
                  style={{
                    background: "none",
                    border: "none",
                    color: "var(--text-muted)",
                    cursor: "pointer",
                    fontSize: 18,
                    marginLeft: 6,
                  }}
                >
                  ✕
                </button>
              </div>
            </div>

            <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 20 }}>
              {loadingDetail ? (
                <div style={{ height: 220, display: "flex", alignItems: "center", justifyContent: "center" }}>
                  <div className="loading-spinner" />
                </div>
              ) : (
                <>
                  {/* Historical Trend Chart */}
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                      📈 Daily Congestion &amp; Wait Time Trend ({historyDays}d)
                    </div>
                    <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 6 }}>
                      Finished wait: each tanker that berthed that UTC day, counted once, from arrival in the port area to its first berth.
                    </div>
                    {!portHistory || drilldownHistorySeries.length === 0 ? (
                      <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 12, background: "rgba(15,23,42,0.4)", borderRadius: 8 }}>
                        Not enough historical daily rollups recorded for this port in the last {historyDays} days yet.
                      </div>
                    ) : (
                      mounted && (
                        <ResponsiveContainer width="100%" height={230}>
                          <ComposedChart data={drilldownHistorySeries} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                            <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <YAxis yAxisId="left" allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <YAxis yAxisId="right" orientation="right" unit="h" tick={{ fill: "#22d3ee", fontSize: 11 }} />
                            <RechartsTooltip
                              contentStyle={{
                                background: "rgba(15, 23, 42, 0.96)",
                                border: "1px solid var(--border)",
                                borderRadius: 8,
                                fontSize: 12,
                              }}
                            />
                            <Legend wrapperStyle={{ fontSize: 12 }} />
                            <Area
                              yAxisId="left"
                              type="monotone"
                              dataKey="anchored_waiting_count"
                              name="Anchored (Waiting)"
                              stroke="#f97316"
                              fill="rgba(249, 115, 22, 0.22)"
                              strokeWidth={2}
                            />
                            <Area
                              yAxisId="left"
                              type="monotone"
                              dataKey="berthed_count"
                              name="Berthed"
                              stroke="#38bdf8"
                              fill="rgba(56, 189, 248, 0.16)"
                              strokeWidth={2}
                            />
                            <Line
                              yAxisId="right"
                              type="monotone"
                              dataKey="typical_wait_hours"
                              name="Still Waiting at Day End (median so far, h)"
                              stroke="#22d3ee"
                              strokeWidth={2.5}
                              dot={{ r: 3 }}
                            />
                            <Line
                              yAxisId="right"
                              type="monotone"
                              dataKey="finished_avg_wait_hours"
                              name="Finished Wait (avg, arrival → berth, h)"
                              stroke="#a3e635"
                              strokeWidth={2}
                              strokeDasharray="5 3"
                              dot={{ r: 3 }}
                              connectNulls
                            />
                          </ComposedChart>
                        </ResponsiveContainer>
                      )
                    )}
                  </div>

                  <PortVolumeChart portId={selectedPort.port_id} days={historyDays} />

                  {/* Live Tankers at this Port */}
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                      🚢 Live Tankers Currently at {selectedPort.name} (
                      {portVessels &&
                      portVessels.returned != null &&
                      portVessels.returned < portVessels.total
                        ? `top ${portVessels.returned} of ${portVessels.total}`
                        : portVessels?.total ?? 0}
                      )
                    </div>
                    {!portVessels || portVessels.vessels.length === 0 ? (
                      <div style={{ padding: 20, textAlign: "center", color: "var(--text-muted)", fontSize: 12, background: "rgba(15,23,42,0.4)", borderRadius: 8 }}>
                        No active tankers currently anchored or berthed at this port.
                      </div>
                    ) : (
                      <div style={{ overflowX: "auto" }}>
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>Vessel</th>
                              <th>Status</th>
                              <th>Duration</th>
                              <th>Cargo</th>
                              <th>DWT</th>
                              <th>Speed</th>
                              <th>Map</th>
                            </tr>
                          </thead>
                          <tbody>
                            {portVessels.vessels.map((v) => {
                              const isWaiting = v.operational_state === "anchored_waiting";
                              const isLongStay = isWaiting && (v.wait_hours ?? 0) >= 168;
                              const reasonMeta = getStateReasonMeta(v.state_reason);
                              return (
                                <tr key={v.mmsi}>
                                  <td>
                                    <div style={{ fontWeight: 600 }}>{v.name || `MMSI ${v.mmsi}`}</div>
                                    <div style={{ fontSize: 11, color: "var(--text-muted)", fontFamily: "monospace" }}>
                                      {v.mmsi}{v.flag ? ` · ${v.flag}` : ""}
                                    </div>
                                  </td>
                                  <td>
                                    <span
                                      className="badge"
                                      style={{
                                        background: isLongStay
                                          ? "rgba(168, 85, 247, 0.18)"
                                          : isWaiting
                                          ? "rgba(249, 115, 22, 0.18)"
                                          : "rgba(56, 189, 248, 0.16)",
                                        color: isLongStay ? "#c084fc" : isWaiting ? "#fb923c" : "#38bdf8",
                                        border: `1px solid ${
                                          isLongStay
                                            ? "rgba(168,85,247,0.45)"
                                            : isWaiting
                                            ? "rgba(249,115,22,0.4)"
                                            : "rgba(56,189,248,0.4)"
                                        }`,
                                      }}
                                    >
                                      {isLongStay
                                        ? "Parked / Long-Stay (≥7d)"
                                        : isWaiting
                                        ? "Anchored (Queue Wait)"
                                        : "At Berth (Port)"}
                                    </span>
                                    {reasonMeta && (
                                      <div
                                        title={reasonMeta.detail}
                                        style={{
                                          fontSize: 10.5,
                                          marginTop: 3,
                                          color: reasonMeta.anomaly ? "#fbbf24" : "var(--text-muted)",
                                          fontWeight: reasonMeta.anomaly ? 600 : 400,
                                        }}
                                      >
                                        {reasonMeta.anomaly ? `⚠ ${reasonMeta.label}` : reasonMeta.label}
                                      </div>
                                    )}
                                  </td>
                                  <td style={{ fontWeight: 700, color: isWaiting ? "#f97316" : "var(--text-primary)", fontVariantNumeric: "tabular-nums" }}>
                                    {formatWaitHours(v.wait_hours)}
                                  </td>
                                  <td style={{ textTransform: "capitalize", color: v.cargo_status === "laden" ? "var(--accent-emerald)" : "var(--text-muted)" }}>
                                    {v.cargo_status || "unknown"}
                                  </td>
                                  <td style={{ fontVariantNumeric: "tabular-nums" }}>{formatDwtCompact(v.dwt)}</td>
                                  <td style={{ fontVariantNumeric: "tabular-nums" }}>
                                    {v.last_speed != null ? `${v.last_speed.toFixed(1)} kn` : "—"}
                                  </td>
                                  <td>
                                    <Link
                                      href={`/map?mmsi=${v.mmsi}`}
                                      style={{
                                        color: "var(--accent-cyan)",
                                        fontSize: 12,
                                        fontWeight: 600,
                                        textDecoration: "none",
                                      }}
                                    >
                                      Locate →
                                    </Link>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>

                  {/* Recent Cargo Activity */}
                  {portActivity.length > 0 && (
                    <div>
                      <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                        🛢️ Recent Cargo Activity (Last 30 Days ·{" "}
                        {portActivity.length > 10
                          ? `showing 10 of ${portActivity.length} events`
                          : `${portActivity.length} events`}
                        )
                      </div>
                      <div style={{ overflowX: "auto" }}>
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>Vessel MMSI</th>
                              <th>Event</th>
                              <th>Est. Volume</th>
                              <th>Draft Change</th>
                              <th>Detected</th>
                            </tr>
                          </thead>
                          <tbody>
                            {portActivity.slice(0, 10).map((ev) => (
                              <tr key={ev.id}>
                                <td style={{ fontFamily: "monospace" }}>
                                  <Link href={`/map?mmsi=${ev.mmsi}`} style={{ color: "var(--accent-cyan)" }}>
                                    {ev.mmsi}
                                  </Link>
                                </td>
                                <td style={{ textTransform: "capitalize", fontWeight: 600, color: ev.event_type === "loading" ? "var(--accent-emerald)" : "var(--accent-amber)" }}>
                                  {ev.event_type}
                                </td>
                                <td style={{ fontVariantNumeric: "tabular-nums" }}>
                                  {formatBarrels(ev.estimated_volume_barrels)}
                                </td>
                                <td style={{ fontVariantNumeric: "tabular-nums" }}>
                                  {ev.draft_change != null ? `${ev.draft_change > 0 ? "+" : ""}${ev.draft_change.toFixed(1)} m` : "—"}
                                </td>
                                <td style={{ color: "var(--text-muted)" }}>
                                  {formatDateShort(ev.created_at)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </>
              )}
            </div>
          </div>
        )}

        {/* 6. Port Status Table (Conclusion-First) */}
        <div className="panel animate-in" style={{ marginBottom: 24 }}>
          <div className="panel-header" style={{ flexWrap: "wrap", gap: 10 }}>
            <div>
              <h3 style={{ margin: 0 }}>📋 Port Status Overview ({filteredSortedPorts.length})</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Ranked by congestion status &amp; queue · click any port for historical trend and live tankers
              </span>
            </div>

            <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
              {(
                [
                  { key: "", label: "All" },
                  { key: "congested", label: "Congested" },
                  { key: "elevated", label: "Elevated" },
                  { key: "normal", label: "Normal" },
                  { key: "low_data", label: "Low Data" },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.key || "all"}
                  type="button"
                  onClick={() => setStatusFilter(opt.key)}
                  style={{
                    padding: "4px 10px",
                    fontSize: 11,
                    fontWeight: 600,
                    borderRadius: 6,
                    cursor: "pointer",
                    border: statusFilter === opt.key ? "1px solid var(--accent-cyan)" : "1px solid var(--border)",
                    background: statusFilter === opt.key ? "rgba(6, 182, 212, 0.18)" : "transparent",
                    color: statusFilter === opt.key ? "var(--accent-cyan)" : "var(--text-muted)",
                  }}
                >
                  {opt.label}
                </button>
              ))}
            </div>
          </div>

          {filteredSortedPorts.length === 0 ? (
            <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>
              {loading ? "Loading ports..." : "No ports match the current filter."}
            </div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Port / Region</th>
                    <th>Waiting (vs 7d)</th>
                    <th>Berthed</th>
                    <th>Median Wait (P50)</th>
                    <th title="Average wait from arrival to first berth, of tankers that berthed in the last 7 days (each counted once)">
                      Finished Wait (7d)
                    </th>
                    <th>Parked ≥7d</th>
                    <th>Fullness (vs Peak)</th>
                    <th>Conclusion</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredSortedPorts.map((p) => {
                    const isSelected = selectedPort?.port_id === p.port_id;
                    const st = deriveFallbackStatus(p);
                    const utilPct = p.utilization_pct != null ? Math.min(100, Math.max(0, p.utilization_pct)) : null;
                    const hasEnoughHistory = p.history_days == null || p.history_days >= 7;
                    const typicalWait = p.active_median_wait_hours ?? p.median_wait_hours ?? p.avg_wait_hours;
                    const longStay = p.long_stay_count ?? 0;

                    return (
                      <tr
                        key={p.port_id}
                        onClick={() => handleSelectPort(p)}
                        style={{
                          cursor: "pointer",
                          background: isSelected ? "rgba(6, 182, 212, 0.12)" : undefined,
                        }}
                      >
                        <td>
                          <StatusBadge status={st} />
                        </td>
                        <td>
                          <div style={{ fontWeight: 600 }}>{p.name}</div>
                          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>
                            {[p.country, p.region].filter(Boolean).join(" · ") || "—"}
                          </div>
                        </td>
                        <td style={{ fontVariantNumeric: "tabular-nums" }}>
                          <div style={{ color: p.anchored_waiting_count > 0 ? "#f97316" : "var(--text-muted)", fontWeight: 700 }}>
                            {p.anchored_waiting_count}
                          </div>
                          <div>
                            {formatDeltaBadge(p.queue_delta_vs_7d, p.queue_delta_pct_vs_7d, p.baseline_days)}
                          </div>
                        </td>
                        <td style={{ fontVariantNumeric: "tabular-nums" }}>
                          <div style={{ color: "#38bdf8", fontWeight: 700 }}>
                            {p.berthed_count}
                            {p.max_parallel_berths ? (
                              <span
                                title="Typical busy-day berthed count (95th percentile of the last 90 days)"
                                style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11 }}
                              >
                                /{p.max_parallel_berths}
                              </span>
                            ) : null}
                          </div>
                          {p.berth_utilization_pct != null && (
                            <div
                              style={{
                                fontSize: 10.5,
                                fontWeight: 600,
                                color:
                                  p.usage_level === "full"
                                    ? "#ef4444"
                                    : p.usage_level === "high"
                                    ? "#f59e0b"
                                    : p.usage_level === "normal"
                                    ? "#38bdf8"
                                    : "var(--text-muted)",
                              }}
                            >
                              {Math.round(p.berth_utilization_pct)}%{p.above_typical_peak ? "+" : ""} ·{" "}
                              {p.usage_level === "full"
                                ? "Full"
                                : p.usage_level === "high"
                                ? "High"
                                : p.usage_level === "normal"
                                ? "Normal"
                                : "Low"}
                            </div>
                          )}
                        </td>
                        <td
                          style={{ color: "#22d3ee", fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
                          title={
                            p.avg_wait_hours != null
                              ? `Active Median: ${formatWaitHours(typicalWait)} · Raw Mean: ${formatWaitHours(p.avg_wait_hours)} · P90: ${formatWaitHours(p.p90_wait_hours)}`
                              : undefined
                          }
                        >
                          {formatWaitHours(typicalWait)}
                        </td>
                        <td
                          data-testid="finished-wait-7d"
                          style={{ color: "#a3e635", fontWeight: 700, fontVariantNumeric: "tabular-nums" }}
                          title={
                            p.finished_berthings_7d
                              ? `${p.finished_berthings_7d} berthed · ${p.finished_waited_7d ?? 0} waited ≥1h · Median: ${formatWaitHours(p.finished_median_wait_hours_7d)} · P90: ${formatWaitHours(p.finished_p90_wait_hours_7d)}`
                              : "No tanker berthed here in the last 7 days"
                          }
                        >
                          {p.finished_berthings_7d ? formatWaitHours(p.finished_avg_wait_hours_7d) : "—"}
                        </td>
                        <td style={{ fontVariantNumeric: "tabular-nums", color: longStay > 0 ? "#c084fc" : "var(--text-muted)" }}>
                          {longStay > 0 ? longStay : "—"}
                        </td>
                        <td
                          style={{ minWidth: 120 }}
                          title={
                            p.history_days && p.history_days > 0
                              ? `Compared against ${p.history_days}-day observed peak`
                              : undefined
                          }
                        >
                          {utilPct != null && hasEnoughHistory ? (
                            <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                              <div
                                style={{
                                  flex: 1,
                                  height: 6,
                                  background: "rgba(148, 163, 184, 0.16)",
                                  borderRadius: 999,
                                  overflow: "hidden",
                                }}
                              >
                                <div
                                  style={{
                                    width: `${utilPct}%`,
                                    height: "100%",
                                    borderRadius: 999,
                                    background: utilPct >= 85 ? "#ef4444" : utilPct >= 60 ? "#f59e0b" : "#10b981",
                                  }}
                                />
                              </div>
                              <span style={{ fontSize: 12, fontWeight: 600, fontVariantNumeric: "tabular-nums", minWidth: 34 }}>
                                {utilPct.toFixed(0)}%
                              </span>
                            </div>
                          ) : (
                            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              {p.history_days != null && p.history_days < 7
                                ? `Not enough history (${p.history_days}d)`
                                : "—"}
                            </span>
                          )}
                        </td>
                        <td style={{ fontSize: 12, color: "var(--text-secondary)", maxWidth: 280 }}>
                          {p.status_reason || "—"}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        {/* 7. Multi-Port Comparison Chart */}
        {loading && ports.length === 0 ? (
          <div className="panel" style={{ padding: 48, textAlign: "center", marginBottom: 24 }}>
            <div className="loading-spinner" />
          </div>
        ) : (
          <PortTrendChart
            onSelectPortId={(id) => {
              const p = ports.find((x) => x.port_id === id);
              if (p) handleSelectPort(p);
            }}
          />
        )}
      </div>
    </>
  );
}
