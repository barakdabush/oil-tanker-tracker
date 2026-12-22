import React from "react";
import Link from "next/link";
import type { MedianComparison, Port, PortOverview } from "@/lib/types";
import type { DockSize } from "./VesselDetailPanel";

function formatHours(hours: number): string {
  return `${hours}h`;
}

function ComparisonTile({
  label,
  figure,
  format = String,
  basis,
}: {
  label: string;
  figure: MedianComparison;
  format?: (value: number) => string;
  basis: string;
}) {
  const { value, median, pct_of_median: pct } = figure;
  return (
    <StatTile label={label} testId={label}>
      <div style={{ fontSize: 18, fontWeight: 700 }}>
        {value != null ? format(value) : "—"}
        {pct != null && (
          <span style={{ fontSize: 12, fontWeight: 600, marginLeft: 6, color: "var(--text-secondary)" }}>
            ({pct}% of median)
          </span>
        )}
      </div>
      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
        {median != null ? `median ${format(median)} · ${basis}` : "not enough history for a median"}
      </div>
    </StatTile>
  );
}

function StatTile({ label, testId, children }: { label: string; testId: string; children: React.ReactNode }) {
  return (
    <div data-testid={`port-stat-${testId.toLowerCase().replaceAll(" ", "-")}`}>
      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{label}</div>
      {children}
    </div>
  );
}

export function PortDetailPanel({
  port,
  overview,
  failed,
  onClose,
  dockSize = "compact",
  onCycleDockSize,
}: {
  port: Port;
  overview: PortOverview | null;
  failed: boolean;
  onClose: () => void;
  dockSize?: DockSize;
  onCycleDockSize?: () => void;
}) {
  return (
    <div className="detail-panel-shell" data-testid="port-detail-panel">
      <div
        className="detail-panel-header"
        style={{
          background: "var(--bg-card)",
          padding: "10px 16px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 12,
          flexShrink: 0,
        }}
      >
        <div style={{ display: "flex", alignItems: "baseline", gap: 10, flexWrap: "wrap", minWidth: 0 }}>
          <h3 style={{ margin: 0, fontSize: 14, fontWeight: 700 }}>⚓ {port.name}</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {port.country} · showing only this port&apos;s vessels
          </span>
          <Link href={`/ports?port_id=${port.id}`} style={{ fontSize: 12, color: "#38bdf8" }}>
            View Port Stats →
          </Link>
        </div>
        <div className="detail-panel-actions">
          {onCycleDockSize && (
            <button
              type="button"
              className="dock-resize-btn"
              onClick={onCycleDockSize}
              aria-label="Resize panel"
              title="Resize panel"
            >
              {dockSize === "expanded" ? "▼" : "▲"}
            </button>
          )}
          <button type="button" className="dock-close-btn" onClick={onClose} aria-label="Close port details">
            ✕
          </button>
        </div>
      </div>

      <div className="detail-panel-body" style={{ padding: "12px 16px", overflowY: "auto" }}>
        {!overview ? (
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            {failed ? "Could not load this port. Retrying every minute." : "Loading port…"}
          </div>
        ) : (
          <div
            className="detail-stats-grid"
            style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))", gap: "10px 16px" }}
          >
            <ComparisonTile label="Inside" figure={overview.inside} basis="30 days" />
            <ComparisonTile label="Waiting" figure={overview.waiting} basis="30 days" />
            <StatTile label="In transit here" testId="In transit">
              <div style={{ fontSize: 18, fontWeight: 700 }}>{overview.inbound_count}</div>
              <div style={{ fontSize: 11, color: "var(--text-muted)" }}>by AIS destination · no history for a median</div>
            </StatTile>
            <ComparisonTile
              label="Avg time in port"
              figure={overview.time_in_port_hours}
              format={formatHours}
              basis={`12 weeks · ${overview.time_in_port_hours.samples} calls in 7d`}
            />
            <ComparisonTile
              label="Avg wait time"
              figure={overview.wait_hours}
              format={formatHours}
              basis={`12 weeks · ${overview.wait_hours.samples} berthings in 7d`}
            />
          </div>
        )}
      </div>
    </div>
  );
}
