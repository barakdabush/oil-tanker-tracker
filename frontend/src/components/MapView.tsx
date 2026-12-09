"use client";

import React, { useEffect, useState, useCallback, useRef, useMemo } from "react";
import { MapContainer, TileLayer, CircleMarker, Marker, Popup, Polygon, Polyline, Rectangle, Tooltip, Pane, useMap } from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import type { Vessel, Port, Chokepoint } from "@/lib/types";
import { getApiUrl, getWsUrl } from "@/lib/config";

// Sub-components
import { useMobileNav } from "./AppShell";
import { NavigationControls, KeyboardNavigation, MapUpdater } from "./map/MapControls";
import { VesselLayer, AnimatedTrail } from "./map/VesselLayer";
import { ViewportFetcher } from "./map/ViewportFetcher";
import { VesselDetailPanel, type DockSize } from "./map/VesselDetailPanel";
import { STSDetailPanel } from "./map/STSDetailPanel";
import { SearchBar, MapLayerControls, MapLegend, SarPassBar } from "./map/MapUI";
import { getCongestionColor, geojsonToLeaflet, geojsonMultiPolygonToLeaflet, geojsonLineToLeaflet, getVesselColor, getVesselStateKey, type STSContactAnalysis } from "./map/utils";
import { STSLayer } from "./map/STSLayer";
import { SatelliteLayer } from "./map/SatelliteLayer";
import { DestinationRouteLayer } from "./map/DestinationRouteLayer";
import { MeasureLayer, MeasureHUD, type MeasurePoint } from "./map/MeasureLayer";
import { SpoofingLayer } from "./map/SpoofingLayer";
import { ReplayLayer, MapBoundsBridge, createReplayClockBridge, type MapBoundsAccessor } from "./map/ReplayLayer";
import { ReplayControls } from "./map/ReplayControls";
import {
  buildUtcStartIso,
  toUtcDateInputValue,
  toUtcTimeInputValue,
  type InterpolatedVesselState,
} from "./map/replayUtils";
import type {
  STSEvent,
  SatelliteDetection,
  SatelliteScene,
  VesselScheduleDetail,
  VesselReplayResponse,
  VesselReplayTrack,
  GNSSSpoofingEvent,
} from "@/lib/types";

interface TrailPoint {
  time: string;
  latitude: number;
  longitude: number;
  speed?: number | null;
}

function MapResizeHandler({ hasBottomPanel, dockSize }: { hasBottomPanel: boolean; dockSize: DockSize }) {
  const map = useMap();

  useEffect(() => {
    const id = setTimeout(() => {
      map.invalidateSize();
    }, 60);
    return () => clearTimeout(id);
  }, [map, hasBottomPanel, dockSize]);

  useEffect(() => {
    const container = map.getContainer();
    if (typeof ResizeObserver === "undefined") return;
    let rafId: number | null = null;
    const observer = new ResizeObserver(() => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        map.invalidateSize({ animate: false });
      });
    });
    observer.observe(container);
    return () => {
      observer.disconnect();
      if (rafId !== null) cancelAnimationFrame(rafId);
    };
  }, [map]);

  return null;
}

export default function MapView() {
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const vesselsRef = useRef<Map<number, any>>(new Map());
  const allVesselsRef = useRef<Map<number, Vessel>>(new Map());

  const [ports, setPorts] = useState<Port[]>([]);
  const [dynamicChokepoints, setDynamicChokepoints] = useState<Chokepoint[]>([]);
  const [selectedVessel, setSelectedVessel] = useState<Vessel | null>(null);
  const [selectedStsEvent, setSelectedStsEvent] = useState<STSEvent | null>(null);
  const [stsLoading, setStsLoading] = useState(false);
  const [activeDetail, setActiveDetail] = useState<"vessel" | "sts" | null>(null);
  const [showPorts, setShowPorts] = useState(true);
  const [showChokepoints, setShowChokepoints] = useState(true);
  const [showTrails, setShowTrails] = useState(true);
  const [showSatellite, setShowSatellite] = useState(true);
  const [satelliteScenes, setSatelliteScenes] = useState<SatelliteScene[]>([]);
  const [selectedSceneId, setSelectedSceneId] = useState<string>("");
  const [showSarOverlay, setShowSarOverlay] = useState<boolean>(true);
  const [sarOverlayOpacity, setSarOverlayOpacity] = useState<number>(0.78);
  const [sarImageryUnavailable, setSarImageryUnavailable] = useState<boolean>(false);
  const [sarImageryReason, setSarImageryReason] = useState<string | null>(null);
  const [satelliteDetections, setSatelliteDetections] = useState<SatelliteDetection[]>([]);
  const [satelliteDarkCount, setSatelliteDarkCount] = useState(0);
  const [trailHours, setTrailHours] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [searchResults, setSearchResults] = useState<Vessel[]>([]);
  const [vesselTrails, setVesselTrails] = useState<Record<number, TrailPoint[]>>({});
  const [vesselSchedules, setVesselSchedules] = useState<Record<number, VesselScheduleDetail>>({});
  const [loadingSchedule, setLoadingSchedule] = useState(false);
  const [showProjectedRoute, setShowProjectedRoute] = useState(true);
  const [stsEvents, setStsEvents] = useState<STSEvent[]>([]);
  const [stsHighlightedMmsis, setStsHighlightedMmsis] = useState<number[] | null>(null);
  const [stsContactAnalysis, setStsContactAnalysis] = useState<STSContactAnalysis | null>(null);
  const [loadingTrail, setLoadingTrail] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [measureEnabled, setMeasureEnabled] = useState(false);
  const [measurePoints, setMeasurePoints] = useState<MeasurePoint[]>([]);
  const measurePointCounterRef = useRef(0);
  const [mobileLegendOpen, setMobileLegendOpen] = useState(false);
  const [dockSize, setDockSize] = useState<DockSize>("compact");
  const { isOpen: mobileNavOpen, toggle: toggleMobileNav } = useMobileNav();

  // Area Vessel Movement Replay state
  const [replayMode, setReplayMode] = useState(false);
  const [replayStartDate, setReplayStartDate] = useState(() => {
    const d = new Date(Date.now() - 24 * 3600 * 1000);
    return toUtcDateInputValue(d);
  });
  const [replayStartTime, setReplayStartTime] = useState(() => {
    const d = new Date(Date.now() - 24 * 3600 * 1000);
    d.setUTCMinutes(0, 0, 0);
    return toUtcTimeInputValue(d);
  });
  const [replayHours, setReplayHours] = useState(24);
  const [replayData, setReplayData] = useState<VesselReplayResponse | null>(null);
  const [replayLoading, setReplayLoading] = useState(false);
  const [replayError, setReplayError] = useState<string | null>(null);
  const [replayPlaying, setReplayPlaying] = useState(false);
  const [replaySpeedSecPerSec, setReplaySpeedSecPerSec] = useState(3600); // 1h/s
  const [replayLoop, setReplayLoop] = useState(true);
  const [replayShowTails, setReplayShowTails] = useState(true);
  const [replayHideSpoofed, setReplayHideSpoofed] = useState(false);

  // Regional GNSS Spoofing / EW overlay state
  const [showSpoofing, setShowSpoofing] = useState(true);
  const [spoofingEvents, setSpoofingEvents] = useState<GNSSSpoofingEvent[]>([]);

  const replayClockRef = useRef(createReplayClockBridge());
  const mapBoundsRef = useRef<MapBoundsAccessor | null>(null);
  const replayAbortRef = useRef<AbortController | null>(null);
  const replayModeRef = useRef(replayMode);
  useEffect(() => {
    replayModeRef.current = replayMode;
  }, [replayMode]);

  const cycleDockSize = useCallback(() => {
    setDockSize((prev) =>
      prev === "compact" ? "expanded" : prev === "expanded" ? "peek" : "compact"
    );
  }, []);
  
  const API = getApiUrl();
  const WS_API = getWsUrl();

  const selectedVesselRef = useRef(selectedVessel);
  const stsHighlightedMmsisRef = useRef(stsHighlightedMmsis);
  useEffect(() => {
    stsHighlightedMmsisRef.current = stsHighlightedMmsis;
  }, [stsHighlightedMmsis]);
  useEffect(() => {
    selectedVesselRef.current = selectedVessel;
    if (selectedVessel) allVesselsRef.current.set(selectedVessel.mmsi, selectedVessel);
  }, [selectedVessel]);

  useEffect(() => {
    vessels.forEach(v => allVesselsRef.current.set(v.mmsi, v));
  }, [vessels]);

  const scheduleAbortRef = useRef<AbortController | null>(null);
  const trailAbortRef = useRef<AbortController | null>(null);

  const fetchSchedule = useCallback(async (vessel: Vessel) => {
    scheduleAbortRef.current?.abort();
    const controller = new AbortController();
    scheduleAbortRef.current = controller;
    setLoadingSchedule(true);
    try {
      const res = await fetch(`${API}/api/vessels/${vessel.mmsi}/schedule`, {
        signal: controller.signal,
      });
      if (res.ok && !controller.signal.aborted) {
        const data: VesselScheduleDetail = await res.json();
        if (!controller.signal.aborted) {
          setVesselSchedules((prev) => ({ ...prev, [vessel.mmsi]: data }));
        }
      }
    } catch (_) {
      // Ignore abort / network errors
    } finally {
      if (scheduleAbortRef.current === controller) {
        setLoadingSchedule(false);
      }
    }
  }, [API]);

  const fetchTrail = useCallback(async (vessel: Vessel, h?: number) => {
    trailAbortRef.current?.abort();
    const controller = new AbortController();
    trailAbortRef.current = controller;
    setLoadingTrail(true);
    try {
      const hours = h !== undefined ? h : trailHours;
      const res = await fetch(`${API}/api/vessels/${vessel.mmsi}/trail?hours=${hours}`, {
        signal: controller.signal,
      });
      if (res.ok && !controller.signal.aborted) {
        const data = await res.json();
        if (!controller.signal.aborted) {
          const pts: TrailPoint[] = (data.positions || []).map((p: any) => ({
            time: p.time,
            latitude: p.latitude,
            longitude: p.longitude,
            speed: p.speed,
          }));
          setVesselTrails((prev) => ({ ...prev, [vessel.mmsi]: pts }));
        }
      }
    } catch (_) {
      // Ignore abort / network errors
    } finally {
      if (trailAbortRef.current === controller) {
        setLoadingTrail(false);
      }
    }
  }, [API, trailHours]);

  // Support deep-linking from /analytics via ?mmsi=<MMSI>
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const mmsiParam = params.get("mmsi");
    if (!mmsiParam) return;
    const mmsiNum = Number(mmsiParam);
    if (!Number.isFinite(mmsiNum) || mmsiNum <= 0) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`${API}/api/vessels/${mmsiNum}`);
        if (!res.ok || cancelled) return;
        const v: Vessel = await res.json();
        if (cancelled) return;
        setVessels((prev) => (prev.find((e) => e.mmsi === v.mmsi) ? prev : [...prev, v]));
        setSelectedVessel(v);
        setActiveDetail("vessel");
        fetchTrail(v, trailHours);
        fetchSchedule(v);
      } catch (_) {}
    })();
    return () => {
      cancelled = true;
    };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [API]);

  const mergeVessels = useCallback((incoming: Vessel[]) => {
    setVessels((prev) => {
      const map = new Map(prev.map((v) => [v.mmsi, v]));
      for (const v of incoming) {
        const existing = map.get(v.mmsi);
        if (!existing || new Date(v.last_seen || "") >= new Date(existing.last_seen || "")) {
          map.set(v.mmsi, v);
        }
      }
      return Array.from(map.values());
    });
  }, []);

  useEffect(() => {
    fetch(`${API}/api/ports?limit=500`).then((r) => r.json()).catch(() => null).then((data) => {
      if (data?.ports?.length > 0) setPorts(data.ports);
    });
  }, [API]);

  useEffect(() => {
    fetch(`${API}/api/chokepoints?hours=24`)
      .then(r => r.json())
      .then(data => { if (Array.isArray(data)) setDynamicChokepoints(data); })
      .catch(() => {});
  }, [API]);

  useEffect(() => {
    fetch(`${API}/api/alerts/sts-events?status=detected,ongoing,confirmed`)
      .then(r => r.json())
      .then(data => { if (data?.length > 0) setStsEvents(data); })
      .catch(() => {});
  }, [API]);

  useEffect(() => {
    fetch(`${API}/api/alerts/spoofing-events?hours=168`)
      .then((r) => (r.ok ? r.json() : null))
      .then((data) => {
        if (Array.isArray(data?.events)) setSpoofingEvents(data.events);
      })
      .catch(() => {});
  }, [API]);

  useEffect(() => {
    if (!showSatellite) return;
    let cancelled = false;

    const loadSatelliteScenes = async () => {
      try {
        const res = await fetch(`${API}/api/satellite/scenes?status=processed&limit=20`);
        if (!res.ok || cancelled) return;
        const data = await res.json();
        if (cancelled || !Array.isArray(data)) return;
        const scenes: SatelliteScene[] = data;
        setSatelliteScenes(scenes);
        if (scenes.length > 0) {
          setSelectedSceneId((prev) => {
            if (prev) return prev;
            const preferred = scenes.find((s) => s.detections_count > 0) || scenes[0];
            return preferred.scene_id;
          });
        }
      } catch (_) {}
    };

    loadSatelliteScenes();
    return () => {
      cancelled = true;
    };
  }, [API, showSatellite]);

  useEffect(() => {
    if (!showSatellite) return;
    let cancelled = false;

    const checkImageryStatus = async () => {
      try {
        const res = await fetch(`${API}/api/satellite/summary?hours=336`);
        if (!res.ok || cancelled) return;
        const payload = await res.json();
        if (cancelled || typeof payload?.imagery_available !== "boolean") return;
        setSarImageryUnavailable(!payload.imagery_available);
        setSarImageryReason(payload.imagery_unavailable_reason ?? null);
      } catch (_) {}
    };

    checkImageryStatus();
    if (!sarImageryUnavailable) return () => { cancelled = true; };

    const intervalId = setInterval(checkImageryStatus, 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [API, showSatellite, sarImageryUnavailable]);

  const handleSarImageryError = useCallback(() => {
    setSarImageryUnavailable(true);
    setSarImageryReason((prev) => prev ?? "upstream_unavailable");
  }, []);

  useEffect(() => {
    if (!showSatellite) return;
    let cancelled = false;

    const loadSatelliteDetections = async () => {
      try {
        const url =
          selectedSceneId && selectedSceneId !== "all"
            ? `${API}/api/satellite/detections?scene_id=${encodeURIComponent(selectedSceneId)}&limit=500`
            : `${API}/api/satellite/detections?hours=336&limit=500`;
        const res = await fetch(url);
        if (!res.ok || cancelled) return;
        const payload = await res.json();
        if (cancelled || !Array.isArray(payload?.detections)) return;
        const detections: SatelliteDetection[] = payload.detections;
        setSatelliteDetections(detections);
        setSatelliteDarkCount(detections.filter((d) => d.is_dark).length);
      } catch (_) {}
    };

    loadSatelliteDetections();
    const intervalId = setInterval(loadSatelliteDetections, 15 * 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [API, showSatellite, selectedSceneId]);

  useEffect(() => {
    const ws = new WebSocket(WS_API + "/api/ws/vessels");
    ws.onmessage = (event) => {
      if (replayModeRef.current) return;
      try {
        const data = JSON.parse(event.data);
        if (data.type === "POSITION_UPDATE") {
          const markersMap: Map<number, L.CircleMarker> | undefined = (window as any).__vesselMarkersMap;
          if (markersMap) {
            const marker = markersMap.get(data.mmsi);
            if (marker) {
              marker.setLatLng([data.lat, data.lon]);
              const existing = allVesselsRef.current.get(data.mmsi);
              if (existing) {
                const clearedState = existing.operational_state === "dark" ? null : existing.operational_state;
                const updated = { ...existing, operational_state: clearedState, last_seen: data.timestamp, last_speed: data.speed, last_lat: data.lat, last_lon: data.lon, last_course: data.course, last_source: data.source ?? existing.last_source };
                allVesselsRef.current.set(data.mmsi, updated);
                const color = getVesselColor(updated);
                const isSelected = selectedVesselRef.current?.mmsi === data.mmsi;
                const activeHighlight = stsHighlightedMmsisRef.current;
                if (activeHighlight && activeHighlight.length > 0) {
                  const hIdx = activeHighlight.indexOf(data.mmsi);
                  if (hIdx !== -1 || isSelected) {
                    const fill = hIdx !== -1 ? (hIdx === 0 ? "#3b82f6" : "#10b981") : color;
                    marker.setStyle({ color: "#ffffff", fillColor: fill, opacity: 1, fillOpacity: 1, weight: 4 });
                    marker.setRadius(11);
                    marker.bringToFront();
                  } else {
                    marker.setStyle({ color: "#475569", fillColor: "#334155", opacity: 0.25, fillOpacity: 0.15, weight: 1 });
                    marker.setRadius(4);
                  }
                } else {
                  marker.setStyle({ color: isSelected ? "#ffffff" : color, fillColor: color, opacity: 1, fillOpacity: 0.9, weight: isSelected ? 3 : 2 });
                  marker.setRadius(isSelected ? 10 : 7);
                }
              }
            }
          }
          vesselsRef.current.set(data.mmsi, data);
          setSelectedVessel(prev => (prev && prev.mmsi === data.mmsi) ? { ...prev, operational_state: prev.operational_state === "dark" ? null : prev.operational_state, last_lat: data.lat, last_lon: data.lon, last_speed: data.speed, last_course: data.course, last_seen: data.timestamp, last_source: data.source ?? prev.last_source } : prev);
          if (data.update_ui_trail && selectedVesselRef.current?.mmsi === data.mmsi) {
            setVesselTrails(prev => ({
              ...prev,
              [data.mmsi]: [...(prev[data.mmsi] || []), { time: data.timestamp, latitude: data.lat, longitude: data.lon, speed: data.speed }]
            }));
          }
        }
      } catch (_) {}
    };
    return () => ws.close();
  }, [WS_API]);

  const replayStartSec = useMemo(
    () => (replayData ? Math.floor(Date.parse(replayData.start_time) / 1000) : 0),
    [replayData]
  );
  const replayEndSec = useMemo(
    () => (replayData ? Math.floor(Date.parse(replayData.end_time) / 1000) : 0),
    [replayData]
  );

  const loadReplayForViewport = useCallback(
    async (overrides?: {
      startDate?: string;
      startTime?: string;
      hours?: number;
      hideSpoofed?: boolean;
    }) => {
      const bounds = mapBoundsRef.current?.getBounds();
      if (!bounds) {
        setReplayError("Map viewport is not ready yet. Please try again.");
        return;
      }
      const effDate = overrides?.startDate ?? replayStartDate;
      const effTime = overrides?.startTime ?? replayStartTime;
      const effHours = overrides?.hours ?? replayHours;
      const effHideSpoofed = overrides?.hideSpoofed ?? replayHideSpoofed;

      const startIso = buildUtcStartIso(effDate, effTime);
      if (!startIso) {
        setReplayError("Please enter a valid UTC start date and time.");
        return;
      }

      replayAbortRef.current?.abort();
      const controller = new AbortController();
      replayAbortRef.current = controller;

      setReplayLoading(true);
      setReplayError(null);
      setReplayPlaying(false);

      try {
        const params = new URLSearchParams({
          lat_min: String(bounds.lat_min),
          lon_min: String(bounds.lon_min),
          lat_max: String(bounds.lat_max),
          lon_max: String(bounds.lon_max),
          start_time: startIso,
          hours: String(Math.max(1, Math.min(168, effHours))),
          max_vessels: "250",
          hide_spoofed: effHideSpoofed ? "true" : "false",
        });
        const res = await fetch(`${API}/api/vessels/replay?${params}`, {
          signal: controller.signal,
        });
        if (controller.signal.aborted) return;
        if (!res.ok) {
          let msg = `Failed to load replay (HTTP ${res.status})`;
          try {
            const errBody = await res.json();
            if (typeof errBody?.detail === "string") msg = errBody.detail;
          } catch (_) {}
          setReplayError(msg);
          return;
        }
        const data: VesselReplayResponse = await res.json();
        if (controller.signal.aborted) return;
        const startEpoch = Math.floor(Date.parse(data.start_time) / 1000);
        replayClockRef.current.currentSec = startEpoch;
        setReplayData(data);
        setReplayPlaying(data.vessel_count > 0);
      } catch (err: any) {
        if (err?.name !== "AbortError") {
          setReplayError("Network error while loading vessel replay tracks.");
        }
      } finally {
        if (replayAbortRef.current === controller) {
          setReplayLoading(false);
        }
      }
    },
    [API, replayStartDate, replayStartTime, replayHours, replayHideSpoofed]
  );

  const pendingReplayLaunchRef = useRef<{
    startDate: string;
    startTime: string;
    hours: number;
  } | null>(null);

  const handleToggleReplayMode = useCallback(
    (enabled: boolean) => {
      if (enabled) {
        setReplayMode(true);
        setMeasureEnabled(false);
        setSelectedStsEvent(null);
        setStsHighlightedMmsis(null);
        setReplayError(null);
      } else {
        replayAbortRef.current?.abort();
        pendingReplayLaunchRef.current = null;
        setReplayPlaying(false);
        setReplayMode(false);
        setReplayData(null);
        setReplayError(null);
        replayClockRef.current.currentSec = 0;
        replayClockRef.current.activeCount = 0;
      }
    },
    []
  );

  const handleToggleHideSpoofed = useCallback(() => {
    setReplayHideSpoofed((prev) => {
      const next = !prev;
      if (replayModeRef.current) {
        loadReplayForViewport({ hideSpoofed: next });
      }
      return next;
    });
  }, [loadReplayForViewport]);

  const launchReplayAt = useCallback(
    (lat: number, lon: number, startDateObj: Date, durationHours: number) => {
      const clampedHours = Math.max(1, Math.min(168, Math.round(durationHours)));
      const dStr = toUtcDateInputValue(startDateObj);
      const tStr = toUtcTimeInputValue(startDateObj);
      setReplayStartDate(dStr);
      setReplayStartTime(tStr);
      setReplayHours(clampedHours);
      setMeasureEnabled(false);
      setSelectedStsEvent(null);
      setStsHighlightedMmsis(null);
      setReplayError(null);
      mapBoundsRef.current?.setView(lat, lon, 8);
      if (replayModeRef.current) {
        loadReplayForViewport({ startDate: dStr, startTime: tStr, hours: clampedHours });
      } else {
        pendingReplayLaunchRef.current = { startDate: dStr, startTime: tStr, hours: clampedHours };
        setReplayMode(true);
      }
    },
    [loadReplayForViewport]
  );

  const handleReplaySpoofingEvent = useCallback(
    (ev: GNSSSpoofingEvent) => {
      const startMs = Date.parse(ev.started_at);
      const endMs = ev.ended_at ? Date.parse(ev.ended_at) : Date.now();
      const paddedStart = new Date((Number.isFinite(startMs) ? startMs : Date.now() - 6 * 3600_000) - 3600_000);
      const spanHours = Number.isFinite(startMs) && Number.isFinite(endMs)
        ? Math.ceil((endMs - startMs) / 3600_000) + 2
        : 6;
      launchReplayAt(ev.center_lat, ev.center_lon, paddedStart, Math.max(6, spanHours));
    },
    [launchReplayAt]
  );

  // Support deep-linking from Alerts page via ?replay_lat=...&replay_lon=...&replay_start=...&replay_hours=...
  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const latStr = params.get("replay_lat");
    const lonStr = params.get("replay_lon");
    const startStr = params.get("replay_start");
    const hoursStr = params.get("replay_hours");
    if (!latStr || !lonStr) return;
    const lat = Number(latStr);
    const lon = Number(lonStr);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;
    const parsedStart = startStr ? new Date(startStr) : new Date(Date.now() - 12 * 3600_000);
    const startObj = Number.isNaN(parsedStart.getTime()) ? new Date(Date.now() - 12 * 3600_000) : parsedStart;
    const hrs = hoursStr && Number.isFinite(Number(hoursStr)) ? Number(hoursStr) : 12;
    const timer = setTimeout(() => {
      launchReplayAt(lat, lon, startObj, hrs);
    }, 150);
    return () => clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Auto-load current viewport once when entering Replay Mode
  useEffect(() => {
    if (!replayMode) return;
    const pending = pendingReplayLaunchRef.current;
    pendingReplayLaunchRef.current = null;
    if (pending) {
      loadReplayForViewport(pending);
    } else {
      loadReplayForViewport();
    }
    // Only auto-trigger when toggling into replay mode; subsequent edits use the Load/Refresh button
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [replayMode]);

  const handleReplayPlaybackEnd = useCallback(() => {
    setReplayPlaying(false);
  }, []);

  const handleAddMeasurePoint = useCallback((lat: number, lng: number) => {
    measurePointCounterRef.current += 1;
    const id = `mp-${measurePointCounterRef.current}`;
    setMeasurePoints((prev) => [...prev, { id, lat, lng }]);
  }, []);

  const handleUndoMeasurePoint = useCallback(() => {
    setMeasurePoints((prev) => prev.slice(0, -1));
  }, []);

  const handleClearMeasurePoints = useCallback(() => {
    setMeasurePoints([]);
  }, []);

  const handleVesselClick = useCallback((v: Vessel) => {
    if (measureEnabled && v.last_lat != null && v.last_lon != null) {
      handleAddMeasurePoint(v.last_lat, v.last_lon);
      return;
    }
    setSelectedStsEvent(null);
    setStsHighlightedMmsis(null);
    setSelectedVessel(v);
    setActiveDetail("vessel");
    setDockSize("compact");
    setMobileLegendOpen(false);
    fetchTrail(v, trailHours);
    fetchSchedule(v);
  }, [fetchTrail, fetchSchedule, trailHours, measureEnabled, handleAddMeasurePoint]);

  const handleSelectReplayVessel = useCallback(
    async (track: VesselReplayTrack, state: InterpolatedVesselState, atSec: number) => {
      const cached = allVesselsRef.current.get(track.mmsi);
      if (cached) {
        handleVesselClick(cached);
        return;
      }
      const fallbackVessel: Vessel = {
        mmsi: track.mmsi,
        name: track.name,
        imo: null,
        ship_type: track.ship_type,
        flag: track.flag,
        callsign: null,
        length: null,
        beam: null,
        draft: null,
        dwt: track.dwt,
        destination: null,
        eta: null,
        last_seen: new Date(atSec * 1000).toISOString(),
        last_lat: state.lat,
        last_lon: state.lon,
        last_speed: state.speed,
        last_course: state.course,
        operational_state: track.operational_state,
        is_sanctioned: track.is_sanctioned,
      };
      handleVesselClick(fallbackVessel);
      try {
        const res = await fetch(`${API}/api/vessels/${track.mmsi}`);
        if (res.ok) {
          const full: Vessel = await res.json();
          allVesselsRef.current.set(full.mmsi, full);
          setSelectedVessel((prev) => (prev && prev.mmsi === full.mmsi ? full : prev));
        }
      } catch (_) {}
    },
    [API, handleVesselClick]
  );

  const handleSelectSts = useCallback((event: STSEvent | null) => {
    setSelectedStsEvent(event);
    if (event) {
      setSelectedVessel(null);
      setActiveDetail("sts");
      setDockSize("compact");
      setMobileLegendOpen(false);
    }
  }, []);

  useEffect(() => {
    const trimmed = searchQuery.trim();
    if (!trimmed) { setSearchResults([]); setIsSearching(false); return; }
    setIsSearching(true);
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`${API}/api/vessels?limit=10&seen_within_hours=0&search=${encodeURIComponent(trimmed)}`);
        const data = await res.json();
        if (data?.vessels) setSearchResults(data.vessels);
      } catch (_) {} finally { setIsSearching(false); }
    }, 300);
    return () => clearTimeout(timer);
  }, [searchQuery, API]);

  const currentTrail = selectedVessel ? (vesselTrails[selectedVessel.mmsi] || []) : [];
  const validTrailPoints = useMemo(() => {
    const pts = currentTrail.filter(p => p.latitude != null && p.longitude != null);
    if (selectedVessel?.last_lat != null && selectedVessel?.last_lon != null && pts.length > 0) {
      const last = pts[pts.length - 1];
      if (last.latitude !== selectedVessel.last_lat || last.longitude !== selectedVessel.last_lon) {
        return [
          ...pts,
          {
            time: selectedVessel.last_seen || new Date().toISOString(),
            latitude: selectedVessel.last_lat,
            longitude: selectedVessel.last_lon,
            speed: selectedVessel.last_speed,
          },
        ];
      }
    }
    return pts;
  }, [currentTrail, selectedVessel?.last_lat, selectedVessel?.last_lon, selectedVessel?.last_seen, selectedVessel?.last_speed]);
  const trailLatLngs: [number, number][] = useMemo(
    () => validTrailPoints.map(p => [p.latitude, p.longitude]),
    [validTrailPoints]
  );

  const vesselStateCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const v of vessels) {
      const key = getVesselStateKey(v);
      counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }, [vessels]);

  const satelliteMatchedCount = useMemo(
    () => Math.max(satelliteDetections.length - satelliteDarkCount, 0),
    [satelliteDetections.length, satelliteDarkCount]
  );

  const sarOverlayUrl =
    showSatellite && showSarOverlay && selectedSceneId && selectedSceneId !== "all"
      ? `${API}/api/satellite/overlay?scene_id=${encodeURIComponent(selectedSceneId)}`
      : null;

  const sarTileUrl =
    showSatellite && showSarOverlay && selectedSceneId && selectedSceneId !== "all"
      ? `${API}/api/satellite/tile/{z}/{x}/{y}.png?scene_id=${encodeURIComponent(selectedSceneId)}`
      : null;

  const totalVessels = useMemo(
    () => Object.values(vesselStateCounts).reduce((a, b) => a + b, 0),
    [vesselStateCounts]
  );

  const showVesselDock = activeDetail === "vessel" && selectedVessel !== null;
  const showStsDock = !showVesselDock && selectedStsEvent !== null;
  const hasBottomPanel = showVesselDock || showStsDock;

  return (
    <div className="map-view-root">
      <div className="map-stage">
        <div className="map-top-chrome">
          <div className="map-top-row">
            <button
              type="button"
              className="mobile-menu-btn"
              onClick={toggleMobileNav}
              aria-label="Open navigation menu"
              aria-expanded={mobileNavOpen}
              data-testid="mobile-nav-toggle"
            >
              <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden="true">
                <line x1="3" y1="6" x2="21" y2="6" />
                <line x1="3" y1="12" x2="21" y2="12" />
                <line x1="3" y1="18" x2="21" y2="18" />
              </svg>
            </button>

            <SearchBar
              searchQuery={searchQuery}
              setSearchQuery={setSearchQuery}
              searchResults={searchResults}
              isSearching={isSearching}
              onSelectVessel={(v) => {
                setSelectedStsEvent(null);
                setStsHighlightedMmsis(null);
                setSelectedVessel(v);
                setActiveDetail("vessel");
                setDockSize("compact");
                setMobileLegendOpen(false);
                setVessels(prev => prev.find(e => e.mmsi === v.mmsi) ? prev : [...prev, v]);
                fetchTrail(v, trailHours);
                fetchSchedule(v);
                setSearchQuery("");
              }}
            />

            <button
              type="button"
              className={`mobile-legend-btn${mobileLegendOpen ? " active" : ""}`}
              onClick={() => setMobileLegendOpen((v) => !v)}
              aria-expanded={mobileLegendOpen}
              aria-label="Toggle map legend"
              title="Toggle map legend"
              data-testid="mobile-legend-btn"
            >
              <span className="legend-dot" style={{ background: "#10b981", width: 8, height: 8 }} />
              <span>{totalVessels > 0 ? totalVessels : "Legend"}</span>
            </button>
          </div>

          <MapLayerControls
            showPorts={showPorts}
            setShowPorts={setShowPorts}
            showChokepoints={showChokepoints}
            setShowChokepoints={setShowChokepoints}
            showTrails={showTrails}
            setShowTrails={setShowTrails}
            showSatellite={showSatellite}
            setShowSatellite={setShowSatellite}
            satelliteCount={satelliteDetections.length}
            satelliteDarkCount={satelliteDarkCount}
            measureEnabled={measureEnabled}
            setMeasureEnabled={setMeasureEnabled}
            measurePointsCount={measurePoints.length}
            replayMode={replayMode}
            setReplayMode={handleToggleReplayMode}
            showSpoofing={showSpoofing}
            setShowSpoofing={setShowSpoofing}
            spoofingCount={spoofingEvents.length}
          />
        </div>

        <div className="map-container" style={{ flex: 1, minHeight: 0, height: "auto" }}>
          <MapContainer center={[25, 45]} zoom={3} style={{ width: "100%", height: "100%" }} zoomControl={false}>
            <MapResizeHandler hasBottomPanel={hasBottomPanel} dockSize={dockSize} />
            <MapBoundsBridge accessorRef={mapBoundsRef} />
            <NavigationControls />
            <KeyboardNavigation />
            {!replayMode && (
              <MapUpdater selectedVessel={selectedVessel} trailLatLngs={trailLatLngs} trailHours={trailHours} loadingTrail={loadingTrail} />
            )}
            {!replayMode && <ViewportFetcher apiBase={API} onVesselsLoaded={mergeVessels} />}
            <TileLayer
              attribution="Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ"
              url="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}"
              maxNativeZoom={16}
              maxZoom={19}
            />
            <TileLayer
              url="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}"
              maxNativeZoom={16}
              maxZoom={19}
            />

            {showChokepoints && dynamicChokepoints.map((cp) => {
              const pos = geojsonToLeaflet(cp.boundary_geojson);
              const gatePos = geojsonLineToLeaflet(cp.gate_line_geojson);
              if (pos.length === 0 && gatePos.length === 0) return null;
              return (
                <React.Fragment key={`cp-${cp.id}`}>
                  {pos.length > 0 && (
                    <Polygon positions={pos} interactive={false} pathOptions={{ color: getCongestionColor(cp.congestion_status), weight: 2, fillOpacity: 0.15, dashArray: "5 5" }}>
                      <Tooltip permanent direction="center" className="chokepoint-tooltip">
                        <div style={{ textAlign: "center", fontSize: 11 }}>
                          <strong>{cp.name}</strong><br />
                          <span style={{ color: getCongestionColor(cp.congestion_status) }}>{`${cp.current_vessel_count || 0} vessels / 24h`}</span>
                        </div>
                      </Tooltip>
                    </Polygon>
                  )}
                  {gatePos.length >= 2 && (
                    <Polyline
                      positions={gatePos}
                      pathOptions={{ color: "#facc15", weight: 2.5, opacity: 0.9, dashArray: "8 6" }}
                    >
                      <Tooltip sticky>
                        <div style={{ fontSize: 11 }}>
                          <strong>{cp.name}</strong> — Gate Line
                        </div>
                      </Tooltip>
                    </Polyline>
                  )}
                </React.Fragment>
              );
            })}

            {[
              { name: "Strait of Hormuz",          bounds: [[27.5, 54.0], [22.0, 60.5]] },
              { name: "Strait of Malacca",         bounds: [[7.0, 98.0], [0.5, 105.5]] },
              { name: "Suez Canal",                bounds: [[32.0, 31.5], [27.0, 34.0]] },
              { name: "Bab el-Mandeb",             bounds: [[14.0, 41.0], [10.5, 46.5]] },
              { name: "Turkish Straits (Bosporus)",bounds: [[42.0, 27.5], [40.0, 30.5]] },
              { name: "Danish Straits",            bounds: [[57.5, 9.5], [54.0, 14.5]] },
              { name: "Cape of Good Hope",         bounds: [[-32.0, 16.5], [-37.0, 21.5]] },
              { name: "Panama Canal",              bounds: [[10.5, -80.5], [7.5, -77.5]] },
            ].map((zone) => (
              <Rectangle key={zone.name} bounds={zone.bounds as any} interactive={false} pathOptions={{ color: "#06b6d4", weight: 2, dashArray: "6 4", fillColor: "#06b6d4", fillOpacity: 0.08 }} />
            ))}

            {[
              { name: "West India & Sri Lanka",    bounds: [[23.5, 66.0], [5.0, 82.0]] },
              { name: "Eastern Med & Aegean",      bounds: [[38.0, 22.0], [30.5, 36.5]] },
              { name: "Strait of Gibraltar",       bounds: [[38.5, -9.0], [34.5, 3.0]] },
              { name: "English Channel & ARA",     bounds: [[54.0, -5.5], [49.0, 6.5]] },
              { name: "East / South China Sea",    bounds: [[33.0, 113.0], [21.0, 125.0]] },
              { name: "US Gulf Coast",             bounds: [[30.5, -98.0], [25.0, -87.0]] },
            ].map((zone) => (
              <Rectangle key={`corridor-${zone.name}`} bounds={zone.bounds as any} interactive={false} pathOptions={{ color: "#6366f1", weight: 1.5, dashArray: "4 6", fillColor: "#6366f1", fillOpacity: 0.04 }} />
            ))}

            <Pane name="portZonesPane" style={{ zIndex: 350, pointerEvents: "none" }}>
              {showPorts && ports.map((port) => {
                const berthPolys = geojsonMultiPolygonToLeaflet(port.berth_boundary_geojson);
                const anchoragePolys = geojsonMultiPolygonToLeaflet(port.anchorage_boundary_geojson);
                if (berthPolys.length === 0 && anchoragePolys.length === 0) return null;
                return (
                  <React.Fragment key={`port-zones-${port.id}`}>
                    {anchoragePolys.map((positions, idx) => (
                      <Polygon
                        key={`port-anch-${port.id}-${idx}`}
                        positions={positions}
                        interactive={false}
                        pathOptions={{
                          color: "#f97316",
                          weight: 1.5,
                          dashArray: "5 4",
                          fillColor: "#f97316",
                          fillOpacity: 0.08,
                        }}
                      />
                    ))}
                    {berthPolys.map((positions, idx) => (
                      <Polygon
                        key={`port-berth-${port.id}-${idx}`}
                        positions={positions}
                        interactive={false}
                        pathOptions={{
                          color: "#38bdf8",
                          weight: 1.5,
                          fillColor: "#38bdf8",
                          fillOpacity: 0.14,
                        }}
                      />
                    ))}
                  </React.Fragment>
                );
              })}
            </Pane>

            {showPorts && ports.map((port) => {
              const berthPolys = geojsonMultiPolygonToLeaflet(port.berth_boundary_geojson);
              const anchPolys = geojsonMultiPolygonToLeaflet(port.anchorage_boundary_geojson);
              const hasZones = berthPolys.length > 0 || anchPolys.length > 0;
              const inside = port.live_berthed_count ?? 0;
              const waiting = port.live_waiting_count ?? 0;
              const cap = port.max_parallel_berths ?? null;
              const avg = port.avg_berthed_count ?? null;
              const util = port.berth_utilization_pct ?? null;
              const usage = port.usage_level ?? null;

              const usageColor =
                usage === "full"
                  ? "#ef4444"
                  : usage === "high"
                  ? "#f59e0b"
                  : usage === "normal"
                  ? "#38bdf8"
                  : "#94a3b8";
              const usageLabel =
                usage === "full"
                  ? "Full"
                  : usage === "high"
                  ? "High"
                  : usage === "normal"
                  ? "Normal"
                  : "Low";

              // Place the berth counter pill cleanly on the top edge of the blue berth square
              let badgePos: [number, number] = [port.latitude, port.longitude];
              if (berthPolys.length > 0) {
                let maxLat = -90;
                let minLon = 180;
                let maxLon = -180;
                for (const ring of berthPolys) {
                  for (const [lat, lon] of ring) {
                    if (lat > maxLat) maxLat = lat;
                    if (lon < minLon) minLon = lon;
                    if (lon > maxLon) maxLon = lon;
                  }
                }
                if (maxLat > -90 && minLon < 180) {
                  badgePos = [maxLat, (minLon + maxLon) / 2];
                }
              }

              const showCounterBadge = berthPolys.length > 0 || inside > 0;
              const countText = cap ? `${inside}/${cap}` : `${inside}`;
              const avgText = avg != null ? ` · avg ${avg.toFixed(1)}` : "";
              const badgeIcon = showCounterBadge
                ? L.divIcon({
                    className: "port-berth-counter-icon",
                    iconSize: [0, 0],
                    iconAnchor: [0, 18],
                    html: `<div style="display:inline-flex;align-items:center;gap:4px;transform:translate(-50%,0);white-space:nowrap;padding:2px 6px;border-radius:999px;background:rgba(15,23,42,0.88);border:1px solid ${usageColor};color:#f8fafc;font-size:10px;font-weight:700;font-family:Inter,system-ui,sans-serif;box-shadow:0 2px 6px rgba(0,0,0,0.45);cursor:pointer;line-height:1.2;"><span style="width:6px;height:6px;border-radius:50%;background:${usageColor};display:inline-block;flex-shrink:0;"></span><span>${countText}</span><span style="color:#94a3b8;font-weight:500;">${avgText}</span></div>`,
                  })
                : null;

              const popupBody = (
                <div style={{ color: "#111", minWidth: 190, fontSize: 12 }}>
                  <strong>⚓ {port.name}</strong>
                  <div style={{ fontSize: 11.5, color: "#475569" }}>
                    {port.country} · {port.region}
                  </div>
                  <div
                    style={{
                      marginTop: 6,
                      padding: "5px 7px",
                      borderRadius: 6,
                      background: "#f8fafc",
                      border: "1px solid #e2e8f0",
                      display: "grid",
                      gap: 3,
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <span style={{ color: "#64748b" }}>Inside Berth:</span>
                      <strong style={{ color: "#0f172a" }}>
                        {cap ? `${inside} / ${cap}` : inside}
                        {util != null ? (
                          <span style={{ color: usageColor, marginLeft: 4 }}>
                            ({Math.round(util)}% · {usageLabel})
                          </span>
                        ) : null}
                      </strong>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <span style={{ color: "#64748b" }}>30d Avg Inside:</span>
                      <strong>{avg != null ? `${avg.toFixed(1)} vessels` : "—"}</strong>
                    </div>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
                      <span style={{ color: "#64748b" }}>Queue Waiting:</span>
                      <strong style={{ color: waiting > 0 ? "#d97706" : "#334155" }}>{waiting}</strong>
                    </div>
                  </div>
                  {hasZones && (
                    <div style={{ fontSize: 10, color: "#0284c7", marginTop: 4 }}>
                      Berth &amp; Anchorage zones mapped
                    </div>
                  )}
                  <div style={{ marginTop: 6 }}>
                    <a
                      href={`/ports?port_id=${port.id}`}
                      style={{ fontSize: 11, fontWeight: 600, color: "#0284c7", textDecoration: "underline" }}
                    >
                      View Port Stats →
                    </a>
                  </div>
                </div>
              );

              return (
                <React.Fragment key={`port-${port.id}`}>
                  <CircleMarker
                    center={[port.latitude, port.longitude]}
                    radius={5}
                    interactive={!measureEnabled}
                    pathOptions={{ color: "#3b82f6", fillColor: "#3b82f6", fillOpacity: 0.6, weight: 1 }}
                  >
                    <Popup>{popupBody}</Popup>
                  </CircleMarker>
                  {badgeIcon && (
                    <Marker
                      position={badgePos}
                      icon={badgeIcon}
                      interactive={!measureEnabled}
                      zIndexOffset={120}
                    >
                      <Popup>{popupBody}</Popup>
                    </Marker>
                  )}
                </React.Fragment>
              );
            })}

            {showTrails && selectedVessel && validTrailPoints.length > 0 && (
              <AnimatedTrail
                trailPoints={validTrailPoints}
                vesselMmsi={selectedVessel.mmsi}
                interactive={!measureEnabled}
              />
            )}
            {showProjectedRoute && selectedVessel && vesselSchedules[selectedVessel.mmsi] && (
              <DestinationRouteLayer
                key={`dest-route-${selectedVessel.mmsi}-${vesselSchedules[selectedVessel.mmsi].resolved_locode ?? ""}`}
                vessel={selectedVessel}
                schedule={vesselSchedules[selectedVessel.mmsi]}
              />
            )}
            <STSLayer
              events={stsEvents}
              selectedStsEvent={selectedStsEvent}
              onSelectSts={handleSelectSts}
              onLoadingChange={setStsLoading}
              onHighlightVessels={setStsHighlightedMmsis}
              onEnsureVessels={mergeVessels}
              onContactAnalysisChange={setStsContactAnalysis}
            />
            {showSatellite && (
              <SatelliteLayer
                detections={satelliteDetections}
                overlayUrl={sarImageryUnavailable ? null : sarOverlayUrl}
                tileUrl={sarImageryUnavailable ? null : sarTileUrl}
                overlayOpacity={sarOverlayOpacity}
                imageryUnavailable={sarImageryUnavailable}
                onImageryError={handleSarImageryError}
              />
            )}
            {showSpoofing && spoofingEvents.length > 0 && (
              <SpoofingLayer
                events={spoofingEvents}
                onReplayEvent={handleReplaySpoofingEvent}
              />
            )}
            {!replayMode && (
              <VesselLayer
                vessels={vessels}
                selectedVessel={selectedVessel}
                highlightedMmsis={stsHighlightedMmsis}
                handleVesselClick={handleVesselClick}
              />
            )}
            {replayMode && (
              <ReplayLayer
                replayData={replayData}
                clockBridge={replayClockRef.current}
                startSec={replayStartSec}
                endSec={replayEndSec}
                isPlaying={replayPlaying}
                speedSecPerSec={replaySpeedSecPerSec}
                loop={replayLoop}
                showWakeTails={replayShowTails}
                selectedMmsi={selectedVessel?.mmsi ?? null}
                onSelectVessel={handleSelectReplayVessel}
                onPlaybackEnd={handleReplayPlaybackEnd}
              />
            )}
            <MeasureLayer
              enabled={measureEnabled}
              points={measurePoints}
              onAddPoint={handleAddMeasurePoint}
            />
          </MapContainer>

          {showSatellite && satelliteScenes.length > 0 && !replayMode && (
            <SarPassBar
              scenes={satelliteScenes}
              selectedSceneId={selectedSceneId}
              onSelectScene={setSelectedSceneId}
              showOverlay={showSarOverlay}
              onToggleOverlay={() => setShowSarOverlay((v) => !v)}
              overlayOpacity={sarOverlayOpacity}
              onChangeOpacity={setSarOverlayOpacity}
              imageryUnavailable={sarImageryUnavailable}
              imageryUnavailableReason={sarImageryReason}
            />
          )}

          <MapLegend
            showChokepoints={showChokepoints}
            showSatellite={showSatellite}
            vesselStateCounts={vesselStateCounts}
            portsCount={ports.length}
            satelliteDarkCount={satelliteDarkCount}
            satelliteMatchedCount={satelliteMatchedCount}
            selectedVessel={selectedVessel}
            trailLatLngsCount={trailLatLngs.length}
            mobileOpen={mobileLegendOpen}
            onCloseMobile={() => setMobileLegendOpen(false)}
          />

          {replayMode ? (
            <ReplayControls
              startDate={replayStartDate}
              onChangeStartDate={setReplayStartDate}
              startTime={replayStartTime}
              onChangeStartTime={setReplayStartTime}
              hours={replayHours}
              onChangeHours={setReplayHours}
              loading={replayLoading}
              error={replayError}
              replayData={replayData}
              clockBridge={replayClockRef.current}
              startSec={replayStartSec}
              endSec={replayEndSec}
              isPlaying={replayPlaying}
              onTogglePlay={() => {
                if (!replayPlaying && replayClockRef.current.currentSec >= replayEndSec && replayStartSec > 0) {
                  replayClockRef.current.seekTo?.(replayStartSec);
                }
                setReplayPlaying((p) => !p);
              }}
              onRestart={() => {
                replayClockRef.current.seekTo?.(replayStartSec);
                setReplayPlaying(true);
              }}
              onSeek={(sec) => {
                replayClockRef.current.seekTo?.(sec);
              }}
              speedSecPerSec={replaySpeedSecPerSec}
              onChangeSpeed={setReplaySpeedSecPerSec}
              loop={replayLoop}
              onToggleLoop={() => setReplayLoop((l) => !l)}
              showWakeTails={replayShowTails}
              onToggleWakeTails={() => setReplayShowTails((t) => !t)}
              hideSpoofed={replayHideSpoofed}
              onToggleHideSpoofed={handleToggleHideSpoofed}
              onLoadViewport={() => loadReplayForViewport()}
              onClose={() => handleToggleReplayMode(false)}
            />
          ) : (
            <MeasureHUD
              enabled={measureEnabled}
              points={measurePoints}
              onToggleEnabled={() => setMeasureEnabled((v) => !v)}
              onUndo={handleUndoMeasurePoint}
              onClear={handleClearMeasurePoints}
            />
          )}
        </div>
      </div>

      {hasBottomPanel && (
        <div className={`bottom-detail-dock dock-size-${dockSize}`} data-testid="bottom-detail-dock">
          {showVesselDock && selectedVessel ? (
            <VesselDetailPanel
              selectedVessel={selectedVessel}
              selectedSchedule={vesselSchedules[selectedVessel.mmsi] || null}
              loadingSchedule={loadingSchedule}
              showProjectedRoute={showProjectedRoute}
              setShowProjectedRoute={setShowProjectedRoute}
              onClose={() => {
                setSelectedVessel(null);
                setActiveDetail(selectedStsEvent ? "sts" : null);
              }}
              trailHours={trailHours}
              setTrailHours={setTrailHours}
              loadingTrail={loadingTrail}
              trailPointsCount={trailLatLngs.length}
              onFetchTrail={fetchTrail}
              dockSize={dockSize}
              onCycleDockSize={cycleDockSize}
            />
          ) : showStsDock && selectedStsEvent ? (
            <STSDetailPanel
              event={selectedStsEvent}
              vesselA={vessels.find((v) => v.mmsi === selectedStsEvent.vessel_a_mmsi) ?? null}
              vesselB={vessels.find((v) => v.mmsi === selectedStsEvent.vessel_b_mmsi) ?? null}
              contactAnalysis={stsContactAnalysis}
              loading={stsLoading}
              onClose={() => {
                setSelectedStsEvent(null);
                setStsContactAnalysis(null);
                setActiveDetail(selectedVessel ? "vessel" : null);
              }}
              dockSize={dockSize}
              onCycleDockSize={cycleDockSize}
            />
          ) : null}
        </div>
      )}
    </div>
  );
}
