import React, { useCallback, useEffect, useRef } from "react";
import L from "leaflet";
import { useMap } from "react-leaflet";
import type { VesselReplayResponse, VesselReplayTrack } from "@/lib/types";
import {
  extractWakeTail,
  getReplayMotionColor,
  interpolateTrackAt,
  type InterpolatedVesselState,
} from "./replayUtils";
import { shipCanvas, shipMarker, type ShipLook, type ShipMarker } from "./ShipMarker";
import { bindShipTooltip, hullLook } from "./shipLook";
import { kindOf } from "./shipTypes";
import type { ShipColour } from "./useShipColour";

export interface MapBoundsAccessor {
  getBounds: () => { lat_min: number; lon_min: number; lat_max: number; lon_max: number };
  setView: (lat: number, lon: number, zoom: number) => void;
}

export interface ReplayClockBridge {
  currentSec: number;
  activeCount: number;
  listeners: Set<(sec: number, activeCount: number) => void>;
  seekTo: ((sec: number) => void) | null;
}

export function createReplayClockBridge(): ReplayClockBridge {
  return {
    currentSec: 0,
    activeCount: 0,
    listeners: new Set(),
    seekTo: null,
  };
}

/** Exposes Leaflet map.getBounds() and setView() to parent MapView via a ref without causing re-renders. */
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
      setView: (lat: number, lon: number, zoom: number) => {
        map.setView([lat, lon], zoom, { animate: false });
      },
    };
    return () => {
      accessorRef.current = null;
    };
  }, [map, accessorRef]);

  return null;
}

/** The ship at one moment of the past. Cargo, berth and anchor of that moment are not known, so none is drawn. */
function replayLook(
  track: VesselReplayTrack,
  state: InterpolatedVesselState,
  colour: ShipColour,
  isSelected: boolean,
): ShipLook {
  return {
    ...hullLook(track),
    color: colour === "type" ? kindOf(track).color : getReplayMotionColor(state),
    fill: null,
    bow: state.bow,
    opacity: 1,
    badge: null,
    anomaly: false,
    emphasis: isSelected ? "selected" : null,
  };
}

interface ReplayLayerProps {
  replayData: (Pick<VesselReplayResponse, "vessels"> & { bbox?: VesselReplayResponse["bbox"] }) | null;
  clockBridge: ReplayClockBridge;
  startSec: number;
  endSec: number;
  isPlaying: boolean;
  speedSecPerSec: number;
  loop: boolean;
  showWakeTails: boolean;
  wakeTailHours?: number;
  selectedMmsi: number | null;
  focusMmsi?: number | null;
  colour: ShipColour;
  /** Changes to how a ship is drawn at a moment, over the usual colour. */
  lookAt?: (track: VesselReplayTrack, sec: number) => Partial<ShipLook>;
  isShown: (track: VesselReplayTrack) => boolean;
  onSelectVessel: (track: VesselReplayTrack, state: InterpolatedVesselState, atSec: number) => void;
  onPlaybackEnd: () => void;
}

const UI_NOTIFY_INTERVAL_MS = 100; // ~10 Hz HUD clock updates; 0 MapView re-renders

/**
 * High-performance Canvas-backed Leaflet layer for fast-forward vessel movement playback.
 * Runs its own 60 FPS requestAnimationFrame loop and updates Leaflet Canvas markers/polylines
 * imperatively in-place with zero parent React re-renders.
 */
export const ReplayLayer = React.memo(function ReplayLayer({
  replayData,
  clockBridge,
  startSec,
  endSec,
  isPlaying,
  speedSecPerSec,
  loop,
  showWakeTails,
  wakeTailHours = 3,
  selectedMmsi,
  focusMmsi = null,
  colour,
  lookAt,
  isShown,
  onSelectVessel,
  onPlaybackEnd,
}: ReplayLayerProps) {
  const map = useMap();
  const shipCanvasRef = useRef<L.Canvas | null>(null);
  const tailCanvasRef = useRef<L.Canvas | null>(null);
  const markersRef = useRef<Map<number, ShipMarker>>(new Map());
  const tailsRef = useRef<Map<number, L.Polyline>>(new Map());
  const bboxRectRef = useRef<L.Rectangle | null>(null);
  const lastStateRef = useRef<Map<number, InterpolatedVesselState>>(new Map());
  const tracksByMmsiRef = useRef<Map<number, VesselReplayTrack>>(new Map());

  const onSelectRef = useRef(onSelectVessel);
  const onPlaybackEndRef = useRef(onPlaybackEnd);
  const showWakeTailsRef = useRef(showWakeTails);
  const wakeTailHoursRef = useRef(wakeTailHours);
  const selectedMmsiRef = useRef(selectedMmsi);
  const replayDataRef = useRef(replayData);
  const focusMmsiRef = useRef(focusMmsi);
  const colourRef = useRef(colour);
  const isShownRef = useRef(isShown);
  const lookAtRef = useRef(lookAt);

  useEffect(() => {
    onSelectRef.current = onSelectVessel;
  }, [onSelectVessel]);

  useEffect(() => {
    onPlaybackEndRef.current = onPlaybackEnd;
  }, [onPlaybackEnd]);

  useEffect(() => {
    showWakeTailsRef.current = showWakeTails;
  }, [showWakeTails]);

  useEffect(() => {
    wakeTailHoursRef.current = wakeTailHours;
  }, [wakeTailHours]);

  useEffect(() => {
    selectedMmsiRef.current = selectedMmsi;
  }, [selectedMmsi]);

  useEffect(() => {
    focusMmsiRef.current = focusMmsi;
  }, [focusMmsi]);

  useEffect(() => {
    colourRef.current = colour;
    isShownRef.current = isShown;
    lookAtRef.current = lookAt;
  }, [colour, isShown, lookAt]);

  useEffect(() => {
    replayDataRef.current = replayData;
    const byMmsi = new Map<number, VesselReplayTrack>();
    if (replayData) {
      for (const t of replayData.vessels) byMmsi.set(t.mmsi, t);
    }
    tracksByMmsiRef.current = byMmsi;
  }, [replayData]);

  const notifyListeners = useCallback(
    (sec: number, activeCount: number) => {
      clockBridge.currentSec = sec;
      clockBridge.activeCount = activeCount;
      clockBridge.listeners.forEach((fn) => fn(sec, activeCount));
    },
    [clockBridge]
  );

  const renderFrame = useCallback(
    (targetSec: number): number => {
      const ships = shipCanvasRef.current;
      const tails = tailCanvasRef.current;
      const data = replayDataRef.current;
      if (!ships || !tails || !data) {
        return 0;
      }

      const activeMmsis = new Set<number>();
      const tailSeconds = showWakeTailsRef.current ? wakeTailHoursRef.current * 3600 : 0;
      const selMmsi = selectedMmsiRef.current;

      const focus = focusMmsiRef.current;
      for (const track of data.vessels) {
        if (focus != null && track.mmsi !== focus) continue;
        const isSelected = selMmsi === track.mmsi;
        if (!isShownRef.current(track)) continue;
        const state = interpolateTrackAt(track, targetSec);
        if (!state) continue;

        activeMmsis.add(track.mmsi);
        lastStateRef.current.set(track.mmsi, state);

        const look = { ...replayLook(track, state, colourRef.current, isSelected), ...lookAtRef.current?.(track, targetSec) };
        const { color } = look;
        let marker = markersRef.current.get(track.mmsi);
        if (!marker) {
          marker = shipMarker([state.lat, state.lon], look, { renderer: ships, pane: "replayPane" }).addTo(map);
          bindShipTooltip(marker, () => {
            const speed = lastStateRef.current.get(track.mmsi)?.speed;
            return {
              ship: tracksByMmsiRef.current.get(track.mmsi) ?? track,
              note: speed != null ? `${speed.toFixed(1)} kn` : undefined,
            };
          });
          marker.on("click", (e) => {
            L.DomEvent.stopPropagation(e);
            const latest = lastStateRef.current.get(track.mmsi) ?? state;
            onSelectRef.current(track, latest, clockBridge.currentSec);
          });
          markersRef.current.set(track.mmsi, marker);
        } else {
          marker.moveTo([state.lat, state.lon], look);
        }

        let tail = tailsRef.current.get(track.mmsi);
        if (tailSeconds > 0) {
          const segments = extractWakeTail(track, targetSec, tailSeconds, state);
          if (segments.length > 0 && segments[0].length >= 2) {
            if (!tail) {
              tail = L.polyline(segments[0], {
                renderer: tails,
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

      return activeMmsis.size;
    },
    [map, clockBridge]
  );

  // Create dedicated pane & Canvas renderer once on mount
  useEffect(() => {
    if (!map.getPane("replayPane")) {
      const pane = map.createPane("replayPane");
      pane.style.zIndex = "615";
    }
    // The trails first, so that the ships and their clicks are above them
    const tailCanvas = L.canvas({ padding: 0.5, pane: "replayPane" }).addTo(map);
    const ships = shipCanvas({ padding: 0.5, pane: "replayPane" }).addTo(map);
    tailCanvasRef.current = tailCanvas;
    shipCanvasRef.current = ships;
    (window as any).__replayMarkersMap = markersRef.current;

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
      ships.remove();
      tailCanvas.remove();
      shipCanvasRef.current = null;
      tailCanvasRef.current = null;
    };
  }, [map]);

  // Register imperative seek callback on clockBridge
  useEffect(() => {
    clockBridge.seekTo = (sec: number) => {
      const active = renderFrame(sec);
      notifyListeners(sec, active);
    };
    return () => {
      clockBridge.seekTo = null;
    };
  }, [clockBridge, renderFrame, notifyListeners]);

  // Render subtle dashed boundary for the loaded replay viewport bbox
  useEffect(() => {
    if (bboxRectRef.current) {
      bboxRectRef.current.remove();
      bboxRectRef.current = null;
    }
    if (!replayData?.bbox) return;
    const { lat_min, lon_min, lat_max, lon_max } = replayData.bbox;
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

  // Reset markers/tails and paint initial frame when dataset changes
  useEffect(() => {
    markersRef.current.forEach((m) => m.remove());
    markersRef.current.clear();
    tailsRef.current.forEach((t) => t.remove());
    tailsRef.current.clear();
    lastStateRef.current.clear();

    if (replayData && startSec > 0) {
      const active = renderFrame(startSec);
      notifyListeners(startSec, active);
    } else {
      notifyListeners(0, 0);
    }
  }, [replayData, startSec, renderFrame, notifyListeners]);

  // Re-paint current frame immediately when a visual choice changes
  useEffect(() => {
    if (!replayData) return;
    const active = renderFrame(clockBridge.currentSec);
    notifyListeners(clockBridge.currentSec, active);
  }, [replayData, showWakeTails, wakeTailHours, selectedMmsi, focusMmsi, colour, isShown, clockBridge, renderFrame, notifyListeners]);

  // Zoom to the focused vessel's whole track when focus changes
  useEffect(() => {
    if (focusMmsi == null || !replayData) return;
    const track = replayData.vessels.find((t) => t.mmsi === focusMmsi);
    if (!track) return;
    const pts: [number, number][] = track.points.map((p) => [p[1], p[2]]);
    if (pts.length > 0) map.fitBounds(L.latLngBounds(pts), { padding: [60, 60], maxZoom: 10, animate: false });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusMmsi, map]);

  // Self-contained 60 FPS RAF playback loop (zero MapView React re-renders)
  useEffect(() => {
    if (!isPlaying || !replayData || endSec <= startSec) {
      return;
    }

    let rafId: number | null = null;
    let lastFrameMs = performance.now();
    let lastUiNotifyMs = 0;

    const tick = (nowMs: number) => {
      const dtSec = Math.min(0.1, Math.max(0, (nowMs - lastFrameMs) / 1000));
      lastFrameMs = nowMs;

      let nextSec = clockBridge.currentSec + dtSec * speedSecPerSec;
      let reachedEnd = false;
      if (nextSec >= endSec) {
        if (loop) {
          nextSec = startSec;
        } else {
          nextSec = endSec;
          reachedEnd = true;
        }
      }

      clockBridge.currentSec = nextSec;
      const active = renderFrame(nextSec);

      if (reachedEnd || nowMs - lastUiNotifyMs >= UI_NOTIFY_INTERVAL_MS) {
        lastUiNotifyMs = nowMs;
        notifyListeners(nextSec, active);
      }

      if (reachedEnd) {
        onPlaybackEndRef.current();
        return;
      }

      rafId = requestAnimationFrame(tick);
    };

    rafId = requestAnimationFrame(tick);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
    };
  }, [isPlaying, replayData, startSec, endSec, speedSecPerSec, loop, clockBridge, renderFrame, notifyListeners]);

  return null;
});
