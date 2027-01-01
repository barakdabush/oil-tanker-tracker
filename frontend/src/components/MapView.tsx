"use client";

import React, { useEffect, useState, useCallback, useRef, useMemo } from "react";
import { MapContainer, useMap } from "react-leaflet";
import { BaseTiles } from "./map/BaseTiles";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import type { Vessel, Port, Chokepoint, MonitoredZone, CoverageResponse, TrafficLanesResponse } from "@/lib/types";
import { getApiUrl, getWsUrl } from "@/lib/config";

// Sub-components
import { useMobileNav } from "./AppShell";
import { NavigationControls, KeyboardNavigation, MapUpdater } from "./map/MapControls";
import { VesselLayer, AnimatedTrail, type VesselLayerHandle } from "./map/VesselLayer";
import { ViewportFetcher, type ViewportBounds } from "./map/ViewportFetcher";
import { PortLayer } from "./map/PortLayer";
import { ChokepointLayer } from "./map/ChokepointLayer";
import { CoverageLayer } from "./map/CoverageLayer";
import { OpenWatersLayer } from "./map/OpenWatersLayer";
import { PathsLayer, type PathsView } from "./map/PathsLayer";
import { VesselDetailPanel, type DockSize } from "./map/VesselDetailPanel";
import { STSDetailPanel } from "./map/STSDetailPanel";
import { PortFocus } from "./map/PortFocus";
import { PortGraphPanel } from "./map/PortGraphPanel";
import { usePortOverview } from "./map/usePortOverview";
import { SearchBar, MapLayerControls, MapLegend, SarPassBar } from "./map/MapUI";
import { getVesselStateKey, type STSContactAnalysis } from "./map/utils";
import { kindOf, type ShipKind } from "./map/shipTypes";
import { useShipColour } from "./map/useShipColour";
import { useShipFilter } from "./map/useShipFilter";
import { STSLayer } from "./map/STSLayer";
import { STSTypePicker } from "./sts/STSTypePicker";
import { useSTSTypeFilter } from "./sts/useSTSTypeFilter";
import { SatelliteLayer } from "./map/SatelliteLayer";
import { EstimatedRouteLayer } from "./map/EstimatedRouteLayer";
import { findTrailGaps } from "./map/trailGaps";
import { DestinationRouteLayer } from "./map/DestinationRouteLayer";
import { MeasureLayer, MeasureHUD, type MeasurePoint } from "./map/MeasureLayer";
import { SpoofingLayer } from "./map/SpoofingLayer";
import { ReplayLayer, MapBoundsBridge, createReplayClockBridge, type MapBoundsAccessor } from "./map/ReplayLayer";
import { ReplayControls } from "./map/ReplayControls";
import { SatelliteCompareBar } from "./satellite-compare/SatelliteCompareBar";
import { SatelliteCompareLayer } from "./satellite-compare/SatelliteCompareLayer";
import { useSatelliteCompare } from "./satellite-compare/useSatelliteCompare";
import {
  buildUtcStartIso,
  toUtcDateInputValue,
  toUtcTimeInputValue,
  type InterpolatedVesselState,
} from "./map/replayUtils";
import type {
  JoinedMmsi,
  STSEvent,
  SatelliteDetection,
  SatelliteScene,
  VesselScheduleDetail,
  VesselReplayResponse,
  VesselReplayTrack,
  GNSSSpoofingEvent,
} from "@/lib/types";

const NO_MMSIS: JoinedMmsi[] = [];

interface TrailPoint {
  time: string;
  latitude: number;
  longitude: number;
  speed?: number | null;
  mmsi?: number;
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
  const [monitoredZones, setMonitoredZones] = useState<MonitoredZone[]>([]);
  const [selectedVessel, setSelectedVessel] = useState<Vessel | null>(null);
  const [selectedStsEvent, setSelectedStsEvent] = useState<STSEvent | null>(null);
  const [stsLoading, setStsLoading] = useState(false);
  const [activeDetail, setActiveDetail] = useState<"vessel" | "sts" | null>(null);
  const [showPorts, setShowPorts] = useState(true);
  const [showChokepoints, setShowChokepoints] = useState(true);
  const [showCoverage, setShowCoverage] = useState(false);
  const [coverage, setCoverage] = useState<CoverageResponse | null>(null);
  const [showPaths, setShowPaths] = useState(false);
  const [showOpenWaters, setShowOpenWaters] = useState(false);
  const [pathsDays, setPathsDays] = useState(14);
  // One grid per window, kept so flipping back to a window already seen is instant.
  const [pathsByDays, setPathsByDays] = useState<Record<number, TrafficLanesResponse>>({});
  const [pathsFailedDays, setPathsFailedDays] = useState<number | null>(null);
  const paths = pathsByDays[pathsDays] ?? null;
  const [pathsView, setPathsView] = useState<PathsView | null>(null);
  const pathsStatus: "idle" | "loading" | "ready" | "error" = !showPaths
    ? "idle"
    : paths
      ? "ready"
      : pathsFailedDays === pathsDays
        ? "error"
        : "loading";
  const [showTrails, setShowTrails] = useState(true);
  // "Only this ship": the other ships and their paths leave the map
  const [soloMmsi, setSoloMmsi] = useState<number | null>(null);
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
  const [alsoSeenAs, setAlsoSeenAs] = useState<Record<string, string>>({});
  const [vesselTrails, setVesselTrails] = useState<Record<number, TrailPoint[]>>({});
  const [joinedMmsis, setJoinedMmsis] = useState<Record<number, JoinedMmsi[]>>({});
  const [vesselSchedules, setVesselSchedules] = useState<Record<number, VesselScheduleDetail>>({});
  const [loadingSchedule, setLoadingSchedule] = useState(false);
  const [showProjectedRoute, setShowProjectedRoute] = useState(true);
  const [stsEvents, setStsEvents] = useState<STSEvent[]>([]);
  const stsFilter = useSTSTypeFilter();
  const visibleStsEvents = useMemo(() => stsEvents.filter(stsFilter.isShown), [stsEvents, stsFilter.isShown]);
  const [stsHighlightedMmsis, setStsHighlightedMmsis] = useState<number[] | null>(null);
  const [stsContactAnalysis, setStsContactAnalysis] = useState<STSContactAnalysis | null>(null);
  const [loadingTrail, setLoadingTrail] = useState(false);
  const [isSearching, setIsSearching] = useState(false);
  const [measureEnabled, setMeasureEnabled] = useState(false);
  const [measurePoints, setMeasurePoints] = useState<MeasurePoint[]>([]);
  const measurePointCounterRef = useRef(0);
  const [mobileLegendOpen, setMobileLegendOpen] = useState(false);
  const [dockSize, setDockSize] = useState<DockSize>("compact");
  const [shipColour, setShipColour] = useShipColour();
  const shipFilter = useShipFilter();
  const shipLayerRef = useRef<VesselLayerHandle | null>(null);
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
  const [replayFocusMmsi, setReplayFocusMmsi] = useState<number | null>(null);

  // Regional GNSS Spoofing / EW overlay state
  const [showSpoofing, setShowSpoofing] = useState(true);
  const [spoofingEvents, setSpoofingEvents] = useState<GNSSSpoofingEvent[]>([]);

  const satelliteCompare = useSatelliteCompare();
  const {
    isOpen: satelliteOpen, isPicking: satellitePicking, close: closeSatellite,
    startPicking: pickSatelliteSpot, openSpot: openSatelliteSpot,
  } = satelliteCompare;
  // The picture is of the past, so nothing that shows ships of now may lie on it
  const showsPast = satelliteCompare.spot !== null;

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

  // Clicking a port narrows the map to the vessels tied to that exact port
  const [selectedPort, setSelectedPort] = useState<Port | null>(null);
  const { overview: portOverview, failed: portOverviewFailed } = usePortOverview(API, selectedPort?.id ?? null);

  useEffect(() => {
    portOverview?.vessels.forEach((v) => allVesselsRef.current.set(v.mmsi, v));
  }, [portOverview]);

  const portOrAllVessels = useMemo(() => {
    if (!selectedPort) return vessels;
    const portVessels = portOverview?.vessels ?? [];
    if (!selectedVessel || portVessels.some((v) => v.mmsi === selectedVessel.mmsi)) return portVessels;
    return [...portVessels, selectedVessel];
  }, [selectedPort, portOverview, vessels, selectedVessel]);
  const solo = soloMmsi !== null && selectedVessel?.mmsi === soloMmsi;
  // The selected ship and a highlighted STS pair are never filtered out
  const shownVessels = useMemo(() => {
    if (solo && selectedVessel) return [selectedVessel];
    if (!shipFilter.isActive) return portOrAllVessels;
    return portOrAllVessels.filter(
      (v) => shipFilter.isShown(v) || v.mmsi === selectedVessel?.mmsi || stsHighlightedMmsis?.includes(v.mmsi)
    );
  }, [portOrAllVessels, shipFilter, selectedVessel, stsHighlightedMmsis, solo]);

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
            mmsi: p.mmsi,
          }));
          setJoinedMmsis((prev) => ({ ...prev, [vessel.mmsi]: data.joined || [] }));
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

  const mergeVessels = useCallback((incoming: Vessel[], viewportBounds?: ViewportBounds) => {
    setVessels((prev) => {
      const map = new Map<number, Vessel>();
      const selectedMmsi = selectedVesselRef.current?.mmsi;
      const highlightedSet = stsHighlightedMmsisRef.current
        ? new Set(stsHighlightedMmsisRef.current)
        : null;

      let minLat = -90;
      let maxLat = 90;
      let minLon = -180;
      let maxLon = 180;
      if (viewportBounds) {
        const latPad = Math.max(5, (viewportBounds.north - viewportBounds.south) * 0.5);
        const lonPad = Math.max(5, (viewportBounds.east - viewportBounds.west) * 0.5);
        minLat = viewportBounds.south - latPad;
        maxLat = viewportBounds.north + latPad;
        minLon = viewportBounds.west - lonPad;
        maxLon = viewportBounds.east + lonPad;
      }

      for (const v of prev) {
        const keepPinned = v.mmsi === selectedMmsi || Boolean(highlightedSet?.has(v.mmsi));
        if (
          !viewportBounds ||
          keepPinned ||
          (v.last_lat != null &&
            v.last_lon != null &&
            v.last_lat >= minLat &&
            v.last_lat <= maxLat &&
            v.last_lon >= minLon &&
            v.last_lon <= maxLon)
        ) {
          map.set(v.mmsi, v);
        }
      }

      for (const v of incoming) {
        const existing = map.get(v.mmsi);
        if (!existing || Date.parse(v.last_seen || "") >= Date.parse(existing.last_seen || "")) {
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
    if (!showCoverage) return;
    const load = () =>
      fetch(`${API}/api/chokepoints/coverage`)
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => { if (data?.cells) setCoverage(data); })
        .catch(() => {});
    load();
    const id = setInterval(load, 5 * 60 * 1000);
    return () => clearInterval(id);
  }, [API, showCoverage]);

  // Most common vessel paths: fetched on first toggle or window change, refreshed
  // hourly while shown (the backend caches each grid for an hour, so polling faster
  // gains nothing). A failed refresh keeps the grid already on screen.
  useEffect(() => {
    if (!showPaths) return;
    let cancelled = false;
    const days = pathsDays;
    const load = () => {
      setPathsFailedDays((f) => (f === days ? null : f));
      fetch(`${API}/api/vessels/lanes?days=${days}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((data) => {
          if (cancelled) return;
          if (data && Array.isArray(data.cells)) {
            setPathsByDays((m) => ({ ...m, [days]: data }));
          } else {
            setPathsFailedDays(days);
          }
        })
        .catch(() => {
          if (!cancelled) setPathsFailedDays(days);
        });
    };
    load();
    const id = setInterval(load, 60 * 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [API, showPaths, pathsDays]);

  useEffect(() => {
    fetch(`${API}/api/chokepoints/zones`)
      .then(r => r.json())
      .then(data => { if (Array.isArray(data)) setMonitoredZones(data); })
      .catch(() => {});
  }, [API]);

  useEffect(() => {
    fetch(`${API}/api/alerts/sts-events?status=detected,ongoing,confirmed&limit=200`)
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

  // Time of the last client-side imagery load failure. The status poll must not
  // clear an error-derived "unavailable" flag right away, or the overlay would
  // reload, fail and flip the Radar button in an endless loop.
  const sarImageryErrorAtRef = useRef<number>(0);
  const SAR_IMAGERY_RETRY_MS = 5 * 60 * 1000;

  useEffect(() => {
    if (!showSatellite) return;
    let cancelled = false;

    const checkImageryStatus = async () => {
      try {
        const res = await fetch(`${API}/api/satellite/summary?hours=336`);
        if (!res.ok || cancelled) return;
        const payload = await res.json();
        if (cancelled || typeof payload?.imagery_available !== "boolean") return;
        const unavailable = !payload.imagery_available;
        if (
          !unavailable &&
          Date.now() - sarImageryErrorAtRef.current < SAR_IMAGERY_RETRY_MS
        ) {
          return;
        }
        setSarImageryUnavailable(unavailable);
        setSarImageryReason(unavailable ? payload.imagery_unavailable_reason ?? null : null);
      } catch (_) {}
    };

    checkImageryStatus();
    const intervalId = setInterval(checkImageryStatus, 60 * 1000);
    return () => {
      cancelled = true;
      clearInterval(intervalId);
    };
  }, [API, showSatellite]);

  const handleSarImageryError = useCallback(() => {
    sarImageryErrorAtRef.current = Date.now();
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
    const pendingUpdates = new Map<number, any>();
    let flushTimer: ReturnType<typeof setTimeout> | null = null;
    let rafId: number | null = null;

    const flushUpdates = () => {
      flushTimer = null;
      rafId = requestAnimationFrame(() => {
        rafId = null;
        if (pendingUpdates.size === 0 || replayModeRef.current) {
          pendingUpdates.clear();
          return;
        }

        const batch = Array.from(pendingUpdates.values());
        pendingUpdates.clear();

        const selectedMmsi = selectedVesselRef.current?.mmsi;
        let selectedUpdate: any = null;

        for (let i = 0; i < batch.length; i++) {
          const data = batch[i];
          vesselsRef.current.set(data.mmsi, data);

          const existing = allVesselsRef.current.get(data.mmsi);
          if (existing) {
            const clearedState = existing.operational_state === "dark" || existing.operational_state === "out_of_range" ? null : existing.operational_state;
            const updated: Vessel = {
              ...existing,
              operational_state: clearedState,
              last_seen: data.timestamp,
              last_speed: data.speed,
              last_lat: data.lat,
              last_lon: data.lon,
              last_course: data.course,
              last_heading: data.heading ?? existing.last_heading,
              last_source: data.source ?? existing.last_source,
            };
            allVesselsRef.current.set(data.mmsi, updated);
            shipLayerRef.current?.updateShip(updated);
          }

          if (selectedMmsi === data.mmsi) {
            selectedUpdate = data;
          }
        }

        if (selectedUpdate) {
          setSelectedVessel((prev) =>
            prev && prev.mmsi === selectedUpdate.mmsi
              ? {
                  ...prev,
                  operational_state: prev.operational_state === "dark" || prev.operational_state === "out_of_range" ? null : prev.operational_state,
                  last_lat: selectedUpdate.lat,
                  last_lon: selectedUpdate.lon,
                  last_speed: selectedUpdate.speed,
                  last_course: selectedUpdate.course,
                  last_heading: selectedUpdate.heading ?? prev.last_heading,
                  last_seen: selectedUpdate.timestamp,
                  last_source: selectedUpdate.source ?? prev.last_source,
                }
              : prev
          );
          if (selectedUpdate.update_ui_trail) {
            setVesselTrails((prev) => ({
              ...prev,
              [selectedUpdate.mmsi]: [
                ...(prev[selectedUpdate.mmsi] || []),
                {
                  time: selectedUpdate.timestamp,
                  latitude: selectedUpdate.lat,
                  longitude: selectedUpdate.lon,
                  speed: selectedUpdate.speed,
                  mmsi: selectedUpdate.mmsi,
                },
              ],
            }));
          }
        }
      });
    };

    ws.onmessage = (event) => {
      if (replayModeRef.current) return;
      try {
        const data = JSON.parse(event.data);
        if (data.type === "POSITION_UPDATE") {
          const prev = pendingUpdates.get(data.mmsi);
          // Preserve update_ui_trail if an earlier coalesced update in this batch requested it
          if (prev?.update_ui_trail && !data.update_ui_trail) {
            data.update_ui_trail = true;
          }
          pendingUpdates.set(data.mmsi, data);
          if (flushTimer === null && rafId === null) {
            flushTimer = setTimeout(flushUpdates, 250);
          }
        }
      } catch (_) {}
    };

    return () => {
      if (flushTimer !== null) clearTimeout(flushTimer);
      if (rafId !== null) cancelAnimationFrame(rafId);
      pendingUpdates.clear();
      ws.close();
    };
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
        setReplayFocusMmsi((prev) => (prev != null && data.vessels.some((v) => v.mmsi === prev) ? prev : null));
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
        closeSatellite();
        setReplayMode(true);
        setMeasureEnabled(false);
        setSelectedPort(null);
        setSelectedStsEvent(null);
        setStsHighlightedMmsis(null);
        setReplayError(null);
      } else {
        replayAbortRef.current?.abort();
        pendingReplayLaunchRef.current = null;
        setReplayPlaying(false);
        setReplayMode(false);
        setReplayData(null);
        setReplayFocusMmsi(null);
        setReplayError(null);
        replayClockRef.current.currentSec = 0;
        replayClockRef.current.activeCount = 0;
      }
    },
    [closeSatellite]
  );

  const clearMapForSatellite = useCallback(() => {
    handleToggleReplayMode(false);
    setMeasureEnabled(false);
    setSelectedPort(null);
    setSelectedVessel(null);
    setSelectedStsEvent(null);
    setStsHighlightedMmsis(null);
    setActiveDetail(null);
    setMobileLegendOpen(false);
  }, [handleToggleReplayMode]);

  const handleToggleSatellite = useCallback(() => {
    if (satelliteOpen) {
      closeSatellite();
      return;
    }
    clearMapForSatellite();
    pickSatelliteSpot();
  }, [satelliteOpen, closeSatellite, clearMapForSatellite, pickSatelliteSpot]);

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
      setSelectedPort(null);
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
    if (satellitePicking && v.last_lat != null && v.last_lon != null) {
      openSatelliteSpot(v.last_lat, v.last_lon);
      return;
    }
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
  }, [fetchTrail, fetchSchedule, trailHours, measureEnabled, handleAddMeasurePoint, satellitePicking, openSatelliteSpot]);

  const handleSelectReplayVessel = useCallback(
    async (track: VesselReplayTrack, state: InterpolatedVesselState, atSec: number) => {
      setReplayFocusMmsi(track.mmsi);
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
        dwt_source: track.dwt_source,
        tanker_type: track.tanker_type,
        size_class: track.size_class,
        destination: null,
        eta: null,
        last_seen: new Date(atSec * 1000).toISOString(),
        last_lat: state.lat,
        last_lon: state.lon,
        last_speed: state.speed,
        last_course: state.course,
        operational_state: track.operational_state,
        is_sanctioned: track.is_sanctioned,
        sanctions_program: track.sanction?.certain ? track.sanction.program : null,
        sanction: track.sanction,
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
      setSelectedPort(null);
      setSelectedVessel(null);
      setActiveDetail("sts");
      setDockSize("compact");
      setMobileLegendOpen(false);
    }
  }, []);

  const handleSelectPort = useCallback((port: Port) => {
    setSelectedPort(port);
    setSelectedVessel(null);
    setSelectedStsEvent(null);
    setStsHighlightedMmsis(null);
    setActiveDetail(null);
    setDockSize("compact");
    setMobileLegendOpen(false);
  }, []);

  useEffect(() => {
    const trimmed = searchQuery.trim();
    if (!trimmed) { setSearchResults([]); setIsSearching(false); return; }
    setIsSearching(true);
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`${API}/api/vessels?limit=10&seen_within_hours=0&search=${encodeURIComponent(trimmed)}`);
        const data = await res.json();
        if (data?.vessels) {
          setSearchResults(data.vessels);
          setAlsoSeenAs(data.also_seen_as || {});
        }
      } catch (_) {} finally { setIsSearching(false); }
    }, 300);
    return () => clearTimeout(timer);
  }, [searchQuery, API]);

  const currentTrail = selectedVessel ? (vesselTrails[selectedVessel.mmsi] || []) : [];
  const validTrailPoints = useMemo(() => {
    const pts = currentTrail.filter(p => p.latitude != null && p.longitude != null);
    if (selectedVessel?.last_lat != null && selectedVessel?.last_lon != null && pts.length > 0) {
      const last = pts[pts.length - 1];
      const moved = last.latitude !== selectedVessel.last_lat || last.longitude !== selectedVessel.last_lon;
      // The trail can go on under a newer MMSI after this record was last heard
      const isNewer = !selectedVessel.last_seen || !(Date.parse(selectedVessel.last_seen) < Date.parse(last.time));
      if (moved && isNewer) {
        return [
          ...pts,
          {
            time: selectedVessel.last_seen || new Date().toISOString(),
            latitude: selectedVessel.last_lat,
            longitude: selectedVessel.last_lon,
            speed: selectedVessel.last_speed,
            mmsi: selectedVessel.mmsi,
          },
        ];
      }
    }
    return pts;
  }, [currentTrail, selectedVessel?.last_lat, selectedVessel?.last_lon, selectedVessel?.last_seen, selectedVessel?.last_speed, selectedVessel?.mmsi]);
  const selectedJoined = (selectedVessel && joinedMmsis[selectedVessel.mmsi]) || NO_MMSIS;
  const trailGaps = useMemo(() => findTrailGaps(validTrailPoints, selectedJoined), [validTrailPoints, selectedJoined]);
  const trailLatLngs: [number, number][] = useMemo(
    () => validTrailPoints.map(p => [p.latitude, p.longitude]),
    [validTrailPoints]
  );

  const vesselStateCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const v of shownVessels) {
      const key = getVesselStateKey(v);
      counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }, [shownVessels]);

  // The replay has its own ships, so the legend counts those while it is open
  const legendShips: Pick<Vessel, "tanker_type">[] = replayMode ? replayData?.vessels ?? [] : portOrAllVessels;
  const shipKindCounts = useMemo(() => {
    const counts: Partial<Record<ShipKind, number>> = {};
    for (const ship of legendShips) {
      const { id } = kindOf(ship);
      counts[id] = (counts[id] ?? 0) + 1;
    }
    return counts;
  }, [legendShips]);
  const isShownInReplay = useCallback(
    (track: VesselReplayTrack) =>
      solo
        ? track.mmsi === soloMmsi
        : shipFilter.isShown(track) || track.mmsi === selectedVessel?.mmsi || track.mmsi === replayFocusMmsi,
    [shipFilter, selectedVessel?.mmsi, replayFocusMmsi, solo, soloMmsi]
  );
  const shownShipCount = replayMode
    ? (replayData?.vessels ?? []).filter(isShownInReplay).length
    : shownVessels.length;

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

  const showVesselDock = activeDetail === "vessel" && selectedVessel !== null;
  const showStsDock = !showVesselDock && selectedStsEvent !== null;
  const showPortDock = !showVesselDock && selectedPort !== null;
  const hasBottomPanel = showVesselDock || showPortDock || showStsDock;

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
              alsoSeenAs={alsoSeenAs}
              isSearching={isSearching}
              onSelectVessel={(v) => {
                closeSatellite();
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
              <span>{shownShipCount > 0 ? shownShipCount : "Legend"}</span>
            </button>
          </div>

          <MapLayerControls
            stsControl={<STSTypePicker events={stsEvents} filter={stsFilter} className={`map-layer-btn${visibleStsEvents.length > 0 ? " active-blue" : ""}`} />}
            showPorts={showPorts}
            setShowPorts={setShowPorts}
            showChokepoints={showChokepoints}
            setShowChokepoints={setShowChokepoints}
            showCoverage={showCoverage}
            setShowCoverage={setShowCoverage}
            coverageBlindShare={
              coverage && coverage.summary.active_cells
                ? coverage.summary.gone_quiet / coverage.summary.active_cells
                : undefined
            }
            showTrails={showTrails}
            setShowTrails={setShowTrails}
            showSatellite={showSatellite}
            setShowSatellite={setShowSatellite}
            satelliteCount={satelliteDetections.length}
            satelliteDarkCount={satelliteDarkCount}
            measureEnabled={measureEnabled}
            setMeasureEnabled={(enabled) => {
              if (enabled) closeSatellite();
              setMeasureEnabled(enabled);
            }}
            satelliteOpen={satelliteOpen}
            onToggleSatellite={handleToggleSatellite}
            measurePointsCount={measurePoints.length}
            replayMode={replayMode}
            setReplayMode={handleToggleReplayMode}
            showSpoofing={showSpoofing}
            setShowSpoofing={setShowSpoofing}
            spoofingCount={spoofingEvents.length}
            showPaths={showPaths}
            setShowPaths={setShowPaths}
            showOpenWaters={showOpenWaters}
            setShowOpenWaters={setShowOpenWaters}
            pathsStatus={pathsStatus}
            pathsDays={pathsDays}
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
            {/* The fetch above is capped, so it can miss sanctioned ships */}
            {!replayMode && shipFilter.sanctionedOnly && (
              <ViewportFetcher apiBase={API} onVesselsLoaded={mergeVessels} sanctionedOnly />
            )}
            <BaseTiles />

            <ChokepointLayer chokepoints={dynamicChokepoints} zones={monitoredZones} showChokepoints={showChokepoints} />
            <CoverageLayer cells={coverage?.cells ?? []} show={showCoverage} />
            {showOpenWaters && !solo && <OpenWatersLayer apiBase={API} />}
            {showPaths && !solo && (
              <PathsLayer data={paths} apiBase={API} days={pathsDays} onView={setPathsView} />
            )}
            <PortLayer
              ports={ports}
              showPorts={showPorts && !showsPast}
              measureEnabled={measureEnabled || satellitePicking}
              onSelectPort={handleSelectPort}
            />
            {selectedPort && <PortFocus port={selectedPort} />}

            {showTrails && selectedVessel && trailGaps.length > 0 && (
              <EstimatedRouteLayer
                key={`estimated-${selectedVessel.mmsi}`}
                gaps={trailGaps}
                apiBase={API}
                interactive={!measureEnabled}
              />
            )}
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
            {!solo && !satelliteOpen && (
              <STSLayer
                events={visibleStsEvents}
                selectedStsEvent={selectedStsEvent}
                onSelectSts={handleSelectSts}
                onLoadingChange={setStsLoading}
                onHighlightVessels={setStsHighlightedMmsis}
                onEnsureVessels={mergeVessels}
                onContactAnalysisChange={setStsContactAnalysis}
              />
            )}
            {showSatellite && !solo && !satelliteOpen && (
              <SatelliteLayer
                detections={satelliteDetections}
                overlayUrl={sarImageryUnavailable ? null : sarOverlayUrl}
                tileUrl={sarImageryUnavailable ? null : sarTileUrl}
                overlayOpacity={sarOverlayOpacity}
                imageryUnavailable={sarImageryUnavailable}
                onImageryError={handleSarImageryError}
              />
            )}
            {showSpoofing && !solo && !satelliteOpen && spoofingEvents.length > 0 && (
              <SpoofingLayer
                events={spoofingEvents}
                onReplayEvent={handleReplaySpoofingEvent}
              />
            )}
            {!replayMode && !showsPast && (
              <VesselLayer
                vessels={shownVessels}
                selectedVessel={selectedVessel}
                highlightedMmsis={stsHighlightedMmsis}
                colour={shipColour}
                handleVesselClick={handleVesselClick}
                handleRef={shipLayerRef}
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
                focusMmsi={replayFocusMmsi}
                colour={shipColour}
                isShown={isShownInReplay}
                onSelectVessel={handleSelectReplayVessel}
                onPlaybackEnd={handleReplayPlaybackEnd}
              />
            )}
            <SatelliteCompareLayer compare={satelliteCompare} />
            <MeasureLayer
              enabled={measureEnabled}
              points={measurePoints}
              onAddPoint={handleAddMeasurePoint}
            />
          </MapContainer>

          {showSatellite && satelliteScenes.length > 0 && !replayMode && !satelliteOpen && (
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

          <SatelliteCompareBar compare={satelliteCompare} />
          {!showsPast && <MapLegend
            showChokepoints={showChokepoints}
            showSatellite={showSatellite}
            vesselStateCounts={vesselStateCounts}
            shipKindCounts={shipKindCounts}
            shipColour={shipColour}
            setShipColour={setShipColour}
            shipFilter={shipFilter}
            hiddenShips={solo ? 0 : legendShips.length - shownShipCount}
            shipCount={shownShipCount}
            replayMode={replayMode}
            portsCount={ports.length}
            satelliteDarkCount={satelliteDarkCount}
            satelliteMatchedCount={satelliteMatchedCount}
            selectedVessel={selectedVessel}
            trailLatLngsCount={trailLatLngs.length}
            mobileOpen={mobileLegendOpen}
            onCloseMobile={() => setMobileLegendOpen(false)}
            showPaths={showPaths}
            pathsStatus={pathsStatus}
            pathsDays={pathsDays}
            setPathsDays={setPathsDays}
            pathsMaxVessels={pathsView?.maxVessels || paths?.max_vessels}
            pathsDetail={!!pathsView?.detail}
          />}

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
              focusMmsi={replayFocusMmsi}
              onChangeFocusMmsi={setReplayFocusMmsi}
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
              solo={solo}
              onToggleSolo={() => {
                setSoloMmsi(solo ? null : selectedVessel.mmsi);
                if (!solo) setShowTrails(true);
              }}
              onClose={() => {
                setSelectedVessel(null);
                setSoloMmsi(null);
                setActiveDetail(selectedStsEvent ? "sts" : null);
              }}
              trailHours={trailHours}
              setTrailHours={setTrailHours}
              loadingTrail={loadingTrail}
              joinedMmsis={selectedJoined}
              trailGaps={trailGaps}
              trailPointsCount={trailLatLngs.length}
              onFetchTrail={fetchTrail}
              dockSize={dockSize}
              onCycleDockSize={cycleDockSize}
            />
          ) : showPortDock && selectedPort ? (
            <PortGraphPanel
              port={selectedPort}
              overview={portOverview}
              failed={portOverviewFailed}
              onClose={() => setSelectedPort(null)}
              onShowSatellite={() => {
                clearMapForSatellite();
                openSatelliteSpot(selectedPort.latitude, selectedPort.longitude);
              }}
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
