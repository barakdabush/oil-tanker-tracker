import React, { useState } from "react";
import { createPortal } from "react-dom";
import VesselVoyageChart from "../VesselVoyageChart";
import { CargoWeightCell } from "./CargoWeightCell";
import { DeadweightValue } from "./DeadweightValue";
import { VesselJourneyButton } from "../journey/VesselJourneyModal";
import Link from "next/link";
import type { JoinedMmsi, Vessel, VesselScheduleDetail } from "@/lib/types";
import { TrailNotes } from "./TrailNotes";
import type { TrailGap } from "./trailGaps";
import { formatUtcDateTime, getStateReasonMeta, getVesselColor, getVesselStatus, timeLabelMap } from "./utils";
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
  joinedMmsis: JoinedMmsi[];
  trailGaps: TrailGap[];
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
  joinedMmsis,
  trailGaps,
  setTrailHours,
  loadingTrail,
  trailPointsCount,
  onFetchTrail,
  dockSize = "compact",
  onCycleDockSize,
}: VesselDetailPanelProps) {
  const [showVoyage, setShowVoyage] = useState(false);
  const status = getVesselStatus(selectedVessel);
  const statusColor = getVesselColor(selectedVessel);
  const stateDuration = formatDurationSince(selectedVessel.state_since);
  // For a silent ship the useful number is how long it has been silent, not how long it has
  // carried this label (the label can start later, e.g. when it moved from dark to out of range).
  const isSilent =
    selectedVessel.operational_state === "dark" ||
    selectedVessel.operational_state === "out_of_range" ||
    status === "DARK" ||
    status === "EXTENDED DARK";
  const badgeDuration = isSilent ? formatDurationSince(selectedVessel.last_seen) : stateDuration;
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
        <button
          type="button"
          data-testid="voyage-profile-btn"
          onClick={() => setShowVoyage(true)}
          style={{ alignSelf: "flex-start", padding: "5px 12px", fontSize: 12, fontWeight: 600, borderRadius: 6, cursor: "pointer", border: "1px solid #22d3ee", background: "rgba(34,211,238,0.1)", color: "#22d3ee" }}
        >
          📈 Draft &amp; speed over time
        </button>
        <VesselJourneyButton mmsi={selectedVessel.mmsi} />
        {showVoyage &&
          typeof document !== "undefined" &&
          createPortal(
            <VesselVoyageChart mmsi={selectedVessel.mmsi} vesselName={selectedVessel.name} onClose={() => setShowVoyage(false)} />,
            document.body,
          )}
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
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Draft / Load</div>
            <div style={{ fontWeight: 600 }}>
              {selectedVessel.draft?.toFixed(1) || "—"} m
              {selectedVessel.cargo_status && selectedVessel.cargo_status !== "unknown" && (
                <span
                  style={{
                    marginLeft: 6,
                    fontSize: 10.5,
                    fontWeight: 700,
                    padding: "1px 5px",
                    borderRadius: 4,
                    background:
                      selectedVessel.cargo_status === "laden"
                        ? "rgba(16, 185, 129, 0.18)"
                        : "rgba(148, 163, 184, 0.18)",
                    color:
                      selectedVessel.cargo_status === "laden"
                        ? "#34d399"
                        : "#cbd5e1",
                    textTransform: "capitalize",
                  }}
                >
                  {selectedVessel.cargo_status}
                </span>
              )}
            </div>
          </div>
          <CargoWeightCell vessel={selectedVessel} />
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Length × Beam</div>
            <div style={{ fontWeight: 600 }}>{selectedVessel.length || "—"} × {selectedVessel.beam || "—"} m</div>
          </div>
          <div>
            <div style={{ color: "var(--text-muted)", fontSize: 11 }}>DWT / Class</div>
            <div style={{ fontWeight: 600 }}>
              <DeadweightValue dwt={selectedVessel.dwt} source={selectedVessel.dwt_source} />
              {(() => {
                const L = Math.max(selectedVessel.length || 0, selectedVessel.beam || 0);
                const cls =
                  L >= 350 ? "ULCC"
                  : L >= 300 ? "VLCC"
                  : L >= 260 ? "Suezmax"
                  : L >= 230 ? "Aframax"
                  : L >= 210 ? "LR1"
                  : L >= 170 ? "MR"
                  : L >= 120 ? "Handy"
                  : L >= 60 ? "Coastal"
                  : null;
                return cls ? (
                  <span style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11 }}>
                    {" "}· {cls}
                  </span>
                ) : null;
              })()}
            </div>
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
          <TrailNotes joined={joinedMmsis} gaps={trailGaps} />
        </div>
      </div>
    </div>
  );
}
