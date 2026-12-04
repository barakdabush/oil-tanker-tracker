"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import type {
  CargoEvent,
  PortCongestionItem,
  PortHistoryResponse,
  PortVesselsResponse,
} from "@/lib/types";
import {
  getPortActivity,
  getPortCongestion,
  getPortHistory,
  getPortVessels,
} from "@/lib/api";
import PortCongestionChart, {
  formatDwtCompact,
  formatWaitHours,
  type PortSortKey,
} from "@/components/PortCongestionChart";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Area = dynamic(() => import("recharts").then((m) => m.Area), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const Legend = dynamic(() => import("recharts").then((m) => m.Legend), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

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
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export default function PortsPage() {
  const [ports, setPorts] = useState<PortCongestionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [mounted, setMounted] = useState(false);

  const [regionFilter, setRegionFilter] = useState<string>("");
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

  const loadPorts = useCallback(async () => {
    setLoading(true);
    try {
      const rows = await getPortCongestion({ limit: 150 });
      setPorts(Array.isArray(rows) ? rows : []);
    } catch (err) {
      console.error("Failed to load port congestion", err);
      setPorts([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadPorts();
  }, [loadPorts]);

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
      if (q) {
        const hay = `${p.name} ${p.country ?? ""} ${p.region ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    return filtered.sort((a, b) => {
      if (sortBy === "wait") {
        return (
          (b.avg_wait_hours ?? -1) - (a.avg_wait_hours ?? -1) ||
          b.anchored_waiting_count - a.anchored_waiting_count
        );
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
      return (
        b.anchored_waiting_count - a.anchored_waiting_count ||
        (b.avg_wait_hours ?? -1) - (a.avg_wait_hours ?? -1) ||
        b.berthed_count - a.berthed_count
      );
    });
  }, [ports, regionFilter, searchQuery, sortBy]);

  const kpis = useMemo(() => {
    let totalAnchored = 0;
    let totalLadenWaiting = 0;
    let totalBallastWaiting = 0;
    let totalUnknownCargo = 0;
    let totalBerthed = 0;
    let totalDwtWaiting = 0;
    let totalDwtKnownWaiting = 0;
    let hasDwtCoverageField = false;
    let weightedWaitSum = 0;
    let weightedWaitCount = 0;
    let longestPortQualified: PortCongestionItem | null = null;
    let longestPortAny: PortCongestionItem | null = null;

    for (const p of filteredSortedPorts) {
      totalAnchored += p.anchored_waiting_count;
      totalLadenWaiting += p.laden_waiting_count ?? 0;
      totalBallastWaiting += p.ballast_waiting_count ?? 0;
      if (p.unknown_cargo_waiting_count != null) {
        totalUnknownCargo += p.unknown_cargo_waiting_count;
      } else {
        totalUnknownCargo += Math.max(
          0,
          p.anchored_waiting_count - (p.laden_waiting_count ?? 0) - (p.ballast_waiting_count ?? 0)
        );
      }
      totalBerthed += p.berthed_count;
      totalDwtWaiting += p.total_dwt_waiting ?? 0;
      if (p.dwt_known_waiting_count != null) {
        hasDwtCoverageField = true;
        totalDwtKnownWaiting += p.dwt_known_waiting_count;
      }

      const waitWeight = p.wait_known_count ?? p.anchored_waiting_count;
      if (p.avg_wait_hours != null && waitWeight > 0) {
        weightedWaitSum += p.avg_wait_hours * waitWeight;
        weightedWaitCount += waitWeight;
      }

      const waitMetric = p.median_wait_hours ?? p.avg_wait_hours;
      if (waitMetric != null && p.anchored_waiting_count > 0) {
        const prevAny = longestPortAny
          ? (longestPortAny.median_wait_hours ?? longestPortAny.avg_wait_hours ?? -1)
          : -1;
        if (!longestPortAny || prevAny < waitMetric) {
          longestPortAny = p;
        }
        if (p.anchored_waiting_count >= 3) {
          const prevQual = longestPortQualified
            ? (longestPortQualified.median_wait_hours ?? longestPortQualified.avg_wait_hours ?? -1)
            : -1;
          if (!longestPortQualified || prevQual < waitMetric) {
            longestPortQualified = p;
          }
        }
      }
    }

    const totalCargoKnown = totalLadenWaiting + totalBallastWaiting;

    return {
      totalAnchored,
      totalLadenWaiting,
      totalBallastWaiting,
      totalUnknownCargo,
      totalCargoKnown,
      totalBerthed,
      totalDwtWaiting,
      totalDwtKnownWaiting,
      hasDwtCoverageField,
      weightedAvgWait: weightedWaitCount > 0 ? weightedWaitSum / weightedWaitCount : null,
      longestPort: longestPortQualified ?? longestPortAny,
      activePortsCount: filteredSortedPorts.length,
    };
  }, [filteredSortedPorts]);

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

  return (
    <>
      <div className="page-header" style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: 12 }}>
        <div>
          <h2>⚓ Ports Intelligence</h2>
          <p>Live oil terminal congestion, anchorage waiting times, historical fullness trends, and queued tankers</p>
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
            onClick={loadPorts}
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
        {/* Global Port KPI Strip */}
        <div
          className="stats-grid"
          style={{ marginBottom: 24, gridTemplateColumns: "repeat(auto-fit, minmax(185px, 1fr))" }}
        >
          <div className="stat-card">
            <div className="stat-card-label">Anchored (Waiting)</div>
            <div className="stat-card-value" style={{ color: "#f97316" }}>
              {kpis.totalAnchored}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              {kpis.totalCargoKnown > 0
                ? `${kpis.totalLadenWaiting} laden · ${kpis.totalBallastWaiting} ballast${kpis.totalUnknownCargo > 0 ? ` · ${kpis.totalUnknownCargo} unknown` : ""}`
                : `Across ${kpis.activePortsCount} active ports`}
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Berthed (At Port)</div>
            <div className="stat-card-value" style={{ color: "#38bdf8" }}>
              {kpis.totalBerthed}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              {kpis.totalAnchored + kpis.totalBerthed} total stationary at terminals
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Weighted Avg Wait</div>
            <div className="stat-card-value" style={{ color: "#06b6d4" }}>
              {formatWaitHours(kpis.weightedAvgWait)}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              Mean anchorage duration across waiting tankers
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Known Waiting DWT</div>
            <div className="stat-card-value" style={{ color: "var(--accent-amber)" }}>
              {formatDwtCompact(kpis.totalDwtWaiting)}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              {kpis.hasDwtCoverageField && kpis.totalAnchored > 0
                ? `DWT known for ${kpis.totalDwtKnownWaiting}/${kpis.totalAnchored} (${Math.round((100 * kpis.totalDwtKnownWaiting) / kpis.totalAnchored)}%) waiting`
                : "Deadweight tonnage currently queued"}
            </div>
          </div>

          <div className="stat-card">
            <div className="stat-card-label">Longest Typical Wait</div>
            <div className="stat-card-value" style={{ color: "#c084fc", fontSize: 18 }}>
              {kpis.longestPort ? kpis.longestPort.name : "—"}
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
              {kpis.longestPort
                ? `${formatWaitHours(kpis.longestPort.median_wait_hours ?? kpis.longestPort.avg_wait_hours)} ${kpis.longestPort.median_wait_hours != null ? "median" : "avg"} · ${kpis.longestPort.anchored_waiting_count} waiting`
                : "No anchorage queues"}
            </div>
          </div>
        </div>

        {/* Multi-Port Comparison Chart */}
        {loading && ports.length === 0 ? (
          <div className="panel" style={{ padding: 48, textAlign: "center", marginBottom: 24 }}>
            <div className="loading-spinner" />
          </div>
        ) : (
          <PortCongestionChart
            data={filteredSortedPorts}
            sortBy={sortBy}
            onSortChange={setSortBy}
            selectedPortId={selectedPort?.port_id}
            onSelectPort={handleSelectPort}
            maxPorts={15}
          />
        )}

        {/* Selected Port Drill-Down Section */}
        {selectedPort && (
          <div
            className="panel animate-in"
            data-testid="port-drilldown-panel"
            style={{
              marginBottom: 24,
              border: "1px solid rgba(6, 182, 212, 0.4)",
            }}
          >
            <div className="panel-header" style={{ flexWrap: "wrap", gap: 12 }}>
              <div>
                <h3 style={{ margin: 0 }}>
                  🔍 {selectedPort.name}
                  {selectedPort.country &&
                  selectedPort.country.trim().toLowerCase() !== selectedPort.name.trim().toLowerCase()
                    ? ` · ${selectedPort.country}`
                    : ""}
                </h3>
                <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
                  {[
                    selectedPort.region,
                    `${selectedPort.anchored_waiting_count} anchored waiting`,
                    `${selectedPort.berthed_count} berthed`,
                    selectedPort.avg_wait_hours != null ? `avg wait ${formatWaitHours(selectedPort.avg_wait_hours)}` : null,
                    selectedPort.utilization_pct != null ? `${selectedPort.utilization_pct.toFixed(0)}% fullness` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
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
                    {!portHistory || portHistory.series.length === 0 ? (
                      <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 12, background: "rgba(15,23,42,0.4)", borderRadius: 8 }}>
                        No historical daily rollups recorded for this port in the last {historyDays} days yet.
                      </div>
                    ) : (
                      mounted && (
                        <ResponsiveContainer width="100%" height={230}>
                          <ComposedChart data={portHistory.series} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                            <CartesianGrid strokeDasharray="3 3" stroke="rgba(148, 163, 184, 0.12)" vertical={false} />
                            <XAxis dataKey="date" tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <YAxis yAxisId="left" allowDecimals={false} tick={{ fill: "#94a3b8", fontSize: 11 }} />
                            <YAxis yAxisId="right" orientation="right" unit="h" tick={{ fill: "#06b6d4", fontSize: 11 }} />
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
                              dataKey="avg_wait_hours"
                              name="Avg Wait (h)"
                              stroke="#06b6d4"
                              strokeWidth={2.5}
                              dot={{ r: 3 }}
                            />
                          </ComposedChart>
                        </ResponsiveContainer>
                      )
                    )}
                  </div>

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
                                        background: isWaiting ? "rgba(249, 115, 22, 0.18)" : "rgba(56, 189, 248, 0.16)",
                                        color: isWaiting ? "#fb923c" : "#38bdf8",
                                        border: `1px solid ${isWaiting ? "rgba(249,115,22,0.4)" : "rgba(56,189,248,0.4)"}`,
                                      }}
                                    >
                                      {isWaiting ? "Anchored (Waiting)" : "At Port (Berthed)"}
                                    </span>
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

        {/* Full Ports Table */}
        <div className="panel animate-in">
          <div className="panel-header">
            <div>
              <h3 style={{ margin: 0 }}>📋 All Active Oil Ports &amp; Terminals ({filteredSortedPorts.length})</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Click any row to view historical congestion trends and the live tanker queue
              </span>
            </div>
          </div>

          {filteredSortedPorts.length === 0 ? (
            <div style={{ padding: 32, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>
              {loading ? "Loading ports..." : "No active ports found."}
            </div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Port / Terminal</th>
                    <th>Country / Region</th>
                    <th>Anchored (Waiting)</th>
                    <th>Laden Waiting</th>
                    <th>Berthed</th>
                    <th>Median Wait</th>
                    <th>Avg Wait</th>
                    <th>Max Wait</th>
                    <th>Known Waiting DWT</th>
                    <th>Fullness (vs Peak)</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredSortedPorts.map((p) => {
                    const isSelected = selectedPort?.port_id === p.port_id;
                    const utilPct = p.utilization_pct != null ? Math.min(100, Math.max(0, p.utilization_pct)) : null;
                    const cargoKnown = (p.laden_waiting_count ?? 0) + (p.ballast_waiting_count ?? 0);
                    const dwtKnown = p.dwt_known_waiting_count;
                    const showDwtCoverage =
                      dwtKnown != null && p.anchored_waiting_count > 0 && dwtKnown < p.anchored_waiting_count;
                    return (
                      <tr
                        key={p.port_id}
                        onClick={() => handleSelectPort(p)}
                        style={{
                          cursor: "pointer",
                          background: isSelected ? "rgba(6, 182, 212, 0.12)" : undefined,
                        }}
                      >
                        <td style={{ fontWeight: 600 }}>{p.name}</td>
                        <td style={{ color: "var(--text-muted)", fontSize: 12 }}>
                          {[
                            p.country && p.country.trim().toLowerCase() !== p.name.trim().toLowerCase()
                              ? p.country
                              : null,
                            p.region,
                          ]
                            .filter(Boolean)
                            .join(" · ") || "—"}
                        </td>
                        <td style={{ color: p.anchored_waiting_count > 0 ? "#f97316" : "var(--text-muted)", fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                          {p.anchored_waiting_count}
                        </td>
                        <td
                          style={{
                            color: (p.laden_waiting_count ?? 0) > 0 ? "var(--accent-emerald)" : "var(--text-muted)",
                            fontVariantNumeric: "tabular-nums",
                          }}
                          title={
                            p.anchored_waiting_count > 0 && cargoKnown === 0
                              ? `Cargo status unknown for all ${p.anchored_waiting_count} waiting tankers`
                              : cargoKnown < p.anchored_waiting_count
                              ? `${p.laden_waiting_count ?? 0} laden, ${p.ballast_waiting_count ?? 0} ballast, ${p.anchored_waiting_count - cargoKnown} unknown`
                              : undefined
                          }
                        >
                          {p.anchored_waiting_count > 0 && cargoKnown === 0 ? "—" : (p.laden_waiting_count ?? 0)}
                        </td>
                        <td style={{ color: "#38bdf8", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>
                          {p.berthed_count}
                        </td>
                        <td style={{ color: "#22d3ee", fontWeight: 700, fontVariantNumeric: "tabular-nums" }}>
                          {formatWaitHours(p.median_wait_hours)}
                        </td>
                        <td style={{ color: "#06b6d4", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>
                          {formatWaitHours(p.avg_wait_hours)}
                        </td>
                        <td style={{ color: p.max_wait_hours != null && p.max_wait_hours >= 48 ? "#f87171" : "var(--text-secondary)", fontVariantNumeric: "tabular-nums" }}>
                          {formatWaitHours(p.max_wait_hours)}
                        </td>
                        <td
                          style={{ fontVariantNumeric: "tabular-nums" }}
                          title={
                            showDwtCoverage
                              ? `DWT known for ${dwtKnown} of ${p.anchored_waiting_count} waiting tankers (AIS does not broadcast DWT)`
                              : undefined
                          }
                        >
                          {formatDwtCompact(p.total_dwt_waiting)}
                          {showDwtCoverage && (
                            <span style={{ fontSize: 10, color: "var(--text-muted)", marginLeft: 4 }}>
                              ({dwtKnown}/{p.anchored_waiting_count})
                            </span>
                          )}
                        </td>
                        <td
                          style={{ minWidth: 130 }}
                          title={
                            p.history_days && p.history_days > 0
                              ? `Compared against ${p.history_days}-day observed peak`
                              : undefined
                          }
                        >
                          {utilPct != null ? (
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
                                    background: utilPct >= 80 ? "#ef4444" : utilPct >= 50 ? "#f59e0b" : "#10b981",
                                  }}
                                />
                              </div>
                              <span style={{ fontSize: 12, fontWeight: 600, fontVariantNumeric: "tabular-nums", minWidth: 34 }}>
                                {utilPct.toFixed(0)}%
                              </span>
                            </div>
                          ) : (
                            "—"
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </>
  );
}
