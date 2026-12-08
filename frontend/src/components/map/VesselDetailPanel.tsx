import React from "react";
import Link from "next/link";
import type { Vessel, VesselScheduleDetail } from "@/lib/types";
import { formatUtcDateTime, getVesselColor, getVesselStatus, timeLabelMap } from "./utils";
import { getScheduleStatusColor, getScheduleStatusLabel } from "@/lib/scheduleUtils";

function timeAgo(dateStr: string): string {
  const diff = Date.now() - new Date(dateStr).getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function formatDurationSince(dateStr?: string | null): string | null {
  if (!dateStr) return null;
  const ms = Date.now() - new Date(dateStr).getTime();
  if (!Number.isFinite(ms)) return null;
  if (ms < 60000) return "<1m";
  const totalMins = Math.floor(ms / 60000);
  if (totalMins < 60) return `${totalMins}m`;
  const totalHours = totalMins / 60;
  if (totalHours < 48) return `${totalHours.toFixed(1)}h`;
  const days = Math.floor(totalHours / 24);
  const remHours = Math.round(totalHours % 24);
  return remHours > 0 ? `${days}d ${remHours}h` : `${days}d`;
}

const STATIONARY_STATES = new Set(["anchored_waiting", "at_port", "idle_drifting", "floating_storage"]);

const STATE_REASON_LABELS: Record<string, { label: string; detail: string; anomaly?: boolean }> = {
  berth_polygon_moored: { label: "Berth Polygon · AIS Moored", detail: "Inside terminal berth polygon with AIS nav_status=Moored" },
  berth_polygon_locked: { label: "Berth Polygon · Locked (<55m)", detail: "Inside berth polygon with locked position & heading >=1h" },
  berth_polygon_stationary: { label: "Berth Polygon · Stationary", detail: "Inside terminal berth polygon at <=0.5 kn" },
  nav_moored: { label: "AIS Moored (<=5 km)", detail: "AIS nav_status=5 (Moored) within port radius" },
  nav_moored_near_port: { label: "AIS Moored (<=8 km)", detail: "AIS nav_status=5 (Moored) near oil terminal" },
  kinematic_locked_berth: { label: "Locked Berth (<55m · Fixed Hdg)", detail: "Position drift <=55m and heading spread <=15° for >=1h" },
  port_radius_stationary: { label: "Port Radius · Stationary", detail: "Stationary (<=0.5 kn) within 5 km of port center" },
  anchorage_polygon_swing: { label: "Anchorage Polygon · Swinging", detail: "Inside anchorage polygon with anchor-chain swing drift" },
  anchorage_polygon: { label: "Anchorage Polygon", detail: "Inside designated port anchorage polygon" },
  berth_zone_maneuvering: { label: "Berth Zone · Maneuvering", detail: "Moving slowly (0.5–1.5 kn) inside berth zone" },
  kinematic_anchor_swing: { label: "Anchor Swing (>80m / >35°)", detail: "Swinging on anchor chain near port (queue wait)" },
  nav_anchored: { label: "AIS At Anchor", detail: "AIS nav_status=1 (At Anchor) near port" },
  anchorage_radius_slow: { label: "Anchorage Radius · Slow", detail: "Slow (<=1.5 kn) within outer port anchorage radius" },
  nav_moored_swing_anomaly: {
    label: "Anomaly: AIS Moored · Swinging",
    detail: "AIS broadcasts Moored (5), but 3h kinematics show anchor-like swing (>80m or >35°)",
    anomaly: true,
  },
  nav_anchored_locked_anomaly: {
    label: "Anomaly: AIS At Anchor · Locked",
    detail: "AIS broadcasts At Anchor (1), but 3h kinematics show berth-like locked position (<55m)",
    anomaly: true,
  },
  anchorage_polygon_locked_anomaly: {
    label: "Anomaly: Anchorage · Locked (<55m)",
    detail: "Inside anchorage polygon, but position & heading stayed tightly locked for >=1h",
    anomaly: true,
  },
  dark_gap_open: { label: "Open AIS Dark Gap", detail: "Active dark-fleet AIS silence gap" },
  ais_stale_over_6h: { label: "AIS Stale (>6h)", detail: "No AIS signal received for over 6 hours" },
  active_sts_encounter: { label: "Active STS Encounter", detail: "Currently paired in an active ship-to-ship transfer" },
  offshore_laden_7d_plus: { label: "Laden Offshore >=7d", detail: "Laden tanker stationary offshore for 7+ days" },
  underway_laden: { label: "Underway (Laden)", detail: "Moving >3 kn in laden draft state" },
  underway_ballast: { label: "Underway (Ballast)", detail: "Moving >3 kn in ballast/unknown draft state" },
  offshore_low_speed: { label: "Offshore Low Speed", detail: "Slow/drifting outside port zones" },
};

function getStateReasonMeta(reason?: string | null) {
  if (!reason) return null;
  return STATE_REASON_LABELS[reason] ?? { label: reason.replace(/_/g, " "), detail: `Condition: ${reason}` };
}

function formatEta(dateStr?: string | null): string {
  return formatUtcDateTime(dateStr);
}

export type DockSize = "peek" | "compact" | "expanded";

interface VesselDetailPanelProps {
  selectedVessel: Vessel;
  selectedSchedule?: VesselScheduleDetail | null;
  loadingSchedule?: boolean;
  showProjectedRoute?: boolean;
  setShowProjectedRoute?: (v: boolean) => void;
  onClose: () => void;
  trailHours: number;
  setTrailHours: (h: number) => void;
  loadingTrail: boolean;
  trailPointsCount: number;
  onFetchTrail: (v: Vessel, h: number) => void;
  dockSize?: DockSize;
  onCycleDockSize?: () => void;
}

export function VesselDetailPanel({
  selectedVessel,
  selectedSchedule,
  loadingSchedule,
  showProjectedRoute = true,
  setShowProjectedRoute,
  onClose,
  trailHours,
  setTrailHours,
  loadingTrail,
  trailPointsCount,
  onFetchTrail,
  dockSize = "compact",
  onCycleDockSize,
}: VesselDetailPanelProps) {
  const status = getVesselStatus(selectedVessel);
  const statusColor = getVesselColor(selectedVessel);
  const stateDuration = formatDurationSince(selectedVessel.state_since);
  const isClientDarkOverride =
    (status === "DARK" || status === "EXTENDED DARK") &&
    selectedVessel.operational_state !== "dark";
  const badgeDuration = isClientDarkOverride ? null : stateDuration;
  const isStationary = Boolean(
    selectedVessel.operational_state && STATIONARY_STATES.has(selectedVessel.operational_state)
  );
  const schedStatus = selectedSchedule?.schedule_status ?? selectedVessel.schedule_status;
  const schedDelay = selectedSchedule?.delay_hours ?? selectedVessel.delay_hours;
  const schedColor = getScheduleStatusColor(schedStatus);
  const schedLabel = getScheduleStatusLabel(schedStatus, schedDelay);
  const hasScheduleBadge = Boolean(schedStatus && schedStatus !== "unmapped");
  const hasRoute = Boolean(
    selectedSchedule?.destination_lat != null && selectedSchedule?.destination_lon != null
  );

  const resizeLabel =
    dockSize === "compact"
      ? "Expand vessel details"
      : dockSize === "expanded"
      ? "Minimize vessel details"
      : "Restore vessel details";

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
          <h3 style={{ margin: 0, fontSize: 14, fontWeight: 700, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis", maxWidth: "100%" }}>
            🚢 {selectedVessel.name || `MMSI ${selectedVessel.mmsi}`}
          </h3>
          <span
            className="badge"
            style={{
              background: `${statusColor}22`,
              color: statusColor,
              border: `1px solid ${statusColor}66`,
            }}
          >
            {status}{badgeDuration ? ` · ${badgeDuration}` : ""}
          </span>
          {hasScheduleBadge && (
            <span
              className="badge"
              style={{
                background: `${schedColor}22`,
                color: schedColor,
                border: `1px solid ${schedColor}66`,
              }}
            >
              {schedLabel}
            </span>
          )}
          {selectedVessel.is_sanctioned && (
            <span
              title={`OFAC SDN List (${selectedVessel.sanctions_program || "Sanctioned"})`}
              style={{
                background: "rgba(239, 68, 68, 0.18)",
                color: "#f87171",
                border: "1px solid rgba(239, 68, 68, 0.45)",
                borderRadius: 9999,
                padding: "2px 8px",
                fontSize: 10,
                fontWeight: 700,
                letterSpacing: "0.03em",
                whiteSpace: "nowrap",
              }}
            >
              OFAC {selectedVessel.sanctions_program ? `· ${selectedVessel.sanctions_program}` : "SANCTIONED"}
            </span>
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
            aria-label="Close vessel details"
          >
            ✕
          </button>
        </div>
      </div>

      <div className="detail-panel-body" style={{ padding: "12px 16px", overflowY: "auto", display: "flex", flexDirection: "column", gap: 10 }}>
        <div className="detail-stats-grid" style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(120px, 1fr))", gap: "8px 14px", fontSize: 12 }}>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>MMSI</div>
            <div style={{ fontWeight: 600, fontFamily: "monospace" }}>{selectedVessel.mmsi}</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>IMO</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.imo || "—"}</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Flag</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.flag || "—"}</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Speed / Course</div>
            <div style={{ fontWeight: 600 }}>
              {selectedVessel.last_speed?.toFixed(1) || "—"} kn · {selectedVessel.last_course?.toFixed(0) || "—"}°
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Draft</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.draft?.toFixed(1) || "—"} m</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Length × Beam</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.length || "—"} × {selectedVessel.beam || "—"} m</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>DWT</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.dwt ? `${(selectedVessel.dwt / 1000).toFixed(0)}K t` : "—"}</div>
          </div>
          {(isStationary || selectedVessel.current_port_name) && (
            <div>
              <div style={{ color: "var(--text-muted)", fontSize: 11 }}>
                {selectedVessel.operational_state === "anchored_waiting"
                  ? "Queue Wait Time"
                  : selectedVessel.operational_state === "at_port"
                  ? "Time at Berth"
                  : "Stationary Time"}
              </div>
              <div style={{ fontWeight: 600, color: "#f59e0b" }}>
                {stateDuration || "—"}
                {selectedVessel.current_port_id && selectedVessel.current_port_name && (
                  <>
                    {" · "}
                    <Link
                      href={`/ports?port_id=${selectedVessel.current_port_id}`}
                      style={{ color: "var(--accent-cyan)", textDecoration: "underline" }}
                    >
                      {selectedVessel.current_port_name}
                    </Link>
                  </>
                )}
              </div>
            </div>
          )}
          {(() => {
            const reasonMeta = getStateReasonMeta(selectedVessel.state_reason);
            if (!reasonMeta) return null;
            return (
              <div data-testid="vessel-state-reason" title={reasonMeta.detail}>
                <div style={{ color: "var(--text-muted)", fontSize: 11 }}>State Trigger</div>
                <div
                  style={{
                    fontWeight: 600,
                    fontSize: 11.5,
                    color: reasonMeta.anomaly ? "#fbbf24" : "var(--text-primary)",
                  }}
                >
                  {reasonMeta.anomaly ? `⚠ ${reasonMeta.label}` : reasonMeta.label}
                </div>
              </div>
            );
          })()}
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Destination</div>
            <div
              style={{ fontWeight: 600 }}
              title={selectedVessel.destination ? `Raw AIS: ${selectedVessel.destination}` : undefined}
            >
              {selectedSchedule?.resolved_destination_name ? (
                <>
                  {selectedSchedule.resolved_destination_name}
                  {selectedSchedule.resolved_locode && (
                    <span style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11 }}>
                      {" "}({selectedSchedule.resolved_locode})
                    </span>
                  )}
                </>
              ) : (
                selectedVessel.destination || "—"
              )}
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Last Position</div>
            <div style={{ fontFamily: "monospace", color: "var(--accent-cyan)", fontWeight: 600 }}>
              {selectedVessel.last_lat?.toFixed(4)}°, {selectedVessel.last_lon?.toFixed(4)}°
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Last Seen</div>
            <div style={{ fontWeight: 600 }}>
              {selectedVessel.last_seen ? (
                <>
                  <span>{formatUtcDateTime(selectedVessel.last_seen)}</span>
                  <span style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11, marginLeft: 5 }}>
                    ({timeAgo(selectedVessel.last_seen)})
                  </span>
                </>
              ) : (
                "—"
              )}
            </div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>AIS Source</div>
            <div style={{ fontWeight: 600, fontFamily: "monospace", fontSize: 11, color: selectedVessel.last_source?.startsWith("openwaters") ? "var(--accent-emerald)" : "var(--text-primary)" }}>
              {selectedVessel.last_source || "—"}
            </div>
          </div>
        </div>

        {/* Voyage Schedule & Projected Route Card */}
        {(loadingSchedule || selectedSchedule || selectedVessel.eta) && (
          <div
            style={{
              padding: "8px 12px",
              background: `${schedColor}10`,
              borderRadius: 8,
              border: `1px solid ${schedColor}33`,
              fontSize: 12,
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 12,
            }}
          >
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 16 }}>
              <div>
                <div style={{ color: "var(--text-muted)", fontSize: 10 }}>Reported ETA (AIS)</div>
                <div style={{ fontWeight: 600 }}>
                  {formatEta(selectedSchedule?.reported_eta ?? selectedVessel.eta)}
                  {selectedSchedule?.eta_updated_at && (
                    <span style={{ color: "var(--text-muted)", fontWeight: 400, fontSize: 10 }}>
                      {" "}({timeAgo(selectedSchedule.eta_updated_at)})
                    </span>
                  )}
                </div>
              </div>
              <div>
                <div style={{ color: "var(--text-muted)", fontSize: 10 }}>Projected ETA</div>
                <div style={{ fontWeight: 600, color: schedColor }}>
                  {loadingSchedule ? "Calculating..." : formatEta(selectedSchedule?.calculated_eta)}
                </div>
              </div>
              {selectedSchedule?.remaining_distance_nm != null && (
                <div>
                  <div style={{ color: "var(--text-muted)", fontSize: 10 }}>Sea Distance</div>
                  <div style={{ fontWeight: 600 }}>
                    {Math.round(selectedSchedule.remaining_distance_nm).toLocaleString()} nm
                    {selectedSchedule.assumed_speed_knots ? (
                      <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                        {" "}@ {selectedSchedule.assumed_speed_knots.toFixed(1)} kn
                      </span>
                    ) : null}
                  </div>
                </div>
              )}
              {selectedSchedule?.eta_slippage_hours != null && Math.abs(selectedSchedule.eta_slippage_hours) >= 2 && (
                <div>
                  <div style={{ color: "var(--text-muted)", fontSize: 10 }}>ETA Slippage</div>
                  <div style={{ fontWeight: 600, color: selectedSchedule.eta_slippage_hours > 0 ? "#f59e0b" : "#10b981" }}>
                    {selectedSchedule.eta_slippage_hours > 0 ? "+" : ""}
                    {selectedSchedule.eta_slippage_hours.toFixed(0)}h vs orig
                  </div>
                </div>
              )}
            </div>

            {hasRoute && setShowProjectedRoute && (
              <button
                onClick={() => setShowProjectedRoute(!showProjectedRoute)}
                style={{
                  padding: "4px 10px",
                  fontSize: 11,
                  fontWeight: 600,
                  borderRadius: 6,
                  cursor: "pointer",
                  border: `1px solid ${schedColor}66`,
                  background: showProjectedRoute ? `${schedColor}26` : "transparent",
                  color: showProjectedRoute ? schedColor : "var(--text-muted)",
                  whiteSpace: "nowrap",
                }}
              >
                {showProjectedRoute ? "🎯 Projected Route: ON" : "🎯 Projected Route: OFF"}
              </button>
            )}
          </div>
        )}

        <div style={{ padding: "8px 12px", background: "rgba(6, 182, 212, 0.08)", borderRadius: 8, border: "1px solid rgba(6, 182, 212, 0.2)", fontSize: 12, display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
          <div style={{ color: "var(--accent-cyan)", fontWeight: 600, display: "flex", alignItems: "center", gap: 8 }}>
            <span>🛤️ Route Trail</span>
            <span style={{ fontSize: 11, opacity: 0.75, fontWeight: 400 }}>
              {loadingTrail ? "Loading..." : `${trailPointsCount} points`}
            </span>
          </div>

          <div className="trail-range-group" style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
            {[6, 12, 24, 48, 72, 168, 336, 0].map((h) => (
              <button
                key={h}
                type="button"
                className="trail-range-btn"
                data-testid={`trail-btn-${h}`}
                onClick={() => {
                  setTrailHours(h);
                  onFetchTrail(selectedVessel, h);
                }}
                style={{
                  padding: "3px 8px",
                  fontSize: 10,
                  fontWeight: 600,
                  border: "1px solid rgba(6,182,212,0.3)",
                  borderRadius: 4,
                  cursor: "pointer",
                  background: trailHours === h ? "rgba(6,182,212,0.3)" : "transparent",
                  color: trailHours === h ? "#00ffff" : "var(--text-muted)",
                }}
              >
                {timeLabelMap[h] || `${h}h`}
              </button>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
