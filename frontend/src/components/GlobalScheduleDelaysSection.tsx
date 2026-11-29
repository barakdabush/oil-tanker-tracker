"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type {
  DelayedVesselItem,
  GlobalScheduleSummary,
  PortDelayStat,
} from "@/lib/types";
import {
  getDelayedPorts,
  getGlobalScheduleSummary,
  getScheduledVessels,
} from "@/lib/api";
import {
  getScheduleStatusColor,
  getScheduleStatusLabel,
} from "@/lib/scheduleUtils";

function formatDwt(dwt: number): string {
  if (dwt >= 1_000_000) return `${(dwt / 1_000_000).toFixed(1)}M t`;
  if (dwt >= 1_000) return `${(dwt / 1_000).toFixed(0)}K t`;
  return `${Math.round(dwt)} t`;
}

function formatShortEta(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatDelayHours(h?: number | null): string {
  if (h == null) return "—";
  const sign = h >= 0 ? "+" : "-";
  const abs = Math.abs(h);
  if (abs >= 24) return `${sign}${(abs / 24).toFixed(1)}d`;
  return `${sign}${abs.toFixed(1)}h`;
}

export default function GlobalScheduleDelaysSection() {
  const [summary, setSummary] = useState<GlobalScheduleSummary | null>(null);
  const [ports, setPorts] = useState<PortDelayStat[]>([]);
  const [vessels, setVessels] = useState<DelayedVesselItem[]>([]);
  const [totalVessels, setTotalVessels] = useState(0);
  const [selectedRegion, setSelectedRegion] = useState<string>("");
  const [statusFilter, setStatusFilter] = useState<string>("delayed,overdue,slight_delay");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    Promise.all([
      getGlobalScheduleSummary({ hours: 24 }).catch(() => null),
      getDelayedPorts({ hours: 24, region: selectedRegion || undefined, limit: 12 }).catch(() => []),
      getScheduledVessels({
        hours: 24,
        status: statusFilter,
        region: selectedRegion || undefined,
        limit: 20,
      }).catch(() => ({ vessels: [], total: 0 })),
    ]).then(([sumData, portData, vesselData]) => {
      if (cancelled) return;
      setSummary(sumData);
      setPorts(Array.isArray(portData) ? portData : []);
      setVessels(vesselData?.vessels ?? []);
      setTotalVessels(vesselData?.total ?? 0);
      setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [selectedRegion, statusFilter]);

  const delayedTotal =
    (summary?.slight_delay_count ?? 0) +
    (summary?.delayed_count ?? 0) +
    (summary?.overdue_count ?? 0);

  return (
    <section style={{ marginBottom: 24 }}>
      {/* Header + Filter Controls */}
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          marginBottom: 14,
        }}
      >
        <div>
          <h2 style={{ margin: 0, fontSize: 18, fontWeight: 700, color: "var(--text-primary)" }}>
            ⏱️ Global Vessel Schedule &amp; Delays
          </h2>
          <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
            Worldwide on-time performance vs. projected sea-lane arrival across active tankers (24h window)
          </div>
        </div>

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          {selectedRegion && (
            <button
              onClick={() => setSelectedRegion("")}
              style={{
                padding: "5px 10px",
                fontSize: 12,
                borderRadius: 6,
                border: "1px solid var(--accent-cyan)",
                background: "rgba(6,182,212,0.15)",
                color: "var(--accent-cyan)",
                cursor: "pointer",
                fontWeight: 600,
              }}
            >
              Region: {selectedRegion} ✕
            </button>
          )}
          {[
            { key: "delayed,overdue,slight_delay", label: "Delayed & Overdue" },
            { key: "on_time", label: "On Time" },
            { key: "all", label: "All Evaluated" },
          ].map((tab) => (
            <button
              key={tab.key}
              onClick={() => setStatusFilter(tab.key)}
              style={{
                padding: "5px 10px",
                fontSize: 12,
                borderRadius: 6,
                border: "1px solid var(--border)",
                background:
                  statusFilter === tab.key ? "rgba(6,182,212,0.2)" : "var(--bg-card)",
                color:
                  statusFilter === tab.key ? "var(--accent-cyan)" : "var(--text-secondary)",
                cursor: "pointer",
                fontWeight: 600,
              }}
            >
              {tab.label}
            </button>
          ))}
        </div>
      </div>

      {/* Global KPI Strip */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))",
          gap: 12,
          marginBottom: 16,
        }}
      >
        <div className="card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
            Global On-Time Rate
          </div>
          <div style={{ fontSize: 24, fontWeight: 700, color: "#10b981" }}>
            {summary ? `${summary.on_time_pct.toFixed(1)}%` : "—"}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
            {summary ? `${summary.on_time_count} of ${summary.evaluated_vessels} evaluated` : "Loading..."}
          </div>
        </div>

        <div className="card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
            Delayed / Overdue Vessels
          </div>
          <div style={{ fontSize: 24, fontWeight: 700, color: "#ef4444" }}>
            {summary ? delayedTotal.toLocaleString() : "—"}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
            {summary
              ? `${summary.delayed_pct.toFixed(1)}% (${summary.overdue_count} overdue · ${summary.delayed_count} >24h)`
              : "Loading..."}
          </div>
        </div>

        <div className="card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
            Avg Delay (Delayed Fleet)
          </div>
          <div style={{ fontSize: 24, fontWeight: 700, color: "#f59e0b" }}>
            {summary?.avg_delay_hours != null ? formatDelayHours(summary.avg_delay_hours) : "—"}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
            Projected sea-route ETA vs. AIS ETA
          </div>
        </div>

        <div className="card" style={{ padding: 14 }}>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginBottom: 4 }}>
            Delayed Tanker Capacity
          </div>
          <div style={{ fontSize: 24, fontWeight: 700, color: "var(--accent-cyan)" }}>
            {summary ? formatDwt(summary.delayed_dwt_total) : "—"}
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
            {summary ? `${summary.for_orders_count} for orders · ${summary.arrived_count} arrived` : "Loading..."}
          </div>
        </div>
      </div>

      {/* Regional Breakdown + Top Delayed Ports */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(360px, 1fr))",
          gap: 16,
          marginBottom: 16,
        }}
      >
        <div className="card">
          <div className="card-header">
            <h3 className="card-title">🌍 On-Time Rate by Destination Region</h3>
            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Click a region to filter</span>
          </div>
          {!summary || summary.by_region.length === 0 ? (
            <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>
              {loading ? "Loading regional metrics..." : "No evaluated regional schedules yet. Waiting for scheduler pass."}
            </div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Region</th>
                    <th>Vessels</th>
                    <th>On-Time %</th>
                    <th>Delayed</th>
                    <th>Avg Delay</th>
                  </tr>
                </thead>
                <tbody>
                  {summary.by_region.slice(0, 10).map((r) => {
                    const regDelayed = r.slight_delay_count + r.delayed_count + r.overdue_count;
                    const isActive = selectedRegion === r.region;
                    return (
                      <tr
                        key={r.region}
                        onClick={() => setSelectedRegion(isActive ? "" : r.region)}
                        style={{
                          cursor: "pointer",
                          background: isActive ? "rgba(6,182,212,0.12)" : undefined,
                        }}
                      >
                        <td style={{ fontWeight: 600, color: isActive ? "var(--accent-cyan)" : "var(--text-primary)" }}>
                          {r.region}
                        </td>
                        <td>{r.total_vessels}</td>
                        <td>
                          <span
                            style={{
                              fontWeight: 600,
                              color: r.on_time_pct >= 75 ? "#10b981" : r.on_time_pct >= 50 ? "#f59e0b" : "#ef4444",
                            }}
                          >
                            {r.on_time_pct.toFixed(0)}%
                          </span>
                        </td>
                        <td style={{ color: regDelayed > 0 ? "#f87171" : "var(--text-muted)" }}>
                          {regDelayed}
                        </td>
                        <td>{formatDelayHours(r.avg_delay_hours)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>

        <div className="card">
          <div className="card-header">
            <h3 className="card-title">⚓ Top Delayed Destination Ports</h3>
            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
              {selectedRegion || "Worldwide"}
            </span>
          </div>
          {ports.length === 0 ? (
            <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>
              {loading ? "Loading ports..." : "No port delay data yet."}
            </div>
          ) : (
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Port</th>
                    <th>Inbound</th>
                    <th>Delayed</th>
                    <th>Avg Delay</th>
                  </tr>
                </thead>
                <tbody>
                  {ports.map((p) => (
                    <tr key={p.locode}>
                      <td>
                        <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>{p.port_name}</div>
                        <div style={{ fontSize: 10, color: "var(--text-muted)" }}>
                          {p.locode} · {p.region}
                        </div>
                      </td>
                      <td>{p.inbound_vessels}</td>
                      <td>
                        <span style={{ color: p.delayed_count > 0 ? "#f87171" : "#10b981", fontWeight: 600 }}>
                          {p.delayed_count} ({p.delayed_pct.toFixed(0)}%)
                        </span>
                      </td>
                      <td>{formatDelayHours(p.avg_delay_hours)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      {/* Vessel Schedule Leaderboard */}
      <div className="card">
        <div className="card-header">
          <h3 className="card-title">🚢 Vessel Schedule Leaderboard</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Showing {vessels.length} of {totalVessels} vessels · Click &quot;Map&quot; to view dashed sea-route trail
          </span>
        </div>
        {vessels.length === 0 ? (
          <div style={{ padding: 28, textAlign: "center", color: "var(--text-muted)", fontSize: 13 }}>
            {loading ? "Loading vessel schedules..." : "No vessels match the current schedule filter."}
          </div>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Vessel</th>
                  <th>Destination</th>
                  <th>Status</th>
                  <th>Remaining</th>
                  <th>AIS ETA</th>
                  <th>Projected ETA</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {vessels.map((v) => {
                  const color = getScheduleStatusColor(v.schedule_status);
                  const label = getScheduleStatusLabel(v.schedule_status, v.delay_hours);
                  return (
                    <tr key={v.mmsi}>
                      <td>
                        <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                          {v.name || `MMSI ${v.mmsi}`}
                        </div>
                        <div style={{ fontSize: 10, color: "var(--text-muted)" }}>
                          {v.flag || "—"} {v.dwt ? `· ${formatDwt(v.dwt)}` : ""} {v.last_speed != null ? `· ${v.last_speed.toFixed(1)} kn` : ""}
                        </div>
                      </td>
                      <td>
                        <div style={{ fontWeight: 500, color: "var(--text-primary)" }}>
                          {v.resolved_destination_name || v.raw_destination || "—"}
                        </div>
                        <div style={{ fontSize: 10, color: "var(--text-muted)" }}>
                          {v.resolved_locode ? `${v.resolved_locode} · ` : ""}
                          {v.resolved_region || ""}
                        </div>
                      </td>
                      <td>
                        <span
                          className="badge"
                          style={{
                            background: `${color}22`,
                            color,
                            border: `1px solid ${color}55`,
                          }}
                        >
                          {label}
                        </span>
                      </td>
                      <td>
                        {v.remaining_distance_nm != null
                          ? `${Math.round(v.remaining_distance_nm).toLocaleString()} nm`
                          : "—"}
                      </td>
                      <td style={{ fontSize: 12 }}>{formatShortEta(v.reported_eta)}</td>
                      <td style={{ fontSize: 12, color, fontWeight: 600 }}>
                        {formatShortEta(v.calculated_eta)}
                      </td>
                      <td>
                        <Link
                          href={`/map?mmsi=${v.mmsi}`}
                          style={{
                            padding: "4px 9px",
                            borderRadius: 5,
                            fontSize: 11,
                            fontWeight: 600,
                            color: "var(--accent-cyan)",
                            border: "1px solid rgba(6,182,212,0.4)",
                            background: "rgba(6,182,212,0.1)",
                            textDecoration: "none",
                            whiteSpace: "nowrap",
                          }}
                        >
                          Map →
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
    </section>
  );
}
