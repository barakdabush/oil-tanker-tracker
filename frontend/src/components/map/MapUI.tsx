import React, { useState } from "react";
import type { SatelliteScene, Vessel } from "@/lib/types";

import { SanctionedOnlySwitch, ShipColourSwitch, ShipShapeLegend } from "./ShipLegend";
import type { ShipKind } from "./shipTypes";
import type { ShipColour } from "./useShipColour";
import type { ShipFilter } from "./useShipFilter";
import { REPLAY_MOTION_COLORS } from "./replayUtils";
import { SAR_DARK_COLOR, SAR_MATCHED_COLOR } from "./SatelliteLayer";

interface MapUIProps {
  /** Button that chooses which ship-to-ship events are shown. */
  stsControl?: React.ReactNode;
  searchQuery: string;
  setSearchQuery: (q: string) => void;
  searchResults: Vessel[];
  isSearching: boolean;
  onSelectVessel: (v: Vessel) => void;
  showPorts: boolean;
  setShowPorts: (s: boolean) => void;
  showChokepoints: boolean;
  setShowChokepoints: (s: boolean) => void;
  showTrails: boolean;
  setShowTrails: (s: boolean) => void;
  showSatellite: boolean;
  setShowSatellite: (s: boolean) => void;
  showCoverage?: boolean;
  setShowCoverage?: (s: boolean) => void;
  coverageBlindShare?: number;
  showOpenWaters?: boolean;
  setShowOpenWaters?: (s: boolean) => void;
  vesselStateCounts?: Record<string, number>;
  portsCount?: number;
  satelliteCount?: number;
  satelliteDarkCount?: number;
  satelliteMatchedCount?: number;
  selectedVessel: Vessel | null;
  trailLatLngsCount: number;
  measureEnabled: boolean;
  setMeasureEnabled: (s: boolean) => void;
  measurePointsCount: number;
  satelliteOpen: boolean;
  onToggleSatellite: () => void;
  replayMode: boolean;
  setReplayMode: (s: boolean) => void;
  showSpoofing: boolean;
  setShowSpoofing: (s: boolean) => void;
  spoofingCount?: number;
  showPaths?: boolean;
  setShowPaths?: (s: boolean) => void;
  pathsStatus?: "idle" | "loading" | "ready" | "error";
  pathsDays?: number;
  setPathsDays?: (d: number) => void;
  pathsMaxVessels?: number;
  /** Zoomed in: the map shows a fine grid of the area on screen, not the world grid. */
  pathsDetail?: boolean;
}

/** Track windows offered by the Paths layer picker. */
export const PATHS_DAY_OPTIONS = [7, 14, 30] as const;

export function SearchBar({
  searchQuery,
  setSearchQuery,
  searchResults,
  alsoSeenAs,
  isSearching,
  onSelectVessel,
}: Pick<MapUIProps, "searchQuery" | "setSearchQuery" | "searchResults" | "isSearching" | "onSelectVessel"> & {
  alsoSeenAs: Record<string, string>;
}) {
  return (
    <div className="map-search-bar">
      <div className="map-search-input-wrap">
        <input
          type="text"
          placeholder="Search Ship by Name or MMSI..."
          value={searchQuery}
          onChange={(e) => setSearchQuery(e.target.value)}
          className="map-search-input"
        />
        {searchQuery ? (
          <button
            type="button"
            onClick={() => setSearchQuery("")}
            aria-label="Clear search"
            className="map-search-clear-btn"
          >
            ✕
          </button>
        ) : (
          <span className="map-search-icon" aria-hidden="true">
            🔍
          </span>
        )}
      </div>

      {searchQuery && searchResults.length > 0 && (
        <div className="map-search-dropdown">
          {searchResults.map((v) => (
            <div
              key={v.mmsi}
              data-testid={`search-result-${v.mmsi}`}
              onClick={() => onSelectVessel(v)}
              className="map-search-result-item"
            >
              <div style={{ fontSize: 13, fontWeight: 600, color: "#e2e8f0" }}>
                {v.name || `MMSI ${v.mmsi}`}
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                MMSI: {v.mmsi}
                {alsoSeenAs[v.mmsi] && ` · Also seen as ${alsoSeenAs[v.mmsi]}`}
              </div>
            </div>
          ))}
        </div>
      )}
      {searchQuery && !isSearching && searchResults.length === 0 && (
        <div className="map-search-dropdown map-search-empty">
          No vessels found matching &quot;{searchQuery}&quot;
        </div>
      )}
    </div>
  );
}

const VESSEL_LEGEND_GROUPS: Array<{
  keys: string[];
  label: string;
  color: string;
  badge?: "berth" | "anchor";
}> = [
  { keys: ["in_transit_laden", "in_transit_ballast", "in_transit_unknown"], label: "In Transit (Moving)", color: "#10b981" },
  { keys: ["at_port"], label: "At Berth (Load / Unload)", color: "#38bdf8", badge: "berth" },
  { keys: ["anchored_waiting"], label: "Anchored (Queue Wait)", color: "#f59e0b", badge: "anchor" },
  { keys: ["idle_drifting"], label: "Idle / Drifting", color: "#f59e0b" },
  { keys: ["sts_transfer", "floating_storage"], label: "STS / Floating Storage", color: "#a855f7" },
  { keys: ["dark"], label: "Dark (silent inside AIS coverage)", color: "#ef4444" },
  { keys: ["out_of_range"], label: "Out of AIS Range", color: "#64748b" },
];

/** The replay knows only the motion of that moment, not a port call or the load. */
const REPLAY_LEGEND_GROUPS: typeof VESSEL_LEGEND_GROUPS = [
  { keys: [], label: "Moving", color: REPLAY_MOTION_COLORS.moving },
  { keys: [], label: "Stopped", color: REPLAY_MOTION_COLORS.stopped },
  { keys: [], label: "Speed unknown", color: REPLAY_MOTION_COLORS.unknown },
];

export function MapLegend({
  showChokepoints,
  showSatellite,
  vesselStateCounts = {},
  shipKindCounts,
  shipColour,
  setShipColour,
  shipFilter,
  hiddenShips,
  shipCount,
  replayMode,
  portsCount = 0,
  satelliteDarkCount = 0,
  satelliteMatchedCount = 0,
  selectedVessel,
  trailLatLngsCount,
  mobileOpen = false,
  onCloseMobile,
  showPaths = false,
  pathsStatus = "idle",
  pathsDays,
  setPathsDays,
  pathsMaxVessels,
  pathsDetail,
}: Pick<
  MapUIProps,
  | "showChokepoints"
  | "showSatellite"
  | "vesselStateCounts"
  | "portsCount"
  | "satelliteDarkCount"
  | "satelliteMatchedCount"
  | "selectedVessel"
  | "trailLatLngsCount"
  | "showPaths"
  | "pathsStatus"
  | "pathsDays"
  | "setPathsDays"
  | "pathsMaxVessels"
  | "pathsDetail"
> & {
  shipKindCounts: Partial<Record<ShipKind, number>>;
  shipColour: ShipColour;
  setShipColour: (next: ShipColour) => void;
  shipFilter: ShipFilter;
  hiddenShips: number;
  /** Ships now on the map, or in the replay. */
  shipCount: number;
  replayMode: boolean;
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}) {
  const [shapesOpen, setShapesOpen] = useState(false);
  // The type colours are explained there, and hidden ships are listed there
  const mustShowShapes = shipColour === "type" || shipFilter.isActive;
  const showShapes = shapesOpen || mustShowShapes;
  const stateGroups = replayMode ? REPLAY_LEGEND_GROUPS : VESSEL_LEGEND_GROUPS;

  return (
    <div
      className={`map-legend${showShapes ? " with-shapes" : ""}${replayMode ? " in-replay" : ""}${mobileOpen ? " mobile-legend-open" : ""}`}
      data-testid="map-legend"
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: 12,
          fontSize: 11,
          fontWeight: 600,
          marginBottom: 8,
          color: "var(--text-primary)",
        }}
      >
        <span>{replayMode ? "Ships in the replay" : "Ships"}</span>
        <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
          <span style={{ color: "var(--text-muted)", fontWeight: 500 }}>{shipCount}</span>
          {onCloseMobile && (
            <button
              type="button"
              className="map-legend-close-btn"
              onClick={onCloseMobile}
              aria-label="Close legend"
            >
              ✕
            </button>
          )}
        </div>
      </div>
      <ShipColourSwitch colour={shipColour} onChange={setShipColour}>
        {!mustShowShapes && (
          <button
            type="button"
            data-testid="ship-shapes-toggle"
            aria-expanded={shapesOpen}
            title="Filter by type or size, and what the shapes mean"
            onClick={() => setShapesOpen((open) => !open)}
          >
            Filter {shapesOpen ? "▾" : "▸"}
          </button>
        )}
      </ShipColourSwitch>
      <SanctionedOnlySwitch filter={shipFilter} />
      {shipColour === "status" && stateGroups.map((group) => {
        const count = group.keys.reduce((sum, k) => sum + (vesselStateCounts[k] || 0), 0);
        return (
          <div key={group.label} className="legend-item" style={{ justifyContent: "space-between", gap: 10 }}>
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              {group.badge === "berth" ? (
                <span
                  style={{
                    width: 14,
                    height: 14,
                    borderRadius: 4,
                    background: "#0284c7",
                    border: "1.5px solid #38bdf8",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    flexShrink: 0,
                  }}
                >
                  <svg width="9" height="9" viewBox="0 0 16 16" fill="none" stroke="#ffffff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M5 10V3M5 3L2.5 5.5M5 3L7.5 5.5" />
                    <path d="M11 3v7M11 10l-2.5-2.5M11 10l2.5-2.5" />
                    <path d="M2 13.5h12" />
                  </svg>
                </span>
              ) : group.badge === "anchor" ? (
                <span
                  style={{
                    width: 14,
                    height: 14,
                    borderRadius: "50%",
                    background: "#b45309",
                    border: "1.5px solid #fbbf24",
                    display: "inline-flex",
                    alignItems: "center",
                    justifyContent: "center",
                    flexShrink: 0,
                  }}
                >
                  <svg width="9" height="9" viewBox="0 0 16 16" fill="none" stroke="#ffffff" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round">
                    <circle cx="8" cy="3.2" r="1.4" />
                    <path d="M8 4.6V13.5" />
                    <path d="M5.2 6.8h5.6" />
                    <path d="M3.2 9.5c0 2.6 2.1 4 4.8 4s4.8-1.4 4.8-4" />
                  </svg>
                </span>
              ) : (
                <span className="legend-dot" style={{ background: group.color }} />
              )}
              {group.label}
            </span>
            <span style={{ fontFamily: "monospace", fontSize: 11, color: "var(--text-muted)" }}>
              {!replayMode && count}
            </span>
          </div>
        );
      })}
      {showShapes && (
        <ShipShapeLegend
          colour={shipColour}
          counts={shipKindCounts}
          filter={shipFilter}
          hiddenShips={hiddenShips}
          replayMode={replayMode}
        />
      )}
      {showSatellite && (
        <>
          <div
            className="legend-item"
            style={{ marginTop: 8, borderTop: "1px solid var(--border)", paddingTop: 8, justifyContent: "space-between", gap: 10 }}
          >
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span
                style={{
                  width: 9,
                  height: 9,
                  background: SAR_DARK_COLOR,
                  border: "1.5px solid #0f172a",
                  transform: "rotate(45deg)",
                  display: "inline-block",
                  boxShadow: `0 0 5px ${SAR_DARK_COLOR}`,
                  flexShrink: 0,
                }}
              />
              SAR Dark (No AIS)
            </span>
            <span style={{ fontFamily: "monospace", fontSize: 11, color: SAR_DARK_COLOR, fontWeight: 600 }}>
              {satelliteDarkCount}
            </span>
          </div>
          <div className="legend-item" style={{ justifyContent: "space-between", gap: 10 }}>
            <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <span
                style={{
                  width: 9,
                  height: 9,
                  background: SAR_MATCHED_COLOR,
                  border: "1.5px solid #0f172a",
                  transform: "rotate(45deg)",
                  display: "inline-block",
                  flexShrink: 0,
                }}
              />
              SAR AIS-Matched
            </span>
            <span style={{ fontFamily: "monospace", fontSize: 11, color: SAR_MATCHED_COLOR, fontWeight: 600 }}>
              {satelliteMatchedCount}
            </span>
          </div>
        </>
      )}
      <div
        className="legend-item"
        style={{ marginTop: 8, borderTop: "1px solid var(--border)", paddingTop: 8, justifyContent: "space-between", gap: 10 }}
      >
        <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
          <span className="legend-dot" style={{ background: "#3b82f6" }} />
          Oil Port / Terminal
        </span>
        <span style={{ fontFamily: "monospace", fontSize: 11, color: "var(--text-muted)" }}>{portsCount}</span>
      </div>
      {showChokepoints && (
        <div className="legend-item">
          <div style={{ width: 18, height: 0, borderTop: "2.5px dashed #facc15", marginRight: 6 }}></div>
          Chokepoint: ships are counted here
        </div>
      )}
      {showPaths && (
        <div
          className="legend-item"
          data-testid="paths-legend"
          style={{ marginTop: 8, borderTop: "1px solid var(--border)", paddingTop: 8, flexDirection: "column", alignItems: "stretch", gap: 4 }}
        >
          <span style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
            <span>Common paths</span>
            {setPathsDays && (
              <span className="paths-days-picker" role="group" aria-label="Paths time window">
                {PATHS_DAY_OPTIONS.map((d) => (
                  <button
                    key={d}
                    type="button"
                    data-testid={`paths-days-${d}`}
                    aria-pressed={pathsDays === d}
                    className={pathsDays === d ? "active" : ""}
                    onClick={() => setPathsDays(d)}
                    title={`Stack tanker tracks of the last ${d} days`}
                  >
                    {d}d
                  </button>
                ))}
              </span>
            )}
          </span>
          <div
            style={{
              height: 6,
              borderRadius: 3,
              opacity: pathsStatus === "ready" ? 1 : 0.35,
              background: "linear-gradient(to right, rgb(37,99,235), rgb(6,182,212), rgb(250,204,21), rgb(249,115,22), rgb(254,243,199))",
            }}
          />
          <span style={{ display: "flex", justifyContent: "space-between", fontSize: 10, color: "var(--text-muted)" }}>
            {pathsStatus === "ready" ? (
              <>
                <span>few ships</span>
                <span
                  data-testid="paths-legend-max"
                  title={pathsDetail ? "Detailed grid for the area on screen" : "World grid (~20 km cells)"}
                >
                  {pathsDetail ? "busiest here" : "busiest"} ({pathsMaxVessels ?? 0})
                </span>
              </>
            ) : (
              <span data-testid="paths-legend-status">
                {pathsStatus === "error" ? "Paths unavailable right now" : "Loading paths…"}
              </span>
            )}
          </span>
        </div>
      )}
      {selectedVessel && trailLatLngsCount > 0 && (
        <div className="legend-item" style={{ marginTop: 8, borderTop: "1px solid var(--border)", paddingTop: 8 }}>
          <div
            style={{
              width: 22,
              height: 4,
              background: "linear-gradient(to right, hsl(0, 90%, 52%), hsl(65, 90%, 52%), hsl(130, 90%, 52%))",
              borderRadius: 2,
              marginRight: 6,
            }}
          ></div>
          Route (Old → Now, {trailLatLngsCount} pts)
        </div>
      )}
    </div>
  );
}

export function MapLayerControls({
  stsControl,
  showPorts,
  setShowPorts,
  showChokepoints,
  setShowChokepoints,
  showTrails,
  setShowTrails,
  showSatellite,
  setShowSatellite,
  showCoverage = false,
  setShowCoverage,
  coverageBlindShare,
  showOpenWaters = false,
  setShowOpenWaters,
  satelliteCount = 0,
  satelliteDarkCount = 0,
  measureEnabled,
  setMeasureEnabled,
  measurePointsCount,
  satelliteOpen,
  onToggleSatellite,
  replayMode,
  setReplayMode,
  showSpoofing,
  setShowSpoofing,
  spoofingCount = 0,
  showPaths = false,
  setShowPaths,
  pathsStatus = "idle",
  pathsDays,
}: Pick<
  MapUIProps,
  | "stsControl"
  | "showPorts"
  | "setShowPorts"
  | "showChokepoints"
  | "setShowChokepoints"
  | "showTrails"
  | "setShowTrails"
  | "showSatellite"
  | "setShowSatellite"
  | "showCoverage"
  | "setShowCoverage"
  | "coverageBlindShare"
  | "showOpenWaters"
  | "setShowOpenWaters"
  | "satelliteCount"
  | "satelliteDarkCount"
  | "measureEnabled"
  | "setMeasureEnabled"
  | "measurePointsCount"
  | "satelliteOpen"
  | "onToggleSatellite"
  | "replayMode"
  | "setReplayMode"
  | "showSpoofing"
  | "setShowSpoofing"
  | "spoofingCount"
  | "showPaths"
  | "setShowPaths"
  | "pathsStatus"
  | "pathsDays"
>) {
  return (
    <div className="map-left-controls">
      <button
        type="button"
        onClick={() => setShowPorts(!showPorts)}
        className={`map-layer-btn${showPorts ? " active-blue" : ""}`}
        title="Toggle Oil Ports & Terminals"
      >
        <span>⚓</span>
        <span>Ports</span>
      </button>
      <button
        type="button"
        onClick={() => setShowChokepoints(!showChokepoints)}
        className={`map-layer-btn${showChokepoints ? " active-blue" : ""}`}
        title="Toggle Chokepoints"
      >
        <span>🔶</span>
        <span className="label-desktop">Chokepoints</span>
        <span className="label-mobile">Zones</span>
      </button>
      {stsControl}
      <button
        type="button"
        onClick={() => setShowTrails(!showTrails)}
        className={`map-layer-btn${showTrails ? " active-cyan" : ""}`}
        title="Toggle Route Trail"
      >
        <span>🛤️</span>
        <span className="label-desktop">Route Trail</span>
        <span className="label-mobile">Trail</span>
      </button>
      <button
        type="button"
        onClick={() => setShowSatellite(!showSatellite)}
        className={`map-layer-btn${showSatellite ? " active-teal" : ""}`}
        title="Sentinel-1 & Global Fishing Watch SAR satellite detections"
      >
        <span>🛰️</span>
        <span className="label-desktop">
          Satellite SAR{showSatellite && satelliteCount > 0 ? ` (${satelliteDarkCount} dark / ${satelliteCount})` : ""}
        </span>
        <span className="label-mobile">
          SAR{showSatellite && satelliteCount > 0 ? ` (${satelliteDarkCount})` : ""}
        </span>
      </button>
      {setShowCoverage && (
        <button
          type="button"
          data-testid="coverage-toggle-btn"
          onClick={() => setShowCoverage(!showCoverage)}
          className={`map-layer-btn${showCoverage ? " active-teal" : ""}`}
          title="AIS receiver coverage confidence: red cells were normally busy but are silent now"
          aria-label="Toggle AIS coverage confidence layer"
        >
          <span>📡</span>
          <span className="label-desktop">
            Coverage
            {showCoverage && coverageBlindShare !== undefined
              ? ` (${Math.round(coverageBlindShare * 100)}% silent)`
              : ""}
          </span>
        </button>
      )}
      {setShowOpenWaters && (
        <button
          type="button"
          data-testid="openwaters-toggle-btn"
          onClick={() => setShowOpenWaters(!showOpenWaters)}
          className={`map-layer-btn${showOpenWaters ? " active-teal" : ""}`}
          title="Where we ask Open Waters for ship positions"
          aria-label="Toggle Open Waters areas layer"
          aria-pressed={showOpenWaters}
        >
          <span>🌊</span>
          <span className="label-desktop">Open Waters</span>
        </button>
      )}
      {setShowPaths && (
        <button
          type="button"
          data-testid="paths-toggle-btn"
          aria-pressed={showPaths}
          onClick={() => setShowPaths(!showPaths)}
          className={`map-layer-btn${showPaths ? " active-paths" : ""}`}
          title="Most common vessel paths: all tanker tracks of the last days stacked; brighter = more ships"
          aria-label="Toggle most common vessel paths layer"
        >
          <span aria-hidden="true">〰️</span>
          <span className="label-desktop">
            Paths
            {showPaths && pathsStatus === "loading" ? " (loading…)" : ""}
            {showPaths && pathsStatus === "error" ? " (unavailable)" : ""}
            {showPaths && pathsStatus === "ready" && pathsDays ? ` (${pathsDays}d)` : ""}
          </span>
        </button>
      )}
      <button
        type="button"
        data-testid="measure-toggle-btn"
        aria-pressed={measureEnabled}
        onClick={() => setMeasureEnabled(!measureEnabled)}
        title={measureEnabled ? "Disable distance measurement" : "Measure distance between points on map"}
        className={`map-layer-btn map-measure-btn${measureEnabled ? " active-measure" : ""}`}
      >
        <svg
          width="14"
          height="14"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="2.2"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <path d="M21.3 15.3a2.4 2.4 0 0 1 0 3.4l-2.6 2.6a2.4 2.4 0 0 1-3.4 0L2.7 8.7a2.41 2.41 0 0 1 0-3.4l2.6-2.6a2.41 2.41 0 0 1 3.4 0Z" />
          <path d="m14.5 12.5 2-2" />
          <path d="m11.5 9.5 2-2" />
          <path d="m8.5 6.5 2-2" />
          <path d="m17.5 15.5 2-2" />
        </svg>
        <span>Measure{measurePointsCount > 0 ? ` (${measurePointsCount})` : ""}</span>
      </button>
      <button
        type="button"
        data-testid="satellite-compare-btn"
        aria-pressed={satelliteOpen}
        onClick={onToggleSatellite}
        title="See a place from space, with our ships at the moment of the image"
        className={`map-layer-btn${satelliteOpen ? " active-teal" : ""}`}
      >
        <span>📷</span>
        <span className="label-desktop">Satellite image</span>
        <span className="label-mobile">Image</span>
      </button>
      <button
        type="button"
        data-testid="spoofing-toggle-btn"
        aria-pressed={showSpoofing}
        onClick={() => setShowSpoofing(!showSpoofing)}
        title="Toggle regional GNSS Spoofing / Electronic Warfare (EW) zones"
        className={`map-layer-btn${showSpoofing ? " active-spoof" : ""}`}
      >
        <span>📡</span>
        <span className="label-desktop">
          GNSS / EW{spoofingCount > 0 ? ` (${spoofingCount})` : ""}
        </span>
        <span className="label-mobile">
          EW{spoofingCount > 0 ? ` (${spoofingCount})` : ""}
        </span>
      </button>
      <button
        type="button"
        data-testid="replay-toggle-btn"
        aria-pressed={replayMode}
        onClick={() => setReplayMode(!replayMode)}
        title={replayMode ? "Exit Area Movement Replay" : "Fast-forward replay of vessel movement in the current viewport"}
        className={`map-layer-btn${replayMode ? " active-replay" : ""}`}
      >
        <span>⏩</span>
        <span>Replay</span>
      </button>
    </div>
  );
}

function formatSarPassLabel(scene: SatelliteScene): string {
  const dt = new Date(scene.acquired_at);
  if (Number.isNaN(dt.getTime())) {
    return `${scene.satellite} (${scene.detections_count})`;
  }
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const mon = months[dt.getUTCMonth()];
  const day = dt.getUTCDate();
  const hh = String(dt.getUTCHours()).padStart(2, "0");
  const mm = String(dt.getUTCMinutes()).padStart(2, "0");
  return `${mon} ${day} · ${hh}:${mm}Z (${scene.detections_count})`;
}

export interface SarPassBarProps {
  scenes: SatelliteScene[];
  selectedSceneId: string;
  onSelectScene: (id: string) => void;
  showOverlay: boolean;
  onToggleOverlay: () => void;
  overlayOpacity: number;
  onChangeOpacity: (v: number) => void;
  imageryUnavailable?: boolean;
  imageryUnavailableReason?: string | null;
}

export function SarPassBar({
  scenes,
  selectedSceneId,
  onSelectScene,
  showOverlay,
  onToggleOverlay,
  overlayOpacity,
  onChangeOpacity,
  imageryUnavailable = false,
  imageryUnavailableReason = null,
}: SarPassBarProps) {
  const isAllMode = selectedSceneId === "all";
  const radarDisabled = isAllMode || imageryUnavailable;
  const radarTitle = imageryUnavailable
    ? imageryUnavailableReason === "not_configured"
      ? "Copernicus Sentinel-1 imagery is not configured — cached vessel markers remain visible"
      : imageryUnavailableReason === "quota_exceeded"
        ? "Copernicus processing quota is exhausted — cached vessel markers remain visible"
        : "Copernicus Sentinel-1 imagery service is temporarily unavailable — cached vessel markers remain visible"
    : isAllMode
      ? "Select a specific pass to view raw SAR radar image"
      : "Toggle raw Sentinel-1 SAR radar image";

  return (
    <div
      className="sar-pass-bar"
      data-testid="sar-pass-bar"
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
    >
      <select
        data-testid="sar-scene-select"
        aria-label="Satellite overpass date"
        className="sar-scene-select"
        value={selectedSceneId}
        onChange={(e) => onSelectScene(e.target.value)}
      >
        {scenes.map((scene) => (
          <option key={scene.scene_id} value={scene.scene_id}>
            {formatSarPassLabel(scene)}
          </option>
        ))}
        <option value="all">All 14d (markers only)</option>
      </select>
      <button
        type="button"
        data-testid="sar-overlay-toggle"
        aria-pressed={showOverlay && !radarDisabled}
        disabled={radarDisabled}
        onClick={onToggleOverlay}
        className={`sar-overlay-btn${showOverlay && !radarDisabled ? " active" : ""}`}
        title={radarTitle}
      >
        <span>🛰️</span>
        <span>{imageryUnavailable ? "Radar N/A" : "Radar"}</span>
      </button>
      <input
        type="range"
        min={0.25}
        max={1}
        step={0.05}
        value={overlayOpacity}
        onChange={(e) => onChangeOpacity(parseFloat(e.target.value))}
        aria-label="SAR overlay opacity"
        className="sar-opacity-slider"
        disabled={!showOverlay || radarDisabled}
      />
    </div>
  );
}

