"use client";

import { useCallback, useEffect, useState } from "react";
import { getApiUrl } from "@/lib/config";

interface AISSourceStats {
  connected?: boolean;
  messages_received?: number;
  last_message_at?: string | null;
}

interface ServiceHealth {
  name: string;
  label: string;
  status: "healthy" | "degraded" | "down" | "unknown";
  errors_1h: number;
  warnings_1h: number;
  last_log_at: string | null;
  ais_sources?: Record<string, AISSourceStats>;
  telemetry?: Record<string, number>;
}

interface PipelineFreshness {
  name: string;
  source: string;
  latest_at: string | null;
  fetched_at?: string | null;
  count: number;
  count_label: string;
  status: "healthy" | "degraded" | "stale" | "empty";
}

interface ServerResources {
  window_minutes: number;
  cpu_count: number;
  cpu_pct: number;
  cpu_avg_15m_pct: number;
  load_avg_1m: number;
  load_avg_5m: number;
  load_avg_15m: number;
  mem_total_gb: number;
  mem_used_gb: number;
  mem_available_gb: number;
  mem_pct: number;
  mem_avg_15m_pct: number;
  swap_total_gb: number;
  swap_used_gb: number;
  swap_pct: number;
  disk_total_gb: number;
  disk_used_gb: number;
  disk_free_gb: number;
  disk_pct: number;
}

interface HealthResponse {
  checked_at: string;
  server_resources?: ServerResources;
  services: ServiceHealth[];
  pipelines: PipelineFreshness[];
}

function formatTimeAgo(iso: string | null | undefined): string {
  if (!iso) return "Never";
  const ts = new Date(iso).getTime();
  if (Number.isNaN(ts)) return iso;
  const diffSec = Math.max(0, Math.floor((Date.now() - ts) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  const mins = Math.floor(diffSec / 60);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

function statusBadgeClass(status: string): string {
  switch (status) {
    case "healthy":
      return "badge-normal";
    case "degraded":
    case "stale":
      return "badge-congested";
    case "down":
    case "empty":
      return "badge-dark";
    default:
      return "badge-loading";
  }
}

function serviceAccent(status: string): string {
  switch (status) {
    case "healthy":
      return "var(--accent-green, #10b981)";
    case "degraded":
      return "var(--accent-amber, #f59e0b)";
    case "down":
      return "var(--accent-red, #ef4444)";
    default:
      return "var(--accent-cyan, #06b6d4)";
  }
}

export default function SystemPage() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [autoRefresh, setAutoRefresh] = useState(true);

  const fetchAll = useCallback(async () => {
    try {
      const res = await fetch(`${getApiUrl()}/api/system/health`);
      if (res.ok) {
        setHealth((await res.json()) as HealthResponse);
        setError(null);
      } else {
        setError(`Health API returned ${res.status}`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to fetch system status");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(fetchAll, 10000);
    return () => clearInterval(timer);
  }, [autoRefresh, fetchAll]);

  return (
    <>
      <div className="page-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-end", gap: 16, flexWrap: "wrap" }}>
        <div>
          <h2>System Health</h2>
          <p>
            Container status and data pipeline freshness
            {health?.checked_at ? ` · Checked ${formatTimeAgo(health.checked_at)}` : ""}
          </p>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13, color: "var(--text-secondary)", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
            />
            Auto-refresh (10s)
          </label>
          <button
            type="button"
            onClick={fetchAll}
            style={{
              padding: "6px 14px",
              borderRadius: 8,
              border: "1px solid var(--border-color)",
              background: "var(--bg-card)",
              color: "var(--text-primary)",
              fontSize: 13,
              fontWeight: 600,
              cursor: "pointer",
            }}
          >
            ↻ Refresh
          </button>
        </div>
      </div>

      <div className="page-body">
        {error && (
          <div
            className="panel"
            style={{
              marginBottom: 20,
              padding: "12px 16px",
              borderColor: "rgba(239, 68, 68, 0.4)",
              color: "#f87171",
              fontSize: 13,
            }}
          >
            Failed to load system status: {error}
          </div>
        )}

        {/* Server Resources Bar (CPU, RAM, Swap, Disk + 15m avg) */}
        {health?.server_resources && (() => {
          const r = health.server_resources;
          const barColor = (pct: number) =>
            pct >= 85 ? "#ef4444" : pct >= 70 ? "#f59e0b" : "#10b981";
          const items = [
            {
              key: "cpu",
              label: `CPU (${r.cpu_count} vCPU)`,
              value: `${r.cpu_pct.toFixed(0)}%`,
              pct: r.cpu_pct,
              sub: `${r.window_minutes}m avg ${r.cpu_avg_15m_pct.toFixed(0)}% · load ${r.load_avg_1m.toFixed(2)} / ${r.load_avg_5m.toFixed(2)} / ${r.load_avg_15m.toFixed(2)}`,
            },
            {
              key: "ram",
              label: "RAM (Memory)",
              value: `${r.mem_used_gb.toFixed(2)} / ${r.mem_total_gb.toFixed(2)} GB (${r.mem_pct.toFixed(0)}%)`,
              pct: r.mem_pct,
              sub: `${r.window_minutes}m avg ${r.mem_avg_15m_pct.toFixed(0)}% · ${r.mem_available_gb.toFixed(2)} GB avail`,
            },
            {
              key: "swap",
              label: "Swap",
              value:
                r.swap_total_gb > 0
                  ? `${r.swap_used_gb.toFixed(2)} / ${r.swap_total_gb.toFixed(2)} GB (${r.swap_pct.toFixed(0)}%)`
                  : "Disabled (0 GB)",
              pct: r.swap_pct,
              sub: r.swap_total_gb > 0 ? "High swap indicates RAM pressure" : "No swap configured on host",
            },
            {
              key: "disk",
              label: "Disk (/)",
              value: `${r.disk_used_gb.toFixed(1)} / ${r.disk_total_gb.toFixed(1)} GB (${r.disk_pct.toFixed(0)}%)`,
              pct: r.disk_pct,
              sub: `${r.disk_free_gb.toFixed(1)} GB free`,
            },
          ];
          return (
            <div
              className="panel animate-in"
              data-testid="server-resources-bar"
              style={{ marginBottom: 20, padding: "14px 18px" }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 12, gap: 12, flexWrap: "wrap" }}>
                <div style={{ fontSize: 13, fontWeight: 700, color: "var(--text-primary)" }}>
                  🖥️ Host Server Resources
                </div>
                <div style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
                  Live + rolling {r.window_minutes}-min avg
                </div>
              </div>
              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
                  gap: 14,
                }}
              >
                {items.map((item) => {
                  const color = barColor(item.pct);
                  return (
                    <div key={item.key}>
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 8, marginBottom: 5 }}>
                        <span style={{ fontSize: 11.5, fontWeight: 600, color: "var(--text-secondary)" }}>
                          {item.label}
                        </span>
                        <span style={{ fontSize: 12, fontWeight: 700, color, fontVariantNumeric: "tabular-nums" }}>
                          {item.value}
                        </span>
                      </div>
                      <div
                        style={{
                          height: 6,
                          borderRadius: 999,
                          background: "rgba(148, 163, 184, 0.16)",
                          overflow: "hidden",
                        }}
                      >
                        <div
                          style={{
                            width: `${Math.max(2, Math.min(100, item.pct))}%`,
                            height: "100%",
                            borderRadius: 999,
                            background: color,
                            transition: "width 0.3s ease",
                          }}
                        />
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4, fontVariantNumeric: "tabular-nums" }}>
                        {item.sub}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          );
        })()}

        {/* Service Cards */}
        <div className="stats-grid animate-in" style={{ marginBottom: 24 }}>
          {(health?.services ?? []).map((svc) => (
            <div
              key={svc.name}
              className="stat-card"
              style={{ "--card-accent": serviceAccent(svc.status) } as React.CSSProperties}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
                <div className="stat-card-label" style={{ marginBottom: 0 }}>{svc.label}</div>
                <span className={`badge ${statusBadgeClass(svc.status)}`}>{svc.status}</span>
              </div>

              <div style={{ display: "flex", gap: 16, fontSize: 13, marginTop: 6 }}>
                <span>
                  Errors (1h):{" "}
                  <strong style={{ color: svc.errors_1h > 0 ? "#f87171" : "var(--text-primary)" }}>
                    {svc.errors_1h}
                  </strong>
                </span>
                <span>
                  Warnings:{" "}
                  <strong style={{ color: svc.warnings_1h > 0 ? "#fbbf24" : "var(--text-primary)" }}>
                    {svc.warnings_1h}
                  </strong>
                </span>
              </div>

              <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 8 }}>
                Last activity: {formatTimeAgo(svc.last_log_at)}
              </div>

              {svc.ais_sources && Object.keys(svc.ais_sources).length > 0 && (
                <div style={{ marginTop: 10, paddingTop: 8, borderTop: "1px solid var(--border-color)", fontSize: 11, color: "var(--text-secondary)", display: "flex", flexDirection: "column", gap: 4 }}>
                  {Object.entries(svc.ais_sources)
                    .filter(([, st]) => st && typeof st === "object")
                    .map(([srcName, st]) => (
                      <div key={srcName} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                        <span>
                          {st.connected ? "🟢" : "🔴"} {srcName}
                        </span>
                        <span style={{ fontFamily: "monospace" }}>
                          {(st.messages_received ?? 0).toLocaleString()} msgs
                        </span>
                      </div>
                    ))}
                  {svc.telemetry && Object.keys(svc.telemetry).length > 0 && (
                    <div style={{ marginTop: 4, paddingTop: 4, borderTop: "1px dashed rgba(148,163,184,0.2)", fontSize: 10.5, color: "var(--text-muted)" }}>
                      {[
                        svc.telemetry.known_tankers != null ? `${svc.telemetry.known_tankers.toLocaleString()} tankers` : null,
                        svc.telemetry.known_short_vessels != null ? `${svc.telemetry.known_short_vessels.toLocaleString()} filtered (<60m)` : null,
                        svc.telemetry.pending_positions != null ? `${svc.telemetry.pending_positions.toLocaleString()} buffered` : null,
                      ]
                        .filter(Boolean)
                        .join(" · ")}
                    </div>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>

        {/* Data Pipeline Freshness */}
        <div className="panel animate-in" style={{ marginBottom: 24, animationDelay: "0.05s" }}>
          <div className="panel-header" style={{ flexWrap: "wrap", gap: 8 }}>
            <h3>📡 Data Pipeline Freshness</h3>
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Latest ingested records &amp; upstream sync status
            </span>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>Pipeline</th>
                  <th>Source</th>
                  <th>Status</th>
                  <th>Latest Data</th>
                  <th>Last Sync</th>
                  <th>Records</th>
                </tr>
              </thead>
              <tbody>
                {(health?.pipelines ?? []).map((p) => (
                  <tr key={p.name}>
                    <td style={{ fontWeight: 600 }}>{p.name}</td>
                    <td style={{ color: "var(--text-secondary)", fontSize: 12 }}>{p.source}</td>
                    <td>
                      <span className={`badge ${statusBadgeClass(p.status)}`}>{p.status}</span>
                    </td>
                    <td style={{ fontFamily: "monospace", fontSize: 12, whiteSpace: "nowrap" }}>
                      {p.latest_at ? formatTimestamp(p.latest_at) : "—"}
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
                      {formatTimeAgo(p.fetched_at ?? p.latest_at)}
                    </td>
                    <td style={{ fontFamily: "monospace", fontSize: 12, whiteSpace: "nowrap" }}>
                      {p.count.toLocaleString()} <span style={{ color: "var(--text-muted)" }}>{p.count_label}</span>
                    </td>
                  </tr>
                ))}
                {!loading && (!health || health.pipelines.length === 0) && (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", color: "var(--text-muted)", padding: 24 }}>
                      No pipeline metrics available.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  );
}
