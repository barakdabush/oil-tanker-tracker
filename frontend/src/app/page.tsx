"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import type { DashboardStats, FleetStatus, NewsEventResponse } from "@/lib/types";
import { getApiUrl } from "@/lib/config";
import BottomLineCard from "@/components/BottomLineCard";
import OilOnWaterCard from "@/components/OilOnWaterCard";
import SimilarEventsHistory from "@/components/similar-events/SimilarEventsHistory";
import { sharedScalePct } from "@/lib/similarEvents";

function formatBarrels(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + "M bbl";
  if (n >= 1_000) return (n / 1_000).toFixed(0) + "K bbl";
  return n.toFixed(0) + " bbl";
}

/** The other ships are silent. Every ship is in one group. */
function heardNow(fleet: FleetStatus): number {
  return fleet.in_transit + fleet.at_port + fleet.waiting + fleet.stopped_at_sea + fleet.state_unknown;
}

function timeAgo(dateStr: string | null): string {
  if (!dateStr) return "—";
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

export default function DashboardPage() {
  const [stats, setStats] = useState<DashboardStats | null>(null);
  const [topNews, setTopNews] = useState<NewsEventResponse[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const API = getApiUrl();
    Promise.allSettled([
      fetch(`${API}/api/analytics/dashboard`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
      fetch(`${API}/api/news/events?days=3&sort_by=rank&limit=5&symbol=BZ%3DF`, { cache: "no-store" }).then((r) =>
        r.ok ? r.json() : []
      ),
    ])
      .then(([dashRes, newsRes]) => {
        if (dashRes.status === "fulfilled" && dashRes.value) setStats(dashRes.value);
        if (newsRes.status === "fulfilled" && Array.isArray(newsRes.value)) setTopNews(newsRes.value);
        setLoading(false);
      })
      .catch(() => {
        setLoading(false);
      });
  }, []);

  const newsScalePct = sharedScalePct(topNews.map((ev) => ev.prediction));
  /** "—" while loading and after a failed request: unknown is not 0. */
  const count = (ships: number | undefined) => ships?.toLocaleString() ?? "—";
  const fleet = stats?.fleet;
  const missing = loading ? "Loading…" : "Could not load";

  return (
    <>
      <div className="page-header">
        <h2>Dashboard</h2>
        <p>Global oil tanker fleet overview — real-time monitoring &amp; oil price outlook</p>
      </div>

      <div className="page-body">
        {/* Hero Bottom-Line Oil Price Predictor */}
        <BottomLineCard compact />

        {/* Stats Cards */}
        <div
          className="stats-grid animate-in"
          style={{ marginBottom: 24, gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}
        >
          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-blue)" } as React.CSSProperties}
          >
            <div className="stat-card-label">Total Fleet</div>
            <div className="stat-card-value">{count(fleet?.total_vessels)}</div>
            <div className="stat-card-icon">🚢</div>
            <div className="stat-card-sub">
              {fleet ? `Tankers we ever heard · ${count(heardNow(fleet))} of them in the last 6 hours` : missing}
            </div>
          </div>

          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-cyan)" } as React.CSSProperties}
          >
            <div className="stat-card-label">In Transit</div>
            <div className="stat-card-value">{count(fleet?.in_transit)}</div>
            <div className="stat-card-icon">🌊</div>
            <div className="stat-card-sub">{fleet ? "Sailing, heard in the last 6 hours" : missing}</div>
          </div>

          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-emerald)" } as React.CSSProperties}
          >
            <div className="stat-card-label">At Berth</div>
            <div className="stat-card-value">{count(fleet?.at_port)}</div>
            <div className="stat-card-icon">⚓</div>
            <div className="stat-card-sub">{fleet ? `${count(fleet.waiting)} more wait at anchor near a port` : missing}</div>
          </div>

          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-red)" } as React.CSSProperties}
          >
            <div className="stat-card-label">Possibly Dark</div>
            <div className="stat-card-value">{count(fleet?.currently_dark)}</div>
            <div className="stat-card-icon">⚫</div>
            <div className="stat-card-sub">{fleet ? "Went silent while sailing where we hear ships" : missing}</div>
          </div>

          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-amber)" } as React.CSSProperties}
          >
            <div className="stat-card-label">Port Cargo, 24 h</div>
            <div className="stat-card-value">{stats ? formatBarrels(stats.daily_volume_barrels) : "—"}</div>
            <div className="stat-card-icon">🛢️</div>
            <div className="stat-card-sub">{stats ? "Estimate: loaded plus unloaded at ports we hear" : missing}</div>
          </div>

          <div
            className="stat-card"
            style={{ "--card-accent": "var(--accent-purple)" } as React.CSSProperties}
          >
            <div className="stat-card-label">Active Alerts</div>
            <div className="stat-card-value">{count(stats?.active_alerts)}</div>
            <div className="stat-card-icon">🚨</div>
            <div className="stat-card-sub">
              {stats
                ? `Possibly dark ${count(stats.fleet.currently_dark)} · Unusual straits ${count(stats.unusual_chokepoints)} · Possible ship-to-ship transfers ${count(stats.ongoing_sts_events)} · My alerts ${count(stats.rule_alerts)}`
                : missing}
            </div>
          </div>
        </div>

        {/* Oil on water: barrels aboard the tracked fleet, with its trend */}
        <OilOnWaterCard />

        {/* Top news, with what the oil price did after similar past events */}
        <div className="panel animate-in" style={{ animationDelay: "0.1s" }}>
          <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
            <h3>📰 Top Oil News &amp; Past Price Moves</h3>
            <Link href="/news" style={{ fontSize: 12, color: "#38bdf8", textDecoration: "none" }}>
              Open News Intelligence →
            </Link>
          </div>
          {topNews.length === 0 ? (
            <div className="empty-state">
              <div className="empty-state-icon">📰</div>
              <div className="empty-state-text">
                No recent ranked news events yet. Visit News Intelligence to fetch live feeds.
              </div>
            </div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: 10, padding: "12px 16px" }}>
              {topNews.map((ev) => {
                return (
                  <div
                    key={ev.id}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 12,
                      padding: "10px 12px",
                      borderRadius: 8,
                      background: "rgba(15, 23, 42, 0.55)",
                      border: "1px solid var(--border)",
                      flexWrap: "wrap",
                    }}
                  >
                    <div style={{ flex: 1, minWidth: 220 }}>
                      <div style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)", marginBottom: 3 }}>
                        {ev.headline}
                      </div>
                      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                        {ev.event_type_label} · {timeAgo(ev.first_seen_at)}
                      </div>
                    </div>
                    {ev.prediction && (
                      <div
                        style={{
                          padding: "7px 10px",
                          borderRadius: 8,
                          background: "rgba(2, 6, 23, 0.65)",
                          border: "1px solid var(--border)",
                          flex: "0 1 250px",
                          minWidth: 220,
                        }}
                      >
                        <SimilarEventsHistory prediction={ev.prediction} oilName="Brent" scalePct={newsScalePct} />
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </>
  );
}
