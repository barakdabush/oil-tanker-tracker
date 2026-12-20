"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import type { TopRoute, FleetStatus } from "@/lib/types";
import PortWatchChart from "@/components/PortWatchChart";
import SanctionedVesselsCard from "@/components/SanctionedVesselsCard";
import GlobalScheduleDelaysSection from "@/components/GlobalScheduleDelaysSection";
import OilFlowPulseChart from "@/components/OilFlowPulseChart";
import OilOnWaterCard from "@/components/OilOnWaterCard";
import BarrelsMovedCard from "@/components/BarrelsMovedCard";
import { getApiUrl } from "@/lib/config";

// Dynamically import Recharts components (they don't support SSR well)
const RechartsTooltip = dynamic(
  () => import("recharts").then((m) => m.Tooltip),
  { ssr: false }
);
const ResponsiveContainer = dynamic(
  () => import("recharts").then((m) => m.ResponsiveContainer),
  { ssr: false }
);
const PieChart = dynamic(
  () => import("recharts").then((m) => m.PieChart),
  { ssr: false }
);
const Pie = dynamic(
  () => import("recharts").then((m) => m.Pie),
  { ssr: false }
);

function formatBarrels(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(0) + "K";
  return String(n);
}

function NoDataMessage({ message }: { message?: string }) {
  return (
    <div style={{ textAlign: "center", padding: 40, color: "var(--text-muted)", fontSize: 14 }}>
      {message || "No data available"}
    </div>
  );
}

export default function AnalyticsPage() {
  const [routes, setRoutes] = useState<TopRoute[] | null>(null);
  const [fleet, setFleet] = useState<FleetStatus | null>(null);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
    const API = getApiUrl();
    Promise.all([
      fetch(`${API}/api/analytics/top-routes?limit=10`).then((r) => r.json()).catch(() => null),
      fetch(`${API}/api/analytics/fleet-status`).then((r) => r.json()).catch(() => null),
    ]).then(([routeData, fleetData]) => {
      setRoutes(Array.isArray(routeData) && routeData.length > 0 ? routeData : []);
      setFleet(fleetData?.total_vessels != null ? fleetData : null);
    });
  }, []);

  const pieData = fleet
    ? [
        { name: "In Transit", value: fleet.in_transit, fill: "#06b6d4" },
        { name: "At Port", value: fleet.at_port, fill: "#10b981" },
        { name: "Dark (AIS Off)", value: fleet.currently_dark, fill: "#ef4444" },
        { name: "Out of AIS Range", value: fleet.out_of_range ?? 0, fill: "#64748b" },
      ]
    : [];

  const showRoutes = routes !== null && routes.length > 0;

  return (
    <>
      <div className="page-header">
        <h2>Analytics</h2>
        <p>Live seaborne oil flow, chokepoint trends, schedule delays, sanctions, and fleet breakdown</p>
      </div>

      <div className="page-body">
        {/* Global oil on water: barrels aboard the tracked fleet now (own AIS estimate) */}
        <OilOnWaterCard />

        {/* Barrels moved per day: observed draft jumps + Little's-law global flow */}
        <BarrelsMovedCard />

        {/* Seaborne Oil Flow Pulse & Unified Daily Feature Explorer */}
        <OilFlowPulseChart />

        {/* IMF PortWatch 5-Year Satellite-AIS Chokepoint Baseline */}
        <PortWatchChart />

        {/* Global Vessel Schedule & Delay Intelligence */}
        <GlobalScheduleDelaysSection />

        {/* OFAC SDN Sanctioned Tankers */}
        <SanctionedVesselsCard />

        {/* Routes (when available) + Fleet Breakdown */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: showRoutes ? "repeat(auto-fit, minmax(320px, 1fr))" : "1fr",
            gap: 16,
            marginBottom: 24,
          }}
        >
          {showRoutes && routes && (
            <div className="panel animate-in" style={{ animationDelay: "0.1s" }}>
              <div className="panel-header">
                <h3>🛤️ Top Tanker Routes</h3>
                <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  {routes.length} routes
                </span>
              </div>
              <div style={{ overflowX: "auto" }}>
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>#</th>
                      <th>Origin → Destination</th>
                      <th>Voyages</th>
                      <th>Total Volume</th>
                    </tr>
                  </thead>
                  <tbody>
                    {routes.map((r, i) => (
                      <tr key={i}>
                        <td style={{ fontWeight: 700, color: "var(--accent-cyan)" }}>{i + 1}</td>
                        <td>
                          <span style={{ color: "var(--text-primary)" }}>{r.origin_port}</span>
                          <span style={{ color: "var(--text-muted)", margin: "0 6px" }}>→</span>
                          <span style={{ color: "var(--text-primary)" }}>{r.destination_port}</span>
                        </td>
                        <td style={{ fontWeight: 600 }}>{r.voyage_count}</td>
                        <td style={{ fontWeight: 600, color: "var(--accent-emerald)" }}>
                          {formatBarrels(r.total_volume_barrels)} bbl
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {/* Fleet Status */}
          <div className="panel animate-in" data-testid="fleet-breakdown-panel" style={{ animationDelay: "0.2s" }}>
            <div className="panel-header">
              <h3>🚢 Fleet Breakdown</h3>
              {fleet && (
                <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
                  {fleet.total_vessels.toLocaleString()} commercial tankers
                </span>
              )}
            </div>
            {!fleet ? (
              <NoDataMessage />
            ) : (
              <div
                className="panel-body"
                style={{
                  display: "grid",
                  gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))",
                  gap: 20,
                  alignItems: "center",
                }}
              >
                <div style={{ width: "100%", height: 210 }}>
                  {mounted && (
                    <ResponsiveContainer width="100%" height={210}>
                      <PieChart>
                        <Pie
                          data={pieData}
                          cx="50%"
                          cy="50%"
                          innerRadius={55}
                          outerRadius={82}
                          paddingAngle={3}
                          dataKey="value"
                          nameKey="name"
                          stroke="none"
                        />
                        <RechartsTooltip
                          contentStyle={{
                            background: "#1a2332",
                            border: "1px solid #2a3548",
                            borderRadius: 8,
                            color: "#f1f5f9",
                            fontSize: 12,
                          }}
                          formatter={(value: unknown, name: unknown) => [
                            `${Number(value).toLocaleString()} tankers`,
                            String(name),
                          ]}
                        />
                      </PieChart>
                    </ResponsiveContainer>
                  )}
                </div>
                <div style={{ width: "100%" }}>
                  {pieData.map((d, i) => (
                    <div
                      key={d.name}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        padding: "8px 0",
                        borderBottom: i < pieData.length - 1 ? "1px solid var(--border)" : "none",
                        fontSize: 13,
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                        <div
                          style={{
                            width: 10,
                            height: 10,
                            borderRadius: 3,
                            background: d.fill,
                          }}
                        />
                        <span style={{ color: "var(--text-secondary)" }}>{d.name}</span>
                      </div>
                      <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                        {d.value.toLocaleString()}
                      </span>
                    </div>
                  ))}
                  <div
                    style={{
                      marginTop: 10,
                      paddingTop: 10,
                      borderTop: "1px dashed rgba(148, 163, 184, 0.2)",
                      display: "flex",
                      justifyContent: "space-between",
                      gap: 12,
                      fontSize: 12,
                      color: "var(--text-muted)",
                    }}
                  >
                    <span>
                      Cargo Laden:{" "}
                      <strong style={{ color: "#f59e0b" }}>{fleet.loaded.toLocaleString()}</strong>
                    </span>
                    <span>
                      Ballast:{" "}
                      <strong style={{ color: "#3b82f6" }}>{fleet.ballast.toLocaleString()}</strong>
                    </span>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  );
}
