import React, { useEffect, useRef, useState } from "react";
import L from "leaflet";
import { useMap, Polyline, CircleMarker, Popup } from "react-leaflet";
import type { Vessel } from "@/lib/types";
import {
  getVesselColor,
  getVesselStateKey,
  STS_COLOR_A,
  STS_COLOR_B,
  resolveTrailClick,
  formatTrailUtcDateTime,
  formatTrailLocalDateTime,
  formatTrailUtcRange,
  type TrailClickResolution,
} from "./utils";
import { isTrailBreak, splitTrailSegments } from "./trailGaps";
import { shipCanvas, shipMarker, type ShipLook, type ShipMarker } from "./ShipMarker";
import { bowOf, fillOf, kindOf, sizeOf } from "./shipTypes";
import type { ShipColour } from "./useShipColour";

export interface VesselMarkerEntry {
  layer: ShipMarker;
  lat: number;
  lon: number;
  /** Everything the drawing depends on, to skip ships that did not change. */
  lookKey: string;
}

export interface VesselLayerHandle {
  /** Move and restyle one ship at once, without a React render. */
  updateShip: (vessel: Vessel) => void;
}

function lookOf(v: Vessel, colour: ShipColour, selectedMmsi: number | undefined, highlightedMmsis: number[]): ShipLook {
  const pairIndex = highlightedMmsis.indexOf(v.mmsi);
  const isSelected = selectedMmsi === v.mmsi;
  const isDim = highlightedMmsis.length > 0 && pairIndex === -1 && !isSelected;
  const kind = kindOf(v);
  const size = sizeOf(v);
  const stateKey = getVesselStateKey(v);
  const hoursSilent = v.last_seen ? (Date.now() - Date.parse(v.last_seen)) / 3600000 : 999;

  let color = colour === "type" ? kind.color : getVesselColor(v);
  if (pairIndex !== -1) color = pairIndex === 0 ? STS_COLOR_A : STS_COLOR_B;
  if (isDim) color = "#475569";
  let opacity = hoursSilent > 24 ? 0.45 : hoursSilent > 6 ? 0.65 : 1;
  if (isDim) opacity = 0.3;
  else if (isSelected || pairIndex !== -1) opacity = 1;

  return {
    kind: kind.id,
    color,
    length: size.length,
    dot: size.dot,
    rank: size.rank,
    fill: fillOf(v),
    bow: bowOf(v),
    opacity,
    sanction: isDim ? null : v.is_sanctioned ? "certain" : v.sanction ? "possible" : null,
    badge: stateKey === "at_port" ? "berth" : stateKey === "anchored_waiting" ? "anchor" : null,
    anomaly: Boolean(v.state_reason?.endsWith("_anomaly")),
    emphasis: isSelected ? "selected" : pairIndex !== -1 ? "pair" : isDim ? "dim" : null,
  };
}

/** Built when the tooltip opens. As text nodes, because ship names come from outside. */
function tooltipFor(v: Vessel): HTMLElement {
  const root = document.createElement("div");
  root.style.cssText = "color:#111;font-size:12px;font-family:sans-serif";
  root.append(v.name || `MMSI ${v.mmsi}`);
  const facts = [v.tanker_type ? kindOf(v).label : null, v.size_class].filter(Boolean).join(" · ");
  if (facts) {
    const line = document.createElement("div");
    line.style.cssText = "color:#475569;font-size:11px";
    line.append(facts);
    root.append(line);
  }
  return root;
}

const SILENT_AFTER_MS = 6 * 3600_000;

/** The list record, at the position already drawn when a live report made that one newer. */
function withLivePosition(v: Vessel, drawn: Vessel | undefined): Vessel {
  if (!drawn || drawn === v || !(Date.parse(drawn.last_seen ?? "") > Date.parse(v.last_seen ?? ""))) return v;
  // Heard again since the list was made, so it is not out of range any more
  const isBack = v.operational_state === "out_of_range" && Date.now() - Date.parse(drawn.last_seen!) < SILENT_AFTER_MS;
  return {
    ...v,
    operational_state: isBack ? null : v.operational_state,
    last_lat: drawn.last_lat,
    last_lon: drawn.last_lon,
    last_speed: drawn.last_speed,
    last_course: drawn.last_course,
    last_heading: drawn.last_heading,
    last_seen: drawn.last_seen,
    last_source: drawn.last_source,
  };
}

const NO_HIGHLIGHT: number[] = [];

export const VesselLayer = React.memo(function VesselLayer({
  vessels,
  selectedVessel,
  highlightedMmsis,
  colour,
  handleVesselClick,
  handleRef,
}: {
  vessels: Vessel[];
  selectedVessel: Vessel | null;
  highlightedMmsis?: number[] | null;
  colour: ShipColour;
  handleVesselClick: (v: Vessel) => void;
  handleRef: React.RefObject<VesselLayerHandle | null>;
}) {
  const map = useMap();
  const markersRef = useRef<Map<number, VesselMarkerEntry>>(new Map());
  const vesselByMmsiRef = useRef<Map<number, Vessel>>(new Map());
  const rendererRef = useRef<L.Canvas | null>(null);
  const handleVesselClickRef = useRef(handleVesselClick);
  const selectedMmsi = selectedVessel?.mmsi;
  const highlighted = highlightedMmsis ?? NO_HIGHLIGHT;

  useEffect(() => {
    handleVesselClickRef.current = handleVesselClick;
  }, [handleVesselClick]);

  // Dedicated canvas on its own pane, removed on unmount
  useEffect(() => {
    if (!map.getPane("vesselPane")) {
      const pane = map.createPane("vesselPane");
      pane.style.zIndex = "590";
    }
    const renderer = shipCanvas({ padding: 0.5, pane: "vesselPane" });
    renderer.addTo(map);
    rendererRef.current = renderer;
    const markers = markersRef.current;
    const vesselByMmsi = vesselByMmsiRef.current;
    (window as any).__vesselMarkersMap = markers;

    return () => {
      markers.forEach((entry) => entry.layer.remove());
      markers.clear();
      vesselByMmsi.clear();
      renderer.remove();
      rendererRef.current = null;
    };
  }, [map]);

  useEffect(() => {
    const markers = markersRef.current;
    const vesselByMmsi = vesselByMmsiRef.current;

    const addShip = (v: Vessel, look: ShipLook, lookKey: string) => {
      const { mmsi } = v;
      const layer = shipMarker([v.last_lat!, v.last_lon!], look, { pane: "vesselPane", renderer: rendererRef.current! });
      layer.bindTooltip(() => tooltipFor(vesselByMmsi.get(mmsi) ?? v), { direction: "top" });
      layer.on("tooltipopen", ({ tooltip }) => {
        tooltip.options.offset = [0, -layer.reach() - 4];
        tooltip.update();
      });
      layer.on("click", (e) => {
        L.DomEvent.stopPropagation(e);
        const latest = vesselByMmsi.get(mmsi);
        if (latest) handleVesselClickRef.current(latest);
      });
      layer.addTo(map);
      markers.set(mmsi, { layer, lat: v.last_lat!, lon: v.last_lon!, lookKey });
    };

    const showShip = (v: Vessel, canAdd: boolean) => {
      if (v.last_lat == null || v.last_lon == null) return;
      const entry = markers.get(v.mmsi);
      if (!entry && !canAdd) return;
      vesselByMmsi.set(v.mmsi, v);
      const look = lookOf(v, colour, selectedMmsi, highlighted);
      const lookKey = Object.values(look).join("|");
      if (!entry) return addShip(v, look, lookKey);
      if (entry.lookKey !== lookKey) {
        entry.layer.setLook(look);
        entry.lookKey = lookKey;
      }
      if (entry.lat !== v.last_lat || entry.lon !== v.last_lon) {
        entry.layer.setLatLng([v.last_lat, v.last_lon]);
        entry.lat = v.last_lat;
        entry.lon = v.last_lon;
      }
    };

    const shown = new Set<number>();
    for (const v of vessels) {
      if (v.last_lat == null || v.last_lon == null) continue;
      shown.add(v.mmsi);
      showShip(withLivePosition(v, vesselByMmsi.get(v.mmsi)), true);
    }
    markers.forEach((entry, mmsi) => {
      if (shown.has(mmsi)) return;
      entry.layer.remove();
      markers.delete(mmsi);
      vesselByMmsi.delete(mmsi);
    });

    handleRef.current = { updateShip: (v) => showShip(v, false) };
    return () => {
      handleRef.current = null;
    };
  }, [vessels, selectedMmsi, highlighted, colour, map, handleRef]);

  return null;
}, (prevProps, nextProps) => {
  return (
    prevProps.vessels === nextProps.vessels &&
    prevProps.selectedVessel?.mmsi === nextProps.selectedVessel?.mmsi &&
    prevProps.highlightedMmsis === nextProps.highlightedMmsis &&
    prevProps.colour === nextProps.colour
  );
});

export interface TrailPointItem {
  time: string;
  latitude: number;
  longitude: number;
  speed?: number | null;
  mmsi?: number;
}

const TRAIL_COLOR_BUCKETS = 48;
const TRAIL_HIT_RADIUS_PX = 10;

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

  // Listen on the map, not on the trail layer: the full-map vessel and dot canvases
  // sit above the trail and receive every DOM click, so an SVG hit path never fires.
  // Vessel marker clicks stop propagation, so they don't reach this handler.
  useEffect(() => {
    if (!interactive || trailPoints.length === 0) return;
    const segments = splitTrailSegments(trailPoints);
    const isNearTrail = (click: L.Point) =>
      segments.some((seg) => {
        const pts = seg.map((p) => map.latLngToLayerPoint([p.latitude, p.longitude]));
        if (pts.length === 1) return click.distanceTo(pts[0]) <= TRAIL_HIT_RADIUS_PX;
        return pts.some(
          (pt, i) => i > 0 && L.LineUtil.pointToSegmentDistance(click, pts[i - 1], pt) <= TRAIL_HIT_RADIUS_PX
        );
      });
    const handleMapClick = (e: L.LeafletMouseEvent) => {
      if (!isNearTrail(e.layerPoint)) return;
      const projected = trailPoints.map((p) => map.latLngToLayerPoint([p.latitude, p.longitude]));
      const resolved = resolveTrailClick(trailPoints, projected, e.layerPoint, 10);
      if (resolved) {
        setInspectedPoint(resolved);
      }
    };
    map.on("click", handleMapClick);
    return () => {
      map.off("click", handleMapClick);
    };
  }, [interactive, map, trailPoints]);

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
  // Break the polyline across silences and >1,500 km cross-region jumps.
  const runs: { positions: [number, number][]; color: string }[] = [];
  let currentBucket = -1;

  for (let i = 0; i < trailPoints.length - 1; i++) {
    const p1: [number, number] = [trailPoints[i].latitude, trailPoints[i].longitude];
    const p2: [number, number] = [trailPoints[i + 1].latitude, trailPoints[i + 1].longitude];
    if (isTrailBreak(trailPoints[i], trailPoints[i + 1])) {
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
