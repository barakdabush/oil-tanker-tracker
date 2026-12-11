import React, { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { useMap, Polyline, CircleMarker, Popup } from "react-leaflet";
import type { Vessel } from "@/lib/types";
import {
  getVesselColor,
  getVesselStateKey,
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

const _stateIconCache = new Map<string, L.DivIcon>();

function getPortStateIcon(
  stateKey: "at_port" | "anchored_waiting",
  selected: boolean,
  anomaly: boolean
): L.DivIcon {
  const cacheKey = `${stateKey}:${selected ? 1 : 0}:${anomaly ? 1 : 0}`;
  const cached = _stateIconCache.get(cacheKey);
  if (cached) return cached;

  const size = selected ? 24 : 18;
  const half = size / 2;
  const border = selected ? "2.5px solid #ffffff" : stateKey === "at_port" ? "1.5px solid #38bdf8" : "1.5px solid #fbbf24";
  const bg = stateKey === "at_port" ? "#0284c7" : "#b45309";
  const radius = stateKey === "at_port" ? "5px" : "50%";
  const shadow = selected
    ? `0 0 0 2px ${stateKey === "at_port" ? "rgba(56,189,248,0.65)" : "rgba(245,158,11,0.65)"}, 0 2px 6px rgba(0,0,0,0.6)`
    : "0 1px 4px rgba(0,0,0,0.55)";

  // Crisp 12x12 inner SVG: At Berth = cargo load/unload arrows + jetty bar; Anchored = classic anchor
  const svgInner =
    stateKey === "at_port"
      ? `<svg width="${selected ? 14 : 11}" height="${selected ? 14 : 11}" viewBox="0 0 16 16" fill="none" stroke="#ffffff" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 10V3M5 3L2.5 5.5M5 3L7.5 5.5"/><path d="M11 3v7M11 10l-2.5-2.5M11 10l2.5-2.5"/><path d="M2 13.5h12"/></svg>`
      : `<svg width="${selected ? 14 : 11}" height="${selected ? 14 : 11}" viewBox="0 0 16 16" fill="none" stroke="#ffffff" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><circle cx="8" cy="3.2" r="1.4"/><path d="M8 4.6V13.5"/><path d="M5.2 6.8h5.6"/><path d="M3.2 9.5c0 2.6 2.1 4 4.8 4s4.8-1.4 4.8-4"/></svg>`;

  const anomalyDot = anomaly
    ? `<span style="position:absolute;top:-3px;right:-3px;width:7px;height:7px;border-radius:50%;background:#fde047;border:1.5px solid #0f172a;"></span>`
    : "";

  const icon = L.divIcon({
    className: "vessel-state-div-icon",
    iconSize: [size, size],
    iconAnchor: [half, half],
    html: `<div style="position:relative;width:${size}px;height:${size}px;border-radius:${radius};background:${bg};border:${border};box-shadow:${shadow};display:flex;align-items:center;justify-content:center;cursor:pointer;">${svgInner}${anomalyDot}</div>`,
  });
  _stateIconCache.set(cacheKey, icon);
  return icon;
}

export type VesselMarkerEntry = {
  layer: L.CircleMarker | L.Marker;
  isIcon: boolean;
  iconKey?: string;
  lat: number;
  lon: number;
  styleKey?: string;
  zIndexOffset?: number;
};

const RICH_PORT_ICON_MIN_ZOOM = 9;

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
  const markersRef = useRef<Map<number, VesselMarkerEntry>>(new Map());
  const vesselByMmsiRef = useRef<Map<number, Vessel>>(new Map());
  const canvasRendererRef = useRef<L.Canvas | null>(null);
  const handleVesselClickRef = useRef(handleVesselClick);
  const [useRichPortIcons, setUseRichPortIcons] = useState<boolean>(
    () => map.getZoom() >= RICH_PORT_ICON_MIN_ZOOM
  );

  useEffect(() => {
    handleVesselClickRef.current = handleVesselClick;
  }, [handleVesselClick]);

  // Only re-render when crossing the zoom threshold for rich HTML port/anchor icons
  useEffect(() => {
    const onZoomEnd = () => {
      const next = map.getZoom() >= RICH_PORT_ICON_MIN_ZOOM;
      setUseRichPortIcons((prev) => (prev === next ? prev : next));
    };
    map.on("zoomend", onZoomEnd);
    return () => {
      map.off("zoomend", onZoomEnd);
    };
  }, [map]);

  // Create dedicated Canvas renderer on vesselPane and clean up on unmount
  useEffect(() => {
    if (!map.getPane("vesselPane")) {
      const pane = map.createPane("vesselPane");
      pane.style.zIndex = "590";
    }
    const renderer = L.canvas({ padding: 0.5, pane: "vesselPane" });
    renderer.addTo(map);
    canvasRendererRef.current = renderer;
    (window as any).__vesselMarkersMap = markersRef.current;

    return () => {
      markersRef.current.forEach((entry) => entry.layer.remove());
      markersRef.current.clear();
      vesselByMmsiRef.current.clear();
      renderer.remove();
      canvasRendererRef.current = null;
    };
  }, [map]);

  useEffect(() => {
    if (!map.getPane("vesselPane")) {
      const pane = map.createPane("vesselPane");
      pane.style.zIndex = "610";
    }
    if (!canvasRendererRef.current) {
      const renderer = L.canvas({ padding: 0.5, pane: "vesselPane" });
      renderer.addTo(map);
      canvasRendererRef.current = renderer;
    }
    const canvasRenderer = canvasRendererRef.current;

    const currentMmsis = new Set<number>();
    const hasHighlight = Boolean(highlightedMmsis && highlightedMmsis.length > 0);
    const nowMs = Date.now();

    for (let i = 0; i < vessels.length; i++) {
      const v = vessels[i];
      if (v.last_lat == null || v.last_lon == null) continue;
      const mmsi = v.mmsi;
      currentMmsis.add(mmsi);
      vesselByMmsiRef.current.set(mmsi, v);

      let entry = markersRef.current.get(mmsi);
      const isSelected = selectedVessel?.mmsi === mmsi;
      const highlightIdx = hasHighlight ? highlightedMmsis!.indexOf(mmsi) : -1;
      const isHighlighted = highlightIdx !== -1;

      const stateKey = getVesselStateKey(v);
      const useStateIcon =
        !hasHighlight &&
        (useRichPortIcons || isSelected) &&
        (stateKey === "at_port" || stateKey === "anchored_waiting");
      const hasAnomaly = Boolean(v.state_reason && v.state_reason.endsWith("_anomaly"));
      const iconKey = useStateIcon
        ? `${stateKey}:${isSelected ? 1 : 0}:${hasAnomaly ? 1 : 0}`
        : undefined;

      // Swap layer type if transitioning between icon marker and canvas circle marker
      if (entry && entry.isIcon !== useStateIcon) {
        entry.layer.remove();
        markersRef.current.delete(mmsi);
        entry = undefined;
      }

      if (useStateIcon) {
        const icon = getPortStateIcon(
          stateKey as "at_port" | "anchored_waiting",
          isSelected,
          hasAnomaly
        );
        const zOffset = isSelected ? 500 : stateKey === "at_port" ? 40 : 20;
        if (!entry) {
          const tooltipContent = `<span style="color: #111; font-size: 12px; font-family: sans-serif">${v.name || `MMSI ${mmsi}`}</span>`;
          const m = L.marker([v.last_lat, v.last_lon], {
            icon,
            pane: "vesselPane",
            zIndexOffset: zOffset,
          }).addTo(map);
          m.bindTooltip(tooltipContent, { direction: "top", offset: [0, -10] });
          m.on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            const latest = vesselByMmsiRef.current.get(mmsi);
            if (latest) handleVesselClickRef.current(latest);
          });
          entry = {
            layer: m,
            isIcon: true,
            iconKey,
            lat: v.last_lat,
            lon: v.last_lon,
            zIndexOffset: zOffset,
          };
          markersRef.current.set(mmsi, entry);
        } else {
          const m = entry.layer as L.Marker;
          if (entry.lat !== v.last_lat || entry.lon !== v.last_lon) {
            m.setLatLng([v.last_lat, v.last_lon]);
            entry.lat = v.last_lat;
            entry.lon = v.last_lon;
          }
          if (entry.iconKey !== iconKey) {
            m.setIcon(icon);
            entry.iconKey = iconKey;
          }
          if (entry.zIndexOffset !== zOffset) {
            m.setZIndexOffset(zOffset);
            entry.zIndexOffset = zOffset;
          }
        }
      } else {
        const hoursSinceLastSeen = v.last_seen
          ? (nowMs - Date.parse(v.last_seen)) / 3600000
          : 999;

        let style: L.CircleMarkerOptions;
        let styleKey: string;
        if (hasHighlight) {
          if (isHighlighted || isSelected) {
            const highlightColor = isHighlighted
              ? (highlightIdx === 0 ? STS_COLOR_A : STS_COLOR_B)
              : getVesselColor(v);
            const strokeColor = isHighlighted && v.is_sanctioned ? "#ef4444" : "#ffffff";
            style = {
              color: strokeColor,
              fillColor: highlightColor,
              opacity: 1,
              fillOpacity: 1,
              weight: 4,
              radius: 11,
            };
            styleKey = `hl:${strokeColor}:${highlightColor}:4:11`;
          } else {
            style = {
              color: "#475569",
              fillColor: "#334155",
              opacity: 0.25,
              fillOpacity: 0.15,
              weight: 1,
              radius: 4,
            };
            styleKey = "dim";
          }
        } else {
          const color = getVesselColor(v);
          const strokeColor = isSelected ? "#ffffff" : color;
          const fillOpacity = hoursSinceLastSeen > 24 ? 0.3 : (hoursSinceLastSeen > 6 ? 0.5 : 0.9);
          const weight = isSelected ? 3 : 2;
          const radius = isSelected ? 10 : 7;
          style = {
            color: strokeColor,
            fillColor: color,
            opacity: 1,
            fillOpacity,
            weight,
            radius,
          };
          styleKey = `${strokeColor}:${color}:${fillOpacity}:${weight}:${radius}`;
        }

        if (!entry) {
          const tooltipContent = `<span style="color: #111; font-size: 12px; font-family: sans-serif">${v.name || `MMSI ${mmsi}`}</span>`;
          const cm = L.circleMarker([v.last_lat, v.last_lon], {
            ...style,
            pane: "vesselPane",
            renderer: canvasRenderer,
          }).addTo(map);
          cm.bindTooltip(tooltipContent, { direction: "top", offset: [0, -8] });
          cm.on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            const latest = vesselByMmsiRef.current.get(mmsi);
            if (latest) handleVesselClickRef.current(latest);
          });
          entry = {
            layer: cm,
            isIcon: false,
            lat: v.last_lat,
            lon: v.last_lon,
            styleKey,
          };
          markersRef.current.set(mmsi, entry);
        } else {
          const cm = entry.layer as L.CircleMarker;
          if (entry.lat !== v.last_lat || entry.lon !== v.last_lon) {
            cm.setLatLng([v.last_lat, v.last_lon]);
            entry.lat = v.last_lat;
            entry.lon = v.last_lon;
          }
          if (entry.styleKey !== styleKey) {
            cm.setStyle(style);
            if (style.radius != null) cm.setRadius(style.radius);
            entry.styleKey = styleKey;
          }
        }

        if (isHighlighted || isSelected) {
          (entry.layer as L.CircleMarker).bringToFront();
        }
      }
    }

    markersRef.current.forEach((entry, mmsi) => {
      if (!currentMmsis.has(mmsi)) {
        entry.layer.remove();
        markersRef.current.delete(mmsi);
        vesselByMmsiRef.current.delete(mmsi);
      }
    });
  }, [vessels, selectedVessel, highlightedMmsis, useRichPortIcons, map]);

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
