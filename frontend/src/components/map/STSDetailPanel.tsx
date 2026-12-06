import React from "react";
import type { STSEvent, Vessel } from "@/lib/types";
import { STS_COLOR_A, STS_COLOR_B } from "./utils";

function formatDuration(start: string, end: string | null): string {
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const mins = Math.max(0, Math.round((e - s) / 60000));
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hrs}h ${rem}m` : `${hrs}h`;
}

function confidenceColor(c: number): string {
  if (c >= 0.7) return "#22c55e";
  if (c >= 0.4) return "#f59e0b";
  return "#94a3b8";
}

import type { DockSize } from "./VesselDetailPanel";

function SanctionBadge({ vessel }: { vessel?: Vessel | null }) {
  if (!vessel?.is_sanctioned) return null;
  return (
    <span
      title={`OFAC SDN List (${vessel.sanctions_program || "Sanctioned"})`}
      data-testid="sts-sanctioned-badge"
      style={{
        background: "rgba(239, 68, 68, 0.18)",
        color: "#f87171",
        border: "1px solid rgba(239, 68, 68, 0.45)",
        borderRadius: 9999,
        padding: "1px 7px",
        fontSize: 10,
        fontWeight: 700,
        marginLeft: 6,
        whiteSpace: "nowrap",
      }}
    >
      ⛔ OFAC{vessel.sanctions_program ? ` · ${vessel.sanctions_program}` : ""}
    </span>
  );
}

interface STSDetailPanelProps {
  event: STSEvent;
  vesselA?: Vessel | null;
  vesselB?: Vessel | null;
  loading: boolean;
  onClose: () => void;
  dockSize?: DockSize;
  onCycleDockSize?: () => void;
}

export function STSDetailPanel({
  event,
  vesselA,
  vesselB,
  loading,
  onClose,
  dockSize = "compact",
  onCycleDockSize,
}: STSDetailPanelProps) {
  const isOngoing = !event.end_time && (event.status === "ongoing" || event.status === "detected");
  const pillStyle = isOngoing
    ? { background: "rgba(251,191,36,0.18)", color: "#fbbf24" }
    : event.status === "confirmed"
    ? { background: "rgba(34,197,94,0.18)", color: "#4ade80" }
    : { background: "rgba(148,163,184,0.18)", color: "#94a3b8" };
  const resizeLabel =
    dockSize === "compact"
      ? "Expand STS details"
      : dockSize === "expanded"
      ? "Minimize STS details"
      : "Restore STS details";
  const resizeIcon = dockSize === "compact" ? "⤢" : dockSize === "expanded" ? "▾" : "▴";

  return (
    <div className="detail-panel-shell">
      {onCycleDockSize && (
        <button
          type="button"
          className="dock-handle-bar"
          onClick={onCycleDockSize}
          aria-label={resizeLabel}
        >
          <span className="dock-handle-pill" />
        </button>
      )}
      <div
        className="panel-header detail-panel-header"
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
        <div style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, flexWrap: "wrap", flex: 1 }}>
          <span style={{ fontSize: 16 }}>⚓</span>
          <h3 style={{ margin: 0, fontSize: 14, fontWeight: 700, color: "#fbbf24" }}>
            Ship-to-Ship Transfer
          </h3>
          <span
            style={{
              fontSize: 10,
              padding: "2px 8px",
              borderRadius: 10,
              fontWeight: 600,
              textTransform: "uppercase",
              ...pillStyle,
            }}
          >
            {event.status}
          </span>
          {loading && (
            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Loading routes...</span>
          )}
        </div>
        <div className="detail-panel-actions">
          {onCycleDockSize && (
            <button
              type="button"
              className="dock-resize-btn"
              onClick={onCycleDockSize}
              aria-label={resizeLabel}
              title={resizeLabel}
              data-testid="dock-resize-btn"
            >
              {resizeIcon}
            </button>
          )}
          <button
            type="button"
            className="dock-close-btn"
            onClick={onClose}
            aria-label="Close STS details"
          >
            ✕
          </button>
        </div>
      </div>

      <div
        className="detail-panel-body detail-stats-grid"
        style={{
          padding: "12px 16px",
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
          gap: "10px 16px",
          fontSize: 12,
          overflowY: "auto",
        }}
      >
        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Duration</div>
          <div style={{ fontWeight: 700, color: "#fbbf24" }}>
            {formatDuration(event.start_time, event.end_time)}
            {!event.end_time && " (ongoing)"}
          </div>
        </div>

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Vessel A</div>
          <div style={{ fontFamily: "monospace", fontWeight: 600, color: STS_COLOR_A }}>
            {event.vessel_a_mmsi}
            <SanctionBadge vessel={vesselA} />
          </div>
        </div>

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Vessel B</div>
          <div style={{ fontFamily: "monospace", fontWeight: 600, color: STS_COLOR_B }}>
            {event.vessel_b_mmsi}
            <SanctionBadge vessel={vesselB} />
          </div>
        </div>

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Started</div>
          <div style={{ fontWeight: 500 }}>{new Date(event.start_time).toLocaleString()}</div>
        </div>

        {event.end_time && (
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Ended</div>
            <div style={{ fontWeight: 500 }}>{new Date(event.end_time).toLocaleString()}</div>
          </div>
        )}

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Location</div>
          <div style={{ fontFamily: "monospace", fontWeight: 500 }}>
            {event.lat?.toFixed(4)}°, {event.lon?.toFixed(4)}°
          </div>
        </div>

        {event.distance_from_port_km != null && (
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>From Port</div>
            <div style={{ fontWeight: 500 }}>{event.distance_from_port_km.toFixed(1)} km</div>
          </div>
        )}

        {event.confidence != null && (
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Confidence</div>
            <div style={{ fontWeight: 700, color: confidenceColor(event.confidence) }}>
              {(event.confidence * 100).toFixed(0)}%
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
