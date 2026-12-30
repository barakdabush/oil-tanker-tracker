"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type {
  STSEvent,
  Chokepoint,
  FleetStatus,
  GNSSSpoofingOverviewResponse,
  GNSSSpoofingEvent,
} from "@/lib/types";
import { getApiUrl } from "@/lib/config";
import { STSTypePicker } from "@/components/sts/STSTypePicker";
import { useSTSTypeFilter } from "@/components/sts/useSTSTypeFilter";
import AlertCenter from "@/components/alerts/AlertCenter";
import AlertTrendCharts, { TREND_DAYS } from "@/components/AlertTrendCharts";

function formatDuration(start: string, end?: string | null): string {
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const hours = Math.floor((e - s) / 3600000);
  if (hours < 1) return `${Math.max(1, Math.floor((e - s) / 60000))}m`;
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

function formatDwtCompact(dwt: number): string {
  if (dwt >= 1_000_000) return `${(dwt / 1_000_000).toFixed(2)}M DWT`;
  if (dwt >= 1_000) return `${Math.round(dwt / 1_000)}k DWT`;
  return dwt > 0 ? `${Math.round(dwt)} DWT` : "—";
}

function buildSpoofingReplayHref(ev: GNSSSpoofingEvent): string {
  const startMs = Date.parse(ev.started_at);
  const endMs = ev.ended_at ? Date.parse(ev.ended_at) : Date.now();
  const paddedStart = new Date((Number.isFinite(startMs) ? startMs : Date.now() - 6 * 3600_000) - 3600_000);
  const spanHours =
    Number.isFinite(startMs) && Number.isFinite(endMs)
      ? Math.max(6, Math.min(168, Math.ceil((endMs - startMs) / 3600_000) + 2))
      : 6;
  const params = new URLSearchParams({
    replay_lat: ev.center_lat.toFixed(4),
    replay_lon: ev.center_lon.toFixed(4),
    replay_start: paddedStart.toISOString(),
    replay_hours: String(spanHours),
  });
  return `/map?${params.toString()}`;
}

const TRAFFIC_LABEL: Record<Chokepoint["congestion_status"], string> = {
  normal: "normal",
  congested: "more than normal",
  low: "fewer than normal",
  unknown: "not known",
};

export default function AlertsPage() {
  const [fleetStatus, setFleetStatus] = useState<FleetStatus | null>(null);
  const [stsEvents, setStsEvents] = useState<STSEvent[]>([]);
  const stsFilter = useSTSTypeFilter();
  const shownStsEvents = stsEvents.filter(stsFilter.isShown);
  const [stsLoaded, setStsLoaded] = useState(false);
  const [chokepoints, setChokepoints] = useState<Chokepoint[]>([]);
  const [spoofingOverview, setSpoofingOverview] = useState<GNSSSpoofingOverviewResponse | null>(null);

  useEffect(() => {
    const API = getApiUrl();
    Promise.allSettled([
      fetch(`${API}/api/alerts/sts-events?days=${TREND_DAYS}&limit=200`).then((r) => (r.ok ? r.json() : [])),
      fetch(`${API}/api/alerts/chokepoints`).then((r) => (r.ok ? r.json() : [])),
      fetch(`${API}/api/analytics/fleet-status`).then((r) => (r.ok ? r.json() : null)),
      fetch(`${API}/api/alerts/spoofing-events?hours=168`).then((r) => (r.ok ? r.json() : null)),
    ]).then(([stsRes, cpRes, fleetRes, spoofRes]) => {
      if (stsRes.status === "fulfilled" && Array.isArray(stsRes.value)) {
        setStsEvents(stsRes.value);
      }
      setStsLoaded(true);
      if (cpRes.status === "fulfilled" && Array.isArray(cpRes.value)) {
        setChokepoints(cpRes.value);
      }
      if (fleetRes.status === "fulfilled" && fleetRes.value?.currently_dark != null) {
        setFleetStatus(fleetRes.value);
      }
      if (spoofRes.status === "fulfilled" && spoofRes.value?.kpis) {
        setSpoofingOverview(spoofRes.value);
      }
    });
  }, []);

  const fewerShips = chokepoints.filter((c) => c.congestion_status === "low").length;
  const moreShips = chokepoints.filter((c) => c.congestion_status === "congested").length;

  const spoofKpis = spoofingOverview?.kpis;
  const spoofEvents = spoofingOverview?.events ?? [];

  return (
    <>
      <div className="page-header">
        <h2>Alerts</h2>
        <p>GNSS electronic warfare interference, possibly dark ships, ship-to-ship transfers, and unusual traffic in the straits</p>
      </div>

      <div className="page-body">
        <AlertCenter chokepoints={chokepoints} />

        {/* Stats summary */}
        <div
          className="stats-grid animate-in"
          style={{ marginBottom: 24, gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))" }}
        >
          <div className="stat-card" style={{ "--card-accent": "#f97316" } as React.CSSProperties}>
            <div className="stat-card-label">GNSS / EW Interference</div>
            <div className="stat-card-value">
              {spoofKpis ? `${spoofKpis.active_zones} Active` : "0 Active"}
            </div>
            <div className="stat-card-sub">
              {spoofKpis && spoofKpis.impacted_tankers_24h > 0
                ? `${spoofKpis.impacted_tankers_24h} tankers · ${spoofKpis.estimated_mbbl_24h.toFixed(1)} Mbbl (24h)`
                : `${spoofKpis?.events_7d ?? 0} spoofing bursts (7d)`}
            </div>
            <div className="stat-card-icon">📡</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-red)" } as React.CSSProperties}>
            <div className="stat-card-label">Possibly Dark</div>
            <div className="stat-card-value">{fleetStatus?.currently_dark.toLocaleString() ?? "—"}</div>
            <div className="stat-card-sub">
              Went silent while sailing where we hear ships
              {fleetStatus?.silent_unclear != null &&
                ` · ${fleetStatus.silent_unclear.toLocaleString()} others silent in port, at anchor or unclear`}
            </div>
            <div className="stat-card-icon">⚫</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-purple)" } as React.CSSProperties}>
            <div className="stat-card-label">STS Events</div>
            <div className="stat-card-value">{shownStsEvents.filter((e) => e.status !== "dismissed").length}</div>
            <div className="stat-card-sub">Selected types, 30 days</div>
            <STSTypePicker events={stsEvents} filter={stsFilter} className="map-layer-btn" />
            <div className="stat-card-icon">⚠️</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-amber)" } as React.CSSProperties}>
            <div className="stat-card-label">Unusual Straits</div>
            <div className="stat-card-value">{chokepoints.length > 0 ? fewerShips + moreShips : "—"}</div>
            <div className="stat-card-sub">
              {chokepoints.length > 0 ? `${fewerShips} with fewer ships than normal · ${moreShips} with more` : "Not known"}
            </div>
            <div className="stat-card-icon">🚧</div>
          </div>
        </div>

        {/* GNSS Spoofing / Electronic Warfare Monitor */}
        <div className="panel animate-in" style={{ marginBottom: 24, animationDelay: "0.05s" }} data-testid="gnss-spoofing-panel">
          <div className="panel-header" style={{ flexWrap: "wrap", gap: 10 }}>
            <div>
              <h3>📡 GNSS Spoofing / Electronic Warfare Monitor</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Regional GPS jamming &amp; spoofing sinks pulling ≥5 commercial tankers into one coordinate (7d)
              </span>
            </div>
            {spoofKpis && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
                <span
                  className={`badge ${
                    spoofKpis.peak_severity_24h === "severe"
                      ? "badge-dark"
                      : spoofKpis.peak_severity_24h === "high"
                      ? "badge-congested"
                      : spoofKpis.peak_severity_24h === "moderate"
                      ? "badge-loading"
                      : "badge-normal"
                  }`}
                >
                  24h Peak: {spoofKpis.peak_severity_24h.toUpperCase()}
                </span>
                <span
                  className="badge"
                  style={{
                    background:
                      spoofKpis.trend_7d === "escalating"
                        ? "rgba(239, 68, 68, 0.18)"
                        : spoofKpis.trend_7d === "subsiding"
                        ? "rgba(16, 185, 129, 0.18)"
                        : "rgba(148, 163, 184, 0.16)",
                    color:
                      spoofKpis.trend_7d === "escalating"
                        ? "#fca5a5"
                        : spoofKpis.trend_7d === "subsiding"
                        ? "#6ee7b7"
                        : "#cbd5e1",
                  }}
                >
                  7d Trend:{" "}
                  {spoofKpis.trend_7d === "escalating"
                    ? "↑ Escalating"
                    : spoofKpis.trend_7d === "subsiding"
                    ? "↓ Subsiding"
                    : "→ Stable"}
                </span>
                {spoofKpis.most_affected_region && (
                  <span style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                    Top Zone: <strong>{spoofKpis.most_affected_region}</strong>
                  </span>
                )}
              </div>
            )}
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Region &amp; Sink Coords</th>
                  <th>Severity</th>
                  <th>Window (UTC)</th>
                  <th>Duration</th>
                  <th>Impacted Tankers</th>
                  <th>Oil Capacity</th>
                  <th>Investigate</th>
                </tr>
              </thead>
              <tbody>
                {spoofEvents.map((ev) => (
                  <tr key={ev.id}>
                    <td>
                      <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>{ev.region_name}</div>
                      <div style={{ fontFamily: "monospace", fontSize: 11, color: "var(--text-muted)" }}>
                        {ev.center_lat.toFixed(3)}°, {ev.center_lon.toFixed(3)}°
                      </div>
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          ev.severity === "severe"
                            ? "badge-dark"
                            : ev.severity === "high"
                            ? "badge-congested"
                            : "badge-loading"
                        }`}
                      >
                        {ev.status === "active" ? `ACTIVE · ${ev.severity}` : ev.severity}
                      </span>
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
                      {new Date(ev.started_at).toISOString().slice(5, 16).replace("T", " ")}Z
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>{formatDuration(ev.started_at, ev.ended_at)}</td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <strong>{ev.total_vessel_count}</strong>{" "}
                      <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        (peak {ev.peak_vessel_count})
                      </span>
                    </td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                      {formatDwtCompact(ev.impacted_dwt)}
                      {ev.estimated_mbbl > 0 && (
                        <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                          ~{ev.estimated_mbbl.toFixed(1)} Mbbl
                        </div>
                      )}
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      <Link
                        href={buildSpoofingReplayHref(ev)}
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: 4,
                          padding: "4px 10px",
                          borderRadius: 6,
                          background: "rgba(124, 58, 237, 0.22)",
                          border: "1px solid rgba(167, 139, 250, 0.45)",
                          color: "#ddd6fe",
                          fontSize: 11.5,
                          fontWeight: 600,
                          textDecoration: "none",
                        }}
                      >
                        ⏩ Replay
                      </Link>
                    </td>
                  </tr>
                ))}
                {spoofEvents.length === 0 && (
                  <tr>
                    <td colSpan={7} style={{ textAlign: "center", padding: 28, color: "var(--text-muted)" }}>
                      No regional GNSS spoofing sinks detected in the last 7 days
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* 30-day trends (replace the long dark-fleet and STS tables) */}
        <AlertTrendCharts stsEvents={shownStsEvents} stsLoaded={stsLoaded} />

        {/* Chokepoints */}
          <div className="panel animate-in" style={{ animationDelay: "0.1s" }}>
            <div className="panel-header">
              <h3>🔶 Chokepoints</h3>
              <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Last 24 hours</span>
            </div>
            <div className="panel-body">
              {chokepoints.map((cp) => (
                <div
                  key={cp.id}
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    padding: "12px 0",
                    borderBottom: "1px solid var(--border)",
                  }}
                >
                  <div>
                    <div style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>{cp.name}</div>
                    <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {cp.region}
                      {cp.avg_daily_oil_flow_mbd != null && ` · ${cp.avg_daily_oil_flow_mbd} mb/d`}
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }} title="Tankers heard on one side and then on the other">
                    <div style={{ fontSize: 16, fontWeight: 700, color: "var(--text-primary)" }}>
                      {cp.current_vessel_count ?? "–"}{" "}
                      <span style={{ fontSize: 10.5, fontWeight: 400, color: "var(--text-muted)" }}>
                        {cp.current_vessel_count == null ? "no ships heard here" : "passed"}
                      </span>
                    </div>
                    <span className={`badge badge-${cp.congestion_status}`}>{TRAFFIC_LABEL[cp.congestion_status]}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
      </div>
    </>
  );
}
