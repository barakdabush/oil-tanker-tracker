"use client";

import { useEffect, useState } from "react";
import type { TopRoute } from "@/lib/types";
import PortWatchChart from "@/components/PortWatchChart";
import OilFlowPulseChart from "@/components/OilFlowPulseChart";
import OilOnWaterCard from "@/components/OilOnWaterCard";
import BarrelsMovedCard from "@/components/BarrelsMovedCard";
import { getApiUrl } from "@/lib/config";

function formatBarrels(n: number): string {
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(1) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(0) + "K";
  return String(n);
}

export default function AnalyticsPage() {
  const [routes, setRoutes] = useState<TopRoute[]>([]);

  useEffect(() => {
    fetch(`${getApiUrl()}/api/analytics/top-routes?limit=10`)
      .then((r) => r.json())
      .then((data) => setRoutes(Array.isArray(data) ? data : []))
      .catch(() => setRoutes([]));
  }, []);

  return (
    <>
      <div className="page-header">
        <h2>Analytics</h2>
        <p>Live seaborne oil flow and chokepoint trends</p>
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

        {/* Top routes: only rendered once voyages have been matched */}
        {routes.length > 0 && (
          <div className="panel animate-in" style={{ marginBottom: 24 }}>
            <div className="panel-header">
              <h3>🛤️ Top Tanker Routes</h3>
              <span style={{ fontSize: 12, color: "var(--text-muted)" }}>{routes.length} routes</span>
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
      </div>
    </>
  );
}
