import React, { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { useMap, Polyline, CircleMarker, Popup } from "react-leaflet";
import type { Vessel } from "@/lib/types";
import {
  getVesselColor,
  haversineKm,
  splitTrailSegments,
  TRAIL_BREAK_DISTANCE_KM,
  STS_COLOR_A,
  STS_COLOR_B,
  resolveTrailClick,
  formatTrailUtcDateTime,
  formatTrailLocalDateTime,
  formatTrailUtcRange,
  type TrailClickResolution,
} from "./utils";

export const VesselLayer = React.memo(function VesselLayer({
  vessels,
  selectedVessel,
  highlightedMmsis,
  handleVesselClick,
}: {
  vessels: Vessel[];
  selectedVessel: Vessel | null;
  highlightedMmsis?: number[] | null;
  handleVesselClick: (v: Vessel) => void;
}) {
  const map = useMap();
  const markersRef = useRef<Map<number, L.CircleMarker>>(new Map());
  const handleVesselClickRef = useRef(handleVesselClick);
  useEffect(() => {
    handleVesselClickRef.current = handleVesselClick;
  }, [handleVesselClick]);

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      markersRef.current.forEach(marker => marker.remove());
      markersRef.current.clear();
    };
  }, []);

  useEffect(() => {
    if (!map.getPane("vesselPane")) {
      const pane = map.createPane("vesselPane");
      pane.style.zIndex = "610";
    }

    const currentMmsis = new Set<number>();
    const hasHighlight = Boolean(highlightedMmsis && highlightedMmsis.length > 0);

    vessels.forEach(v => {
      if (v.last_lat == null || v.last_lon == null) return;
      currentMmsis.add(v.mmsi);

      let marker = markersRef.current.get(v.mmsi);
      const isSelected = selectedVessel?.mmsi === v.mmsi;
      const highlightIdx = hasHighlight ? highlightedMmsis!.indexOf(v.mmsi) : -1;
      const isHighlighted = highlightIdx !== -1;

      const hoursSinceLastSeen = v.last_seen
        ? (Date.now() - new Date(v.last_seen).getTime()) / 3600000
        : 999;

      let style: L.CircleMarkerOptions;
      if (hasHighlight) {
        if (isHighlighted || isSelected) {
          const highlightColor = isHighlighted
            ? (highlightIdx === 0 ? STS_COLOR_A : STS_COLOR_B)
            : getVesselColor(v);
          style = {
            color: isHighlighted && v.is_sanctioned ? "#ef4444" : "#ffffff",
            fillColor: highlightColor,
            opacity: 1,
            fillOpacity: 1,
            weight: 4,
            radius: 11,
          };
        } else {
          style = {
            color: "#475569",
            fillColor: "#334155",
            opacity: 0.25,
            fillOpacity: 0.15,
            weight: 1,
            radius: 4,
          };
        }
      } else {
        style = {
          color: isSelected ? "#ffffff" : getVesselColor(v),
          fillColor: getVesselColor(v),
          opacity: 1,
          fillOpacity: hoursSinceLastSeen > 24 ? 0.3 : (hoursSinceLastSeen > 6 ? 0.5 : 0.9),
          weight: isSelected ? 3 : 2,
          radius: isSelected ? 10 : 7,
        };
      }

      if (!marker) {
        marker = L.circleMarker([v.last_lat, v.last_lon], { ...style, pane: "vesselPane" }).addTo(map);
        const tooltipContent = `<span style="color: #111; font-size: 12px; font-family: sans-serif">${v.name || `MMSI ${v.mmsi}`}</span>`;
        marker.bindTooltip(tooltipContent, { direction: "top", offset: [0, -8] });
        markersRef.current.set(v.mmsi, marker);
      } else {
        marker.setLatLng([v.last_lat, v.last_lon]);
        marker.setStyle(style);
        if (style.radius != null) marker.setRadius(style.radius);
      }

      marker.off("click");
      marker.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        handleVesselClickRef.current(v);
      });

      if (isHighlighted || isSelected) {
        marker.bringToFront();
      }
    });

    markersRef.current.forEach((marker, mmsi) => {
      if (!currentMmsis.has(mmsi)) {
        marker.remove();
        markersRef.current.delete(mmsi);
      }
    });
  }, [vessels, selectedVessel, highlightedMmsis, map]);

  useEffect(() => {
    (window as any).__vesselMarkersMap = markersRef.current;
  }, []);

  return null;
}, (prevProps, nextProps) => {
  return (
    prevProps.vessels === nextProps.vessels &&
    prevProps.selectedVessel?.mmsi === nextProps.selectedVessel?.mmsi &&
    prevProps.highlightedMmsis === nextProps.highlightedMmsis
  );
});

export interface TrailPointItem {
  time: string;
  latitude: number;
  longitude: number;
  speed?: number | null;
}

const TRAIL_COLOR_BUCKETS = 48;

function getTrailAgeColor(t: number): string {
  const clamped = Math.max(0, Math.min(1, t));
  const hue = Math.round(clamped * 130); // 0 = red (oldest), 65 = yellow, 130 = green (newest)
  return `hsl(${hue}, 90%, 52%)`;
}

export const AnimatedTrail = React.memo(function AnimatedTrail({
  trailPoints,
  vesselMmsi,
  interactive = true,
}: {
  trailPoints: TrailPointItem[];
  vesselMmsi: number;
  interactive?: boolean;
}) {
  const map = useMap();
  const [inspectedPoint, setInspectedPoint] = useState<TrailClickResolution | null>(null);

  // Clear inspected popup whenever vessel, trail, or interactive state changes
  useEffect(() => {
    setInspectedPoint(null);
  }, [vesselMmsi, trailPoints, interactive]);

  const handleTrailClick = useCallback(
    (e: L.LeafletMouseEvent) => {
      if (!interactive || trailPoints.length === 0) return;
      L.DomEvent.stopPropagation(e);
      const projected = trailPoints.map((p) => {
        const pt = map.latLngToLayerPoint([p.latitude, p.longitude]);
        return { x: pt.x, y: pt.y };
      });
      const clickPt = map.latLngToLayerPoint(e.latlng);
      const resolved = resolveTrailClick(trailPoints, projected, { x: clickPt.x, y: clickPt.y }, 10);
      if (resolved) {
        setInspectedPoint(resolved);
      }
    },
    [interactive, map, trailPoints]
  );

  useEffect(() => {
    if (trailPoints.length === 0) return;

    const times = trailPoints.map((p) => {
      const ms = Date.parse(p.time);
      return Number.isFinite(ms) ? ms : 0;
    });
    const minTime = times[0];
    const maxTime = times[times.length - 1];
    const span = maxTime - minTime;

    const getRatio = (idx: number) => {
      if (span > 0) return Math.max(0, Math.min(1, (times[idx] - minTime) / span));
      return trailPoints.length > 1 ? idx / (trailPoints.length - 1) : 1;
    };

    const canvasRenderer = L.canvas({ padding: 0.5 });
    const dotsGroup = L.layerGroup();

    for (let idx = 0; idx < trailPoints.length; idx++) {
      const pt = trailPoints[idx];
      const color = getTrailAgeColor(getRatio(idx));
      L.circleMarker([pt.latitude, pt.longitude], {
        renderer: canvasRenderer,
        radius: 2.5,
        color,
        fillColor: color,
        fillOpacity: 0.85,
        weight: 0,
        interactive: false,
      }).addTo(dotsGroup);
    }

    dotsGroup.addTo(map);
    return () => {
      dotsGroup.remove();
      canvasRenderer.remove();
    };
  }, [map, trailPoints, vesselMmsi]);

  if (trailPoints.length === 0) return null;

  const times = trailPoints.map((p) => {
    const ms = Date.parse(p.time);
    return Number.isFinite(ms) ? ms : 0;
  });
  const minTime = times[0];
  const maxTime = times[times.length - 1];
  const span = maxTime - minTime;

  const getRatio = (idx: number) => {
    if (span > 0) return Math.max(0, Math.min(1, (times[idx] - minTime) / span));
    return trailPoints.length > 1 ? idx / (trailPoints.length - 1) : 1;
  };

  // Group consecutive segments into color buckets (max ~48 Polylines) for smooth gradient + fast rendering.
  // Break the polyline across >1,500 km cross-region jumps (e.g. separate voyages months apart).
  const runs: { positions: [number, number][]; color: string }[] = [];
  let currentBucket = -1;

  for (let i = 0; i < trailPoints.length - 1; i++) {
    const p1: [number, number] = [trailPoints[i].latitude, trailPoints[i].longitude];
    const p2: [number, number] = [trailPoints[i + 1].latitude, trailPoints[i + 1].longitude];
    if (haversineKm(p1[0], p1[1], p2[0], p2[1]) > TRAIL_BREAK_DISTANCE_KM) {
      currentBucket = -1;
      continue;
    }

    const midRatio = (getRatio(i) + getRatio(i + 1)) / 2;
    const bucket = Math.min(TRAIL_COLOR_BUCKETS - 1, Math.floor(midRatio * TRAIL_COLOR_BUCKETS));

    if (bucket !== currentBucket || runs.length === 0) {
      currentBucket = bucket;
      runs.push({
        positions: [p1, p2],
        color: getTrailAgeColor((bucket + 0.5) / TRAIL_COLOR_BUCKETS),
      });
    } else {
      runs[runs.length - 1].positions.push(p2);
    }
  }

  const contiguousSegments = splitTrailSegments(trailPoints).filter((seg) => seg.length >= 2);
  const isEstimated = inspectedPoint?.kind === "estimated";
  const pinColor = isEstimated ? "#f59e0b" : "#06b6d4";
  const utcLabel = inspectedPoint ? formatTrailUtcDateTime(inspectedPoint.timeMs) : "";
  const localLabel = inspectedPoint ? formatTrailLocalDateTime(inspectedPoint.timeMs) : "";
  const rangeLabel =
    inspectedPoint &&
    isEstimated &&
    inspectedPoint.prevTimeMs !== undefined &&
    inspectedPoint.nextTimeMs !== undefined
      ? formatTrailUtcRange(inspectedPoint.prevTimeMs, inspectedPoint.nextTimeMs)
      : "";

  return (
    <div key={`trail-container-${vesselMmsi}`}>
      <style>{`
        path.animated-dash-line-${vesselMmsi} {
          stroke-dasharray: 10, 15 !important;
          animation: dash-anim-${vesselMmsi} 1.5s linear infinite !important;
        }
        @keyframes dash-anim-${vesselMmsi} {
          0% { stroke-dashoffset: 25; }
          100% { stroke-dashoffset: 0; }
        }
      `}</style>

      {runs.map((run, idx) => (
        <Polyline
          key={`trail-seg-${vesselMmsi}-${idx}`}
          positions={run.positions}
          interactive={false}
          pathOptions={{
            color: run.color,
            weight: 3.5,
            opacity: 0.9,
          }}
        />
      ))}

      {contiguousSegments.map((seg, segIdx) => (
        <Polyline
          key={`trail-dash-${vesselMmsi}-${segIdx}`}
          positions={seg.map((p) => [p.latitude, p.longitude] as [number, number])}
          interactive={false}
          pathOptions={{
            color: "#ffffff",
            weight: 2,
            opacity: 0.3,
            className: `animated-dash-line-${vesselMmsi}`,
          }}
        />
      ))}

      {interactive &&
        contiguousSegments.map((seg, segIdx) => (
          <Polyline
            key={`trail-hit-${vesselMmsi}-${segIdx}`}
            positions={seg.map((p) => [p.latitude, p.longitude] as [number, number])}
            interactive={true}
            pathOptions={{
              color: "#000000",
              weight: 18,
              opacity: 0,
            }}
            eventHandlers={{
              click: handleTrailClick,
            }}
          />
        ))}

      {interactive && trailPoints.length === 1 && (
        <CircleMarker
          center={[trailPoints[0].latitude, trailPoints[0].longitude]}
          radius={12}
          interactive={true}
          pathOptions={{ opacity: 0, fillOpacity: 0 }}
          eventHandlers={{ click: handleTrailClick }}
        />
      )}

      {inspectedPoint && (
        <>
          <CircleMarker
            center={[inspectedPoint.lat, inspectedPoint.lon]}
            radius={6}
            interactive={false}
            pathOptions={{
              color: "#ffffff",
              weight: 2,
              fillColor: pinColor,
              fillOpacity: 1,
            }}
          />
          <Popup
            key={`trail-popup-${inspectedPoint.lat.toFixed(5)}-${inspectedPoint.lon.toFixed(5)}-${inspectedPoint.timeMs}`}
            position={[inspectedPoint.lat, inspectedPoint.lon]}
            offset={[0, -6]}
            eventHandlers={{
              remove: () => setInspectedPoint(null),
            }}
          >
            <div
              data-testid="trail-timestamp-popup"
              style={{
                minWidth: 185,
                fontFamily: "Inter, system-ui, sans-serif",
                fontSize: 12,
                lineHeight: 1.4,
                color: "#0f172a",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 6, marginBottom: 4 }}>
                <span
                  style={{
                    display: "inline-block",
                    padding: "1px 6px",
                    borderRadius: 999,
                    fontSize: 10,
                    fontWeight: 700,
                    letterSpacing: "0.02em",
                    background: isEstimated ? "#fef3c7" : "#cffafe",
                    color: isEstimated ? "#92400e" : "#155e75",
                  }}
                >
                  {isEstimated ? "ESTIMATED" : "RECORDED AIS FIX"}
                </span>
              </div>
              <div style={{ fontWeight: 700, fontSize: 13, color: "#0f172a" }}>
                {isEstimated ? `~${utcLabel}` : utcLabel}
              </div>
              {localLabel && (
                <div style={{ fontSize: 11, color: "#475569", marginTop: 1 }}>
                  Local: {isEstimated ? `~${localLabel}` : localLabel}
                </div>
              )}
              {rangeLabel && (
                <div style={{ fontSize: 10.5, color: "#64748b", marginTop: 2 }}>
                  Interpolated between {rangeLabel}
                </div>
              )}
              <div
                style={{
                  marginTop: 5,
                  paddingTop: 4,
                  borderTop: "1px solid #e2e8f0",
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 10,
                  fontSize: 11,
                  color: "#334155",
                }}
              >
                <span>
                  {inspectedPoint.lat.toFixed(4)}°, {inspectedPoint.lon.toFixed(4)}°
                </span>
                {inspectedPoint.speed !== null && (
                  <span style={{ fontWeight: 600 }}>
                    {isEstimated ? "~" : ""}
                    {inspectedPoint.speed.toFixed(1)} kn
                  </span>
                )}
              </div>
            </div>
          </Popup>
        </>
      )}
    </div>
  );
}, (prevProps, nextProps) => {
  return (
    prevProps.vesselMmsi === nextProps.vesselMmsi &&
    prevProps.trailPoints === nextProps.trailPoints &&
    prevProps.interactive === nextProps.interactive
  );
});
