"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type { AISGap, STSEvent, Chokepoint, FleetStatus } from "@/lib/types";
import { getApiUrl } from "@/lib/config";

type DarkFilter = "dark" | "open" | "resolved";

function formatDuration(start: string, end?: string | null): string {
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const hours = Math.floor((e - s) / 3600000);
  if (hours < 1) return `${Math.floor((e - s) / 60000)}m`;
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

export default function AlertsPage() {
  const [darkFleet, setDarkFleet] = useState<AISGap[]>([]);
  const [darkLoading, setDarkLoading] = useState<boolean>(true);
  const [darkFilter, setDarkFilter] = useState<DarkFilter>("dark");
  const [fleetStatus, setFleetStatus] = useState<FleetStatus | null>(null);
  const [stsEvents, setStsEvents] = useState<STSEvent[]>([]);
  const [chokepoints, setChokepoints] = useState<Chokepoint[]>([]);

  useEffect(() => {
    const API = getApiUrl();
    Promise.allSettled([
      fetch(`${API}/api/alerts/sts-events`).then((r) => (r.ok ? r.json() : [])),
      fetch(`${API}/api/alerts/chokepoints`).then((r) => (r.ok ? r.json() : [])),
      fetch(`${API}/api/analytics/fleet-status`).then((r) => (r.ok ? r.json() : null)),
    ]).then(([stsRes, cpRes, fleetRes]) => {
      if (stsRes.status === "fulfilled" && Array.isArray(stsRes.value)) {
        setStsEvents(stsRes.value);
      }
      if (cpRes.status === "fulfilled" && Array.isArray(cpRes.value)) {
        setChokepoints(cpRes.value);
      }
      if (fleetRes.status === "fulfilled" && fleetRes.value?.currently_dark != null) {
        setFleetStatus(fleetRes.value);
      }
    });
  }, []);

  useEffect(() => {
    const API = getApiUrl();
    const qs =
      darkFilter === "dark"
        ? "?status=dark,extended_dark&limit=50"
        : darkFilter === "resolved"
        ? "?status=resolved&limit=50"
        : "?limit=50";

    setDarkLoading(true);
    fetch(`${API}/api/alerts/dark-fleet${qs}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((df) => {
        setDarkFleet(Array.isArray(df) ? df : []);
      })
      .catch(() => {
        setDarkFleet([]);
      })
      .finally(() => {
        setDarkLoading(false);
      });
  }, [darkFilter]);

  const totalDarkCount =
    fleetStatus?.currently_dark != null
      ? fleetStatus.currently_dark
      : darkFleet.filter((g) => g.status !== "resolved").length;

  return (
    <>
      <div className="page-header">
        <h2>Alerts</h2>
        <p>Dark fleet monitoring, ship-to-ship transfers, and chokepoint congestion</p>
      </div>

      <div className="page-body">
        {/* Stats summary */}
        <div
          className="stats-grid animate-in"
          style={{ marginBottom: 24, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}
        >
          <div className="stat-card" style={{ "--card-accent": "var(--accent-red)" } as React.CSSProperties}>
            <div className="stat-card-label">Dark Vessels</div>
            <div className="stat-card-value">{totalDarkCount.toLocaleString()}</div>
            <div className="stat-card-sub">AIS transponder off &gt; 6h</div>
            <div className="stat-card-icon">⚫</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-purple)" } as React.CSSProperties}>
            <div className="stat-card-label">STS Events</div>
            <div className="stat-card-value">{stsEvents.filter((e) => e.status !== "dismissed").length}</div>
            <div className="stat-card-sub">Offshore tanker encounters (30d)</div>
            <div className="stat-card-icon">⚠️</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-amber)" } as React.CSSProperties}>
            <div className="stat-card-label">Congested</div>
            <div className="stat-card-value">{chokepoints.filter((c) => c.congestion_status === "congested").length}</div>
            <div className="stat-card-sub">Chokepoints above threshold now</div>
            <div className="stat-card-icon">🚧</div>
          </div>
        </div>

        {/* Dark Fleet Table */}
        <div className="panel animate-in" style={{ marginBottom: 24, animationDelay: "0.1s" }}>
          <div className="panel-header" style={{ flexWrap: "wrap", gap: 10 }}>
            <div>
              <h3>⚫ Dark Fleet Monitor</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                Showing top {darkFleet.length} gaps · sorted by severity &amp; recency
              </span>
            </div>
            <div
              style={{
                display: "inline-flex",
                background: "rgba(15, 23, 42, 0.7)",
                border: "1px solid var(--border)",
                borderRadius: 6,
                padding: 2,
                gap: 2,
              }}
            >
              {(
                [
                  { id: "dark", label: "Dark Only" },
                  { id: "open", label: "All Open" },
                  { id: "resolved", label: "Resolved & Spoofing" },
                ] as const
              ).map((tab) => (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => setDarkFilter(tab.id)}
                  style={{
                    padding: "4px 10px",
                    fontSize: 11.5,
                    fontWeight: 600,
                    borderRadius: 4,
                    border: "none",
                    cursor: "pointer",
                    background: darkFilter === tab.id ? "rgba(239, 68, 68, 0.2)" : "transparent",
                    color: darkFilter === tab.id ? "#fca5a5" : "var(--text-muted)",
                  }}
                >
                  {tab.label}
                </button>
              ))}
            </div>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Vessel</th>
                  <th>Status</th>
                  <th>Date</th>
                  <th>Duration</th>
                  <th>Last Position</th>
                  <th>Distance Jumped</th>
                  <th>Spoofing</th>
                </tr>
              </thead>
              <tbody>
                {darkFleet.map((gap) => (
                  <tr key={gap.id}>
                    <td>
                      <Link
                        href={`/map?mmsi=${gap.mmsi}`}
                        style={{ color: "var(--accent-cyan)", textDecoration: "none", fontWeight: 600 }}
                      >
                        {gap.vessel_name || `MMSI ${gap.mmsi}`}
                      </Link>
                      <div style={{ fontFamily: "monospace", fontSize: 11, color: "var(--text-muted)" }}>
                        {gap.mmsi}
                      </div>
                    </td>
                    <td>
                      <span
                        className={`badge ${
                          gap.status === "extended_dark"
                            ? "badge-dark"
                            : gap.status === "dark"
                            ? "badge-congested"
                            : gap.status === "monitoring"
                            ? "badge-loading"
                            : "badge-normal"
                        }`}
                      >
                        {gap.status.replace("_", " ")}
                      </span>
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
                      {new Date(gap.gap_start).toLocaleDateString()}
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>{formatDuration(gap.gap_start, gap.gap_end)}</td>
                    <td style={{ fontFamily: "monospace", fontSize: 12, whiteSpace: "nowrap" }}>
                      {gap.last_known_lat != null && gap.last_known_lon != null
                        ? `${gap.last_known_lat.toFixed(2)}°, ${gap.last_known_lon.toFixed(2)}°`
                        : "—"}
                    </td>
                    <td style={{ whiteSpace: "nowrap" }}>
                      {gap.distance_jumped_km ? (
                        <span style={{ color: gap.distance_jumped_km > 500 ? "var(--accent-red)" : "var(--text-secondary)" }}>
                          {gap.distance_jumped_km.toFixed(0)} km
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      {gap.spoofing_suspected ? (
                        <span style={{ color: "var(--accent-red)", fontWeight: 700 }}>⚠ YES</span>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                ))}
                {!darkLoading && darkFleet.length === 0 && (
                  <tr>
                    <td colSpan={7} style={{ textAlign: "center", padding: 24, color: "var(--text-muted)" }}>
                      No AIS gap records in this filter view.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Two columns: STS + Chokepoints */}
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))", gap: 16 }}>
          {/* STS Events */}
          <div className="panel animate-in" style={{ animationDelay: "0.2s" }}>
            <div className="panel-header">
              <h3>⚠️ Ship-to-Ship Transfers</h3>
            </div>
            <div style={{ overflowX: "auto" }}>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Status</th>
                    <th>Date</th>
                    <th>Vessels</th>
                    <th>Duration</th>
                    <th>Confidence</th>
                  </tr>
                </thead>
                <tbody>
                  {stsEvents.map((evt) => (
                    <tr key={evt.id}>
                      <td>
                        <span className={`badge badge-${evt.status}`}>{evt.status}</span>
                      </td>
                      <td style={{ fontSize: 11, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
                        {new Date(evt.start_time).toLocaleDateString()}
                      </td>
                      <td style={{ fontSize: 12 }}>
                        <div>
                          <Link
                            href={`/map?mmsi=${evt.vessel_a_mmsi}`}
                            style={{ color: "var(--accent-cyan)", textDecoration: "none", fontWeight: 600 }}
                          >
                            {evt.vessel_a_name || evt.vessel_a_mmsi}
                          </Link>
                        </div>
                        <div>
                          <Link
                            href={`/map?mmsi=${evt.vessel_b_mmsi}`}
                            style={{ color: "var(--text-secondary)", textDecoration: "none", fontFamily: evt.vessel_b_name ? undefined : "monospace" }}
                          >
                            {evt.vessel_b_name || evt.vessel_b_mmsi}
                          </Link>
                        </div>
                      </td>
                      <td style={{ whiteSpace: "nowrap" }}>{formatDuration(evt.start_time, evt.end_time)}</td>
                      <td>
                        {evt.confidence ? (
                          <span
                            style={{
                              color: evt.confidence > 0.7 ? "var(--accent-red)" : "var(--accent-amber)",
                              fontWeight: 600,
                            }}
                          >
                            {(evt.confidence * 100).toFixed(0)}%
                          </span>
                        ) : (
                          "—"
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Chokepoints */}
          <div className="panel animate-in" style={{ animationDelay: "0.3s" }}>
            <div className="panel-header">
              <h3>🔶 Chokepoint Status</h3>
              <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Active in zone now</span>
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
                      {cp.region} · {cp.avg_daily_oil_flow_mbd} mb/d
                    </div>
                  </div>
                  <div style={{ textAlign: "right" }} title="Tankers currently inside this chokepoint polygon">
                    <div style={{ fontSize: 16, fontWeight: 700, color: "var(--text-primary)" }}>
                      {cp.current_vessel_count}{" "}
                      <span style={{ fontSize: 10.5, fontWeight: 400, color: "var(--text-muted)" }}>in zone now</span>
                    </div>
                    <span className={`badge badge-${cp.congestion_status}`}>{cp.congestion_status}</span>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>
    </>
  );
}
