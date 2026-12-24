import React, { useMemo } from "react";
import { CircleMarker, Polyline, Tooltip } from "react-leaflet";
import type { Vessel, VesselScheduleDetail } from "@/lib/types";
import { getScheduleStatusColor, getScheduleStatusLabel } from "@/lib/scheduleUtils";

export { getScheduleStatusColor, getScheduleStatusLabel };

/** Split polyline segments across the antimeridian (±180° longitude) so Leaflet doesn't draw a horizontal bar across the map. */
export function splitAntimeridianSegments(coords: [number, number][]): [number, number][][] {
  if (coords.length < 2) return [];
  const segments: [number, number][][] = [];
  let current: [number, number][] = [coords[0]];
  for (let i = 1; i < coords.length; i++) {
    const prev = coords[i - 1];
    const next = coords[i];
    if (Math.abs(next[1] - prev[1]) > 180) {
      if (current.length >= 2) segments.push(current);
      current = [next];
    } else {
      current.push(next);
    }
  }
  if (current.length >= 2) segments.push(current);
  return segments;
}

function formatShortEta(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toLocaleString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })} UTC`;
}

export const DestinationRouteLayer = React.memo(function DestinationRouteLayer({
  vessel,
  schedule,
}: {
  vessel: Vessel;
  schedule: VesselScheduleDetail;
}) {
  const color = getScheduleStatusColor(schedule.schedule_status);
  const statusLabel = getScheduleStatusLabel(schedule.schedule_status, schedule.delay_hours);

  const segments = useMemo(() => {
    const pts: [number, number][] = [];
    if (vessel.last_lat != null && vessel.last_lon != null) {
      pts.push([vessel.last_lat, vessel.last_lon]);
    }
    if (schedule.route_geojson && schedule.route_geojson.length >= 2) {
      // Skip first point if it's almost identical to the vessel's live position
      const startIdx =
        pts.length > 0 &&
        Math.abs(schedule.route_geojson[0][0] - pts[0][0]) < 0.02 &&
        Math.abs(schedule.route_geojson[0][1] - pts[0][1]) < 0.02
          ? 1
          : 0;
      for (let i = startIdx; i < schedule.route_geojson.length; i++) {
        pts.push(schedule.route_geojson[i]);
      }
    } else if (schedule.destination_lat != null && schedule.destination_lon != null) {
      pts.push([schedule.destination_lat, schedule.destination_lon]);
    }
    return splitAntimeridianSegments(pts);
  }, [vessel.last_lat, vessel.last_lon, schedule.route_geojson, schedule.destination_lat, schedule.destination_lon]);

  if (segments.length === 0 || schedule.destination_lat == null || schedule.destination_lon == null) {
    return null;
  }

  return (
    <>
      {segments.map((seg, idx) => (
        <Polyline
          key={`dest-route-${vessel.mmsi}-${idx}`}
          positions={seg}
          pathOptions={{
            color,
            weight: 2.5,
            opacity: 0.85,
            dashArray: "8, 10",
            lineCap: "round",
          }}
        >
          <Tooltip sticky>
            <div style={{ fontSize: 11, lineHeight: 1.4 }}>
              <strong>Projected Route → {schedule.resolved_destination_name || schedule.resolved_locode}</strong>
              <br />
              {schedule.remaining_distance_nm != null ? `${Math.round(schedule.remaining_distance_nm)} nm remaining` : ""}
              {schedule.calculated_eta ? ` · Est. ${formatShortEta(schedule.calculated_eta)}` : ""}
            </div>
          </Tooltip>
        </Polyline>
      ))}

      {/* Outer target halo at resolved destination */}
      <CircleMarker
        center={[schedule.destination_lat, schedule.destination_lon]}
        radius={11}
        pathOptions={{
          color,
          fillColor: color,
          fillOpacity: 0.15,
          weight: 2,
          dashArray: "4, 4",
        }}
      />

      {/* Inner destination marker with persistent label */}
      <CircleMarker
        center={[schedule.destination_lat, schedule.destination_lon]}
        radius={5}
        pathOptions={{
          color: "#ffffff",
          fillColor: color,
          fillOpacity: 1,
          weight: 2,
        }}
      >
        <Tooltip permanent direction="top" offset={[0, -10]}>
          <div style={{ fontSize: 11, color: "#0f172a", fontWeight: 600, lineHeight: 1.3 }}>
            🎯 {schedule.resolved_destination_name || schedule.raw_destination}
            {schedule.resolved_locode ? ` (${schedule.resolved_locode})` : ""}
            <div style={{ fontSize: 10, fontWeight: 500, color: "#334155" }}>
              {schedule.remaining_distance_nm != null ? `${Math.round(schedule.remaining_distance_nm)} nm` : ""}
              {schedule.reported_eta ? ` · ETA ${formatShortEta(schedule.reported_eta)}` : ""}
              {` · ${statusLabel}`}
            </div>
          </div>
        </Tooltip>
      </CircleMarker>
    </>
  );
});
