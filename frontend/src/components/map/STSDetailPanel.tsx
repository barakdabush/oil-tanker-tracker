import React from "react";
import type { STSEvent, Vessel } from "@/lib/types";
import {
  formatUtcDateTime,
  STS_COLOR_A,
  STS_COLOR_B,
  STS_COLOR_CONTACT,
  STS_CLOSE_CONTACT_ENTER_M,
  type STSContactAnalysis,
} from "./utils";
import { STSSatelliteSection } from "./STSSatelliteSection";

function formatDuration(start: string, end: string | null): string {
  const s = new Date(start).getTime();
  const e = end ? new Date(end).getTime() : Date.now();
  const mins = Math.max(0, Math.round((e - s) / 60000));
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hrs}h ${rem}m` : `${hrs}h`;
}

function formatContactDuration(mins: number): string {
  if (mins < 1) return "Brief";
  if (mins < 60) return `${mins}m`;
  const h = Math.floor(mins / 60);
  const m = mins % 60;
  return m > 0 ? `${h}h ${m}m` : `${h}h`;
}

function formatSeparation(meters: number): string {
  if (meters >= 1000) return `${(meters / 1000).toFixed(1)} km`;
  return `${Math.round(meters)} m`;
}

function confidenceColor(c: number): string {
  if (c >= 0.7) return "#22c55e";
  if (c >= 0.4) return "#f59e0b";
  return "#94a3b8";
}

const CARGO_LABELS = {
  confirmed: "Oil moved",
  possible: "Possibly moved",
  unlikely: "Unlikely (supply visit)",
  unknown: "No draft evidence",
} as const;

function OilTransferStat({ event }: { event: STSEvent }) {
  if (!event.cargo_transfer) return null;
  const giver =
    event.cargo_from_mmsi === event.vessel_a_mmsi
      ? event.vessel_a_name || "Vessel A"
      : event.cargo_from_mmsi === event.vessel_b_mmsi
      ? event.vessel_b_name || "Vessel B"
      : null;
  return (
    <div data-testid="sts-oil-transfer">
      <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Oil Transfer (from draft)</div>
      <div style={{ fontWeight: 700 }}>{CARGO_LABELS[event.cargo_transfer]}</div>
      {giver && <div style={{ fontSize: 11 }}>from {giver}</div>}
      {event.estimated_volume_barrels != null && (
        <div style={{ fontSize: 11 }}>≈ {Math.round(event.estimated_volume_barrels / 1000).toLocaleString()}k bbl</div>
      )}
    </div>
  );
}

import { JourneyButton } from "../VesselJourneyModal";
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
  contactAnalysis?: STSContactAnalysis | null;
  loading: boolean;
  onClose: () => void;
  dockSize?: DockSize;
  onCycleDockSize?: () => void;
}

export function STSDetailPanel({
  event,
  vesselA,
  vesselB,
  contactAnalysis,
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
        data-testid="sts-trail-legend"
        style={{
          padding: "6px 16px",
          borderBottom: "1px solid var(--border)",
          display: "flex",
          alignItems: "center",
          gap: "8px 14px",
          flexWrap: "wrap",
          fontSize: 11,
          color: "var(--text-muted)",
          flexShrink: 0,
        }}
      >
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span style={{ width: 12, height: 3, borderRadius: 2, background: STS_COLOR_A, display: "inline-block" }} />
          <span>Vessel A</span>
        </span>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <span style={{ width: 12, height: 3, borderRadius: 2, background: STS_COLOR_B, display: "inline-block" }} />
          <span>Vessel B</span>
        </span>
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6, color: STS_COLOR_CONTACT, fontWeight: 600 }}>
          <span
            style={{
              width: 14,
              height: 4,
              borderRadius: 2,
              background: STS_COLOR_CONTACT,
              boxShadow: `0 0 6px ${STS_COLOR_CONTACT}`,
              display: "inline-block",
            }}
          />
          <span>{`STS Contact (≤${STS_CLOSE_CONTACT_ENTER_M}m)`}</span>
        </span>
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

        {(loading || contactAnalysis) && (
          <div data-testid="sts-close-contact-stat">
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Close Contact</div>
            {loading ? (
              <div style={{ color: "var(--text-muted)", fontWeight: 500 }}>Analyzing…</div>
            ) : contactAnalysis && (contactAnalysis.segments.length > 0 || contactAnalysis.singlePoints.length > 0) ? (
              <div style={{ fontWeight: 700, color: STS_COLOR_CONTACT }}>
                {contactAnalysis.segments.length > 0
                  ? formatContactDuration(contactAnalysis.contactDurationMin)
                  : "Brief"}
                {" · min "}
                {formatSeparation(contactAnalysis.minDistanceM ?? 0)}
              </div>
            ) : contactAnalysis && contactAnalysis.minDistanceM != null ? (
              <div style={{ color: "var(--text-muted)", fontWeight: 500 }}>
                {"None · min "}
                {formatSeparation(contactAnalysis.minDistanceM)}
              </div>
            ) : null}
          </div>
        )}

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Vessel A</div>
          <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "2px 6px" }}>
            <span style={{ fontFamily: "monospace", fontWeight: 600, color: STS_COLOR_A }}>
              {event.vessel_a_mmsi}
            </span>
            {(vesselA?.name || event.vessel_a_name) && (
              <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                · {vesselA?.name || event.vessel_a_name}
              </span>
            )}
            <SanctionBadge vessel={vesselA} />
          </div>
        </div>

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Vessel B</div>
          <div style={{ display: "flex", alignItems: "center", flexWrap: "wrap", gap: "2px 6px" }}>
            <span style={{ fontFamily: "monospace", fontWeight: 600, color: STS_COLOR_B }}>
              {event.vessel_b_mmsi}
            </span>
            {(vesselB?.name || event.vessel_b_name) && (
              <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                · {vesselB?.name || event.vessel_b_name}
              </span>
            )}
            <SanctionBadge vessel={vesselB} />
          </div>
        </div>

        <div>
          <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Started</div>
          <div style={{ fontWeight: 500 }}>{formatUtcDateTime(event.start_time)}</div>
        </div>

        {event.end_time && (
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Ended</div>
            <div style={{ fontWeight: 500 }}>{formatUtcDateTime(event.end_time)}</div>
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
            {event.sanctioned_vessel && (
              <div style={{ fontSize: 11, color: "#f87171" }}>includes sanctioned-vessel boost</div>
            )}
          </div>
        )}

        <OilTransferStat event={event} />

        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <JourneyButton mmsi={event.vessel_a_mmsi} label={`🧭 Journey: ${event.vessel_a_name || "Vessel A"}`} />
          <JourneyButton mmsi={event.vessel_b_mmsi} label={`🧭 Journey: ${event.vessel_b_name || "Vessel B"}`} />
        </div>

        <STSSatelliteSection event={event} />
      </div>
    </div>
  );
}
