import React from "react";
import { Circle, CircleMarker, Popup, Tooltip } from "react-leaflet";
import type { GNSSSpoofingEvent } from "@/lib/types";

interface SpoofingLayerProps {
  events: GNSSSpoofingEvent[];
  onReplayEvent: (event: GNSSSpoofingEvent) => void;
}

function getSeverityColor(severity: string): string {
  if (severity === "severe") return "#ef4444";
  if (severity === "high") return "#f97316";
  return "#eab308";
}

function formatUtcShort(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${months[d.getUTCMonth()]} ${String(d.getUTCDate()).padStart(2, "0")} ${hh}:${mm}Z`;
}

function formatEventDuration(startIso: string, endIso?: string | null): string {
  const s = Date.parse(startIso);
  const e = endIso ? Date.parse(endIso) : Date.now();
  if (!Number.isFinite(s) || !Number.isFinite(e) || e <= s) return "< 15m";
  const mins = Math.round((e - s) / 60000);
  if (mins < 60) return `${mins}m`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hrs}h ${rem}m` : `${hrs}h`;
}

export const SpoofingLayer = React.memo(function SpoofingLayer({
  events,
  onReplayEvent,
}: SpoofingLayerProps) {
  if (!events || events.length === 0) return null;

  return (
    <>
      {events.map((ev) => {
        const color = getSeverityColor(ev.severity);
        const isActive = ev.status === "active";
        // Visible interference ring radius (at least 14 km so it's readable at regional zoom)
        const outerRadiusM = Math.max(14000, Math.min(45000, (ev.radius_km + ev.total_vessel_count * 0.35) * 1000));
        const dwtLabel =
          ev.impacted_dwt >= 1_000_000
            ? `${(ev.impacted_dwt / 1_000_000).toFixed(2)}M DWT`
            : ev.impacted_dwt > 0
            ? `${Math.round(ev.impacted_dwt / 1000)}k DWT`
            : "—";

        return (
          <React.Fragment key={`spoof-${ev.id}`}>
            <Circle
              center={[ev.center_lat, ev.center_lon]}
              radius={outerRadiusM}
              interactive={false}
              pathOptions={{
                color,
                weight: isActive ? 2.2 : 1.5,
                dashArray: isActive ? "6 4" : "4 6",
                fillColor: color,
                fillOpacity: isActive ? 0.16 : 0.08,
                className: isActive ? "spoofing-ring-pulse" : undefined,
              }}
            />
            <CircleMarker
              center={[ev.center_lat, ev.center_lon]}
              radius={isActive ? 9 : 7}
              pathOptions={{
                color: "#ffffff",
                fillColor: color,
                weight: 2,
                fillOpacity: 0.95,
              }}
            >
              <Tooltip direction="top" offset={[0, -8]}>
                <div style={{ color: "#111", fontSize: 11.5, fontFamily: "sans-serif" }}>
                  <strong>📡 GNSS Spoofing · {ev.region_name}</strong>
                  <br />
                  <span>
                    {ev.total_vessel_count} tankers ({ev.severity.toUpperCase()}) ·{" "}
                    {isActive ? "ACTIVE" : formatUtcShort(ev.started_at)}
                  </span>
                </div>
              </Tooltip>
              <Popup maxWidth={280}>
                <div style={{ color: "#0f172a", fontSize: 12, lineHeight: 1.45, minWidth: 220 }}>
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6, marginBottom: 4 }}>
                    <strong style={{ fontSize: 13 }}>📡 GNSS Spoofing Zone</strong>
                    <span
                      style={{
                        background: color,
                        color: "#fff",
                        fontSize: 10,
                        fontWeight: 700,
                        padding: "2px 6px",
                        borderRadius: 4,
                        textTransform: "uppercase",
                      }}
                    >
                      {isActive ? "ACTIVE" : ev.severity}
                    </span>
                  </div>
                  <div style={{ fontWeight: 600, color: "#334155", marginBottom: 4 }}>{ev.region_name}</div>
                  <div style={{ fontSize: 11, color: "#475569", marginBottom: 6 }}>
                    <div>
                      <strong>Window:</strong> {formatUtcShort(ev.started_at)} →{" "}
                      {ev.ended_at ? formatUtcShort(ev.ended_at) : "Ongoing"} ({formatEventDuration(ev.started_at, ev.ended_at)})
                    </div>
                    <div>
                      <strong>Impacted:</strong> {ev.total_vessel_count} tankers (peak {ev.peak_vessel_count})
                    </div>
                    <div>
                      <strong>Oil Exposure (est.):</strong> {dwtLabel}
                      {ev.estimated_mbbl > 0 ? ` (~${ev.estimated_mbbl.toFixed(1)} Mbbl)` : ""}
                    </div>
                    <div>
                      <strong>Sink Coords:</strong> {ev.center_lat.toFixed(3)}°, {ev.center_lon.toFixed(3)}°
                    </div>
                  </div>
                  {ev.sample_vessels.length > 0 && (
                    <div style={{ fontSize: 10.5, color: "#64748b", marginBottom: 8 }}>
                      <strong>Sample ships:</strong>{" "}
                      {ev.sample_vessels
                        .slice(0, 4)
                        .map((s) => s.name || `MMSI ${s.mmsi}`)
                        .join(", ")}
                    </div>
                  )}
                  <button
                    type="button"
                    onClick={() => onReplayEvent(ev)}
                    style={{
                      width: "100%",
                      padding: "6px 10px",
                      borderRadius: 6,
                      border: "none",
                      background: "#7c3aed",
                      color: "#fff",
                      fontWeight: 600,
                      fontSize: 12,
                      cursor: "pointer",
                    }}
                  >
                    ⏩ Replay This Event
                  </button>
                </div>
              </Popup>
            </CircleMarker>
          </React.Fragment>
        );
      })}
    </>
  );
});
