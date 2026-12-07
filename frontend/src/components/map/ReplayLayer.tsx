import React, { useEffect, useRef } from "react";
import L from "leaflet";
import { useMap } from "react-leaflet";
import type { VesselReplayResponse, VesselReplayTrack } from "@/lib/types";
import {
  extractWakeTail,
  getReplayMarkerColor,
  interpolateTrackAt,
  type InterpolatedVesselState,
} from "./replayUtils";

export interface MapBoundsAccessor {
  getBounds: () => { lat_min: number; lon_min: number; lat_max: number; lon_max: number };
}

/** Exposes Leaflet map.getBounds() to parent MapView via a ref without causing re-renders. */
export function MapBoundsBridge({
  accessorRef,
}: {
  accessorRef: React.MutableRefObject<MapBoundsAccessor | null>;
}) {
  const map = useMap();

  useEffect(() => {
    accessorRef.current = {
      getBounds: () => {
        const b = map.getBounds();
        return {
          lat_min: Number(b.getSouth().toFixed(5)),
          lon_min: Number(b.getWest().toFixed(5)),
          lat_max: Number(b.getNorth().toFixed(5)),
          lon_max: Number(b.getEast().toFixed(5)),
        };
      },
    };
    return () => {
      accessorRef.current = null;
    };
  }, [map, accessorRef]);

  return null;
}

interface ReplayLayerProps {
  replayData: VesselReplayResponse | null;
  currentTimeSec: number;
  showWakeTails: boolean;
  wakeTailHours?: number;
  selectedMmsi: number | null;
  onSelectVessel: (track: VesselReplayTrack, state: InterpolatedVesselState) => void;
  onActiveCountChange?: (activeCount: number) => void;
}

/**
 * High-performance Canvas-backed Leaflet layer for fast-forward vessel movement playback.
 * Imperatively updates circle markers and wake polylines in-place to stay smooth at 60 FPS.
 */
export const ReplayLayer = React.memo(function ReplayLayer({
  replayData,
  currentTimeSec,
  showWakeTails,
  wakeTailHours = 3,
  selectedMmsi,
  onSelectVessel,
  onActiveCountChange,
}: ReplayLayerProps) {
  const map = useMap();
  const canvasRef = useRef<L.Canvas | null>(null);
  const markersRef = useRef<Map<number, L.CircleMarker>>(new Map());
  const tailsRef = useRef<Map<number, L.Polyline>>(new Map());
  const bboxRectRef = useRef<L.Rectangle | null>(null);
  const lastStateRef = useRef<Map<number, InterpolatedVesselState>>(new Map());
  const onSelectRef = useRef(onSelectVessel);
  const onActiveCountRef = useRef(onActiveCountChange);

  useEffect(() => {
    onSelectRef.current = onSelectVessel;
  }, [onSelectVessel]);

  useEffect(() => {
    onActiveCountRef.current = onActiveCountChange;
  }, [onActiveCountChange]);

  // Create dedicated pane & Canvas renderer once on mount
  useEffect(() => {
    if (!map.getPane("replayPane")) {
      const pane = map.createPane("replayPane");
      pane.style.zIndex = "615";
    }
    const renderer = L.canvas({ padding: 0.5, pane: "replayPane" });
    canvasRef.current = renderer;

    return () => {
      markersRef.current.forEach((m) => m.remove());
      markersRef.current.clear();
      tailsRef.current.forEach((t) => t.remove());
      tailsRef.current.clear();
      lastStateRef.current.clear();
      if (bboxRectRef.current) {
        bboxRectRef.current.remove();
        bboxRectRef.current = null;
      }
      renderer.remove();
      canvasRef.current = null;
    };
  }, [map]);

  // Render subtle dashed boundary for the loaded replay viewport bbox
  useEffect(() => {
    if (bboxRectRef.current) {
      bboxRectRef.current.remove();
      bboxRectRef.current = null;
    }
    if (!replayData?.bbox) return;
    const { lat_min, lon_min, lat_max, lon_max } = replayData.bbox;
    // Skip rectangle if bbox wraps antimeridian (lon_min > lon_max) to avoid stretched band
    if (lon_min > lon_max) return;

    const rect = L.rectangle(
      [
        [lat_min, lon_min],
        [lat_max, lon_max],
      ],
      {
        color: "#22d3ee",
        weight: 1.5,
        dashArray: "6 5",
        fill: false,
        opacity: 0.55,
        interactive: false,
        pane: "replayPane",
      }
    ).addTo(map);
    bboxRectRef.current = rect;

    return () => {
      rect.remove();
      if (bboxRectRef.current === rect) bboxRectRef.current = null;
    };
  }, [map, replayData]);

  // Reset markers/tails when dataset changes
  useEffect(() => {
    markersRef.current.forEach((m) => m.remove());
    markersRef.current.clear();
    tailsRef.current.forEach((t) => t.remove());
    tailsRef.current.clear();
    lastStateRef.current.clear();
  }, [replayData]);

  // Imperatively update all vessel positions and wake tails for `currentTimeSec`
  useEffect(() => {
    const renderer = canvasRef.current;
    if (!renderer || !replayData) {
      onActiveCountRef.current?.(0);
      return;
    }

    const activeMmsis = new Set<number>();
    const tailSeconds = showWakeTails ? wakeTailHours * 3600 : 0;

    for (const track of replayData.vessels) {
      const state = interpolateTrackAt(track, currentTimeSec);
      if (!state) continue;

      activeMmsis.add(track.mmsi);
      lastStateRef.current.set(track.mmsi, state);

      const color = getReplayMarkerColor(track, state);
      const isSelected = selectedMmsi === track.mmsi;
      const style: L.CircleMarkerOptions = {
        renderer,
        pane: "replayPane",
        color: isSelected ? "#ffffff" : color,
        fillColor: color,
        opacity: 1,
        fillOpacity: state.moving ? 0.92 : 0.72,
        weight: isSelected ? 3 : 1.5,
        radius: isSelected ? 9 : state.moving ? 6 : 4.5,
      };

      let marker = markersRef.current.get(track.mmsi);
      if (!marker) {
        marker = L.circleMarker([state.lat, state.lon], style).addTo(map);
        const speedLabel = state.speed != null ? ` · ${state.speed.toFixed(1)} kn` : "";
        marker.bindTooltip(
          `<span style="color:#111;font-size:12px;font-family:sans-serif">${track.name || `MMSI ${track.mmsi}`}${speedLabel}</span>`,
          { direction: "top", offset: [0, -8] }
        );
        marker.on("click", (e) => {
          L.DomEvent.stopPropagation(e);
          const latest = lastStateRef.current.get(track.mmsi) ?? state;
          onSelectRef.current(track, latest);
        });
        markersRef.current.set(track.mmsi, marker);
      } else {
        marker.setLatLng([state.lat, state.lon]);
        marker.setStyle(style);
        if (style.radius != null) marker.setRadius(style.radius);
      }

      if (isSelected) {
        marker.bringToFront();
      }

      // Wake tail polyline
      let tail = tailsRef.current.get(track.mmsi);
      if (tailSeconds > 0) {
        const segments = extractWakeTail(track, currentTimeSec, tailSeconds, state);
        if (segments.length > 0 && segments[0].length >= 2) {
          if (!tail) {
            tail = L.polyline(segments[0], {
              renderer,
              pane: "replayPane",
              color,
              weight: isSelected ? 3 : 1.8,
              opacity: isSelected ? 0.9 : 0.48,
              interactive: false,
            }).addTo(map);
            tailsRef.current.set(track.mmsi, tail);
          } else {
            tail.setLatLngs(segments[0]);
            tail.setStyle({
              color,
              weight: isSelected ? 3 : 1.8,
              opacity: isSelected ? 0.9 : 0.48,
            });
          }
        } else if (tail) {
          tail.remove();
          tailsRef.current.delete(track.mmsi);
        }
      } else if (tail) {
        tail.remove();
        tailsRef.current.delete(track.mmsi);
      }
    }

    // Remove markers & tails for vessels not active at currentTimeSec
    markersRef.current.forEach((marker, mmsi) => {
      if (!activeMmsis.has(mmsi)) {
        marker.remove();
        markersRef.current.delete(mmsi);
        lastStateRef.current.delete(mmsi);
      }
    });
    tailsRef.current.forEach((tail, mmsi) => {
      if (!activeMmsis.has(mmsi)) {
        tail.remove();
        tailsRef.current.delete(mmsi);
      }
    });

    onActiveCountRef.current?.(activeMmsis.size);
  }, [map, replayData, currentTimeSec, showWakeTails, wakeTailHours, selectedMmsi]);

  return null;
});
