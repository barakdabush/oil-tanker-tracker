import React, { useEffect, useMemo, useState } from "react";
import type { VesselReplayResponse } from "@/lib/types";
import type { ReplayClockBridge } from "./ReplayLayer";
import {
  REPLAY_DURATION_PRESETS,
  REPLAY_SPEED_PRESETS,
  formatReplayUtc,
  toUtcDateInputValue,
} from "./replayUtils";

export interface ReplayControlsProps {
  startDate: string;
  onChangeStartDate: (val: string) => void;
  startTime: string;
  onChangeStartTime: (val: string) => void;
  hours: number;
  onChangeHours: (val: number) => void;
  loading: boolean;
  error: string | null;
  replayData: VesselReplayResponse | null;
  clockBridge: ReplayClockBridge;
  startSec: number;
  endSec: number;
  isPlaying: boolean;
  onTogglePlay: () => void;
  onRestart: () => void;
  onSeek: (sec: number) => void;
  speedSecPerSec: number;
  onChangeSpeed: (val: number) => void;
  loop: boolean;
  onToggleLoop: () => void;
  showWakeTails: boolean;
  onToggleWakeTails: () => void;
  hideSpoofed: boolean;
  onToggleHideSpoofed: () => void;
  focusMmsi: number | null;
  onChangeFocusMmsi: (mmsi: number | null) => void;
  onLoadViewport: () => void;
  onClose: () => void;
}

export function ReplayControls({
  startDate,
  onChangeStartDate,
  startTime,
  onChangeStartTime,
  hours,
  onChangeHours,
  loading,
  error,
  replayData,
  clockBridge,
  startSec,
  endSec,
  isPlaying,
  onTogglePlay,
  onRestart,
  onSeek,
  speedSecPerSec,
  onChangeSpeed,
  loop,
  onToggleLoop,
  showWakeTails,
  onToggleWakeTails,
  hideSpoofed,
  onToggleHideSpoofed,
  focusMmsi,
  onChangeFocusMmsi,
  onLoadViewport,
  onClose,
}: ReplayControlsProps) {
  const [displaySec, setDisplaySec] = useState(clockBridge.currentSec || startSec);
  const [activeVesselCount, setActiveVesselCount] = useState(clockBridge.activeCount);
  const [hoursDraft, setHoursDraft] = useState(String(hours));
  const [configOpen, setConfigOpen] = useState(true);

  const sortedVessels = useMemo(
    () =>
      [...(replayData?.vessels ?? [])].sort((a, b) =>
        (a.name || `MMSI ${a.mmsi}`).localeCompare(b.name || `MMSI ${b.mmsi}`)
      ),
    [replayData]
  );
  const todayUtc = toUtcDateInputValue(new Date());
  const hasTimeline = Boolean(replayData && replayData.vessel_count > 0 && endSec > startSec);

  // Sync draft string when parent hours changes via quick preset chips
  useEffect(() => {
    setHoursDraft(String(hours));
  }, [hours]);

  // Subscribe to throttled (~10 Hz) clock ticks from ReplayLayer without re-rendering MapView
  useEffect(() => {
    const handler = (sec: number, active: number) => {
      setDisplaySec(sec);
      setActiveVesselCount(active);
    };
    clockBridge.listeners.add(handler);
    setDisplaySec(clockBridge.currentSec || startSec);
    setActiveVesselCount(clockBridge.activeCount);
    return () => {
      clockBridge.listeners.delete(handler);
    };
  }, [clockBridge, startSec]);

  // On mobile viewports, auto-collapse the config drawer once tracks load so the map stays unobstructed
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (error || !hasTimeline) {
      setConfigOpen(true);
    } else if (window.innerWidth <= 768) {
      setConfigOpen(false);
    }
  }, [hasTimeline, error]);

  const commitHoursDraft = () => {
    const parsed = parseInt(hoursDraft, 10);
    if (Number.isNaN(parsed)) {
      setHoursDraft(String(hours));
      return;
    }
    const clamped = Math.max(1, Math.min(168, parsed));
    onChangeHours(clamped);
    setHoursDraft(String(clamped));
  };

  const handleHoursChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const val = e.target.value;
    setHoursDraft(val);
    const parsed = parseInt(val, 10);
    if (!Number.isNaN(parsed) && parsed >= 1 && parsed <= 168) {
      onChangeHours(parsed);
    }
  };

  return (
    <div
      className="replay-hud"
      data-testid="replay-controls"
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
    >
      {/* Row 1: Window configuration & current viewport loader (collapsible on mobile once playing) */}
      {(configOpen || !hasTimeline) && (
        <div className="replay-hud-row replay-hud-config">
          <div className="replay-hud-title">
            <span className="replay-live-dot" />
            <span>Area Replay</span>
          </div>

          <div className="replay-input-group">
            <label className="replay-label" htmlFor="replay-start-date">
              Start (UTC)
            </label>
            <input
              id="replay-start-date"
              data-testid="replay-start-date"
              type="date"
              max={todayUtc}
              value={startDate}
              onChange={(e) => onChangeStartDate(e.target.value)}
              className="replay-input"
            />
            <input
              id="replay-start-time"
              data-testid="replay-start-time"
              type="time"
              value={startTime}
              onChange={(e) => onChangeStartTime(e.target.value)}
              className="replay-input replay-input-time"
            />
          </div>

          <div className="replay-input-group">
            <label className="replay-label" htmlFor="replay-hours-input">
              Hours
            </label>
            <div className="replay-duration-chips">
              {REPLAY_DURATION_PRESETS.map((preset) => (
                <button
                  key={preset.hours}
                  type="button"
                  data-testid={`replay-dur-${preset.hours}`}
                  onClick={() => onChangeHours(preset.hours)}
                  className={`replay-chip${hours === preset.hours ? " active" : ""}`}
                >
                  {preset.label}
                </button>
              ))}
            </div>
            <input
              id="replay-hours-input"
              data-testid="replay-hours-input"
              type="number"
              inputMode="numeric"
              min={1}
              max={168}
              value={hoursDraft}
              onChange={handleHoursChange}
              onBlur={commitHoursDraft}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  commitHoursDraft();
                  onLoadViewport();
                }
              }}
              className="replay-input replay-input-hours"
              aria-label="Replay duration in hours (1 to 168)"
            />
          </div>

          <div className="replay-config-actions">
            <button
              type="button"
              data-testid="replay-load-btn"
              onClick={() => {
                commitHoursDraft();
                onLoadViewport();
              }}
              disabled={loading}
              className="replay-btn replay-btn-primary"
              title="Load historical tanker tracks for the current map viewport"
            >
              {loading ? "Loading..." : replayData ? "↻ Refresh View" : "Load Current View"}
            </button>
            <button
              type="button"
              data-testid="replay-exit-btn"
              onClick={onClose}
              className="replay-btn replay-btn-ghost"
              title="Exit Replay Mode and return to live map"
              aria-label="Exit Replay Mode"
            >
              ✕ Exit
            </button>
          </div>
        </div>
      )}

      {/* Inline error / info banner */}
      {error && (
        <div className="replay-status-banner replay-status-error" data-testid="replay-error">
          {error}
        </div>
      )}
      {!error && replayData && replayData.vessel_count === 0 && (
        <div className="replay-status-banner replay-status-info" data-testid="replay-empty">
          No commercial tanker tracks recorded in this viewport for the selected window. Try panning/zooming or picking another date.
        </div>
      )}
      {!error && replayData?.truncated && configOpen && (
        <div className="replay-status-banner replay-status-info">
          Showing top {replayData.vessel_count} moving/active tankers in this area. Zoom in further to inspect every vessel.
        </div>
      )}
      {!error && hideSpoofed && (replayData?.spoofed_points_filtered ?? 0) > 0 && (
        <div className="replay-status-banner replay-status-info" data-testid="replay-spoof-filtered">
          🛡 Filtered {replayData?.spoofed_points_filtered} GNSS-spoofed fixes from playback.
        </div>
      )}

      {/* Row 2: Transport, scrubber, speed, and live clock */}
      {hasTimeline && replayData && (
        <div className={`replay-hud-row replay-hud-transport${!configOpen ? " replay-hud-transport-compact" : ""}`}>
          <div className="replay-transport-btns">
            <button
              type="button"
              data-testid="replay-play-pause"
              onClick={onTogglePlay}
              className={`replay-btn ${isPlaying ? "replay-btn-amber" : "replay-btn-emerald"}`}
              aria-label={isPlaying ? "Pause replay" : "Play replay"}
            >
              {isPlaying ? "⏸" : "▶"}
              <span className="replay-btn-label">{isPlaying ? "Pause" : "Play"}</span>
            </button>
            <button
              type="button"
              data-testid="replay-restart"
              onClick={onRestart}
              className="replay-btn replay-btn-ghost"
              title="Jump to start of window"
              aria-label="Restart replay"
            >
              ⏮
            </button>
            <button
              type="button"
              data-testid="replay-loop-toggle"
              aria-pressed={loop}
              onClick={onToggleLoop}
              className={`replay-chip replay-hide-xs${loop ? " active" : ""}`}
              title="Loop playback continuously"
            >
              🔁 Loop
            </button>
            <button
              type="button"
              data-testid="replay-tails-toggle"
              aria-pressed={showWakeTails}
              onClick={onToggleWakeTails}
              className={`replay-chip${showWakeTails ? " active" : ""}`}
              title="Toggle vessel wake trails"
            >
              〰 <span className="replay-btn-label">Tails</span>
            </button>
            <button
              type="button"
              data-testid="replay-hide-spoofed-toggle"
              aria-pressed={hideSpoofed}
              onClick={onToggleHideSpoofed}
              className={`replay-chip${hideSpoofed ? " active" : ""}`}
              title="Filter out GNSS spoofing-sink starburst fixes and impossible-speed (>35 kn) glitches"
            >
              🛡 <span className="replay-btn-label">Hide Spoofed</span>
            </button>
          </div>

          <div className="replay-scrubber-wrap">
            <input
              type="range"
              data-testid="replay-scrubber"
              aria-label="Replay timeline"
              min={startSec}
              max={endSec}
              step={60}
              value={Math.max(startSec, Math.min(endSec, Math.round(displaySec)))}
              onChange={(e) => onSeek(Number(e.target.value))}
              className="replay-scrubber"
            />
            <div className="replay-clock-row">
              <span className="replay-clock" data-testid="replay-clock">
                {formatReplayUtc(displaySec)}
              </span>
              <span className="replay-vessel-count" data-testid="replay-vessel-count">
                {activeVesselCount} / {focusMmsi != null ? 1 : replayData.vessel_count} vessels
              </span>
            </div>
          </div>

          <div className="replay-input-group">
            <select
              data-testid="replay-focus-select"
              aria-label="Focus on a single vessel"
              title="Show only one vessel and hide the rest"
              value={focusMmsi ?? ""}
              onChange={(e) => onChangeFocusMmsi(e.target.value === "" ? null : Number(e.target.value))}
              className="replay-input"
              style={{ maxWidth: 180 }}
            >
              <option value="">All vessels</option>
              {sortedVessels.map((v) => (
                <option key={v.mmsi} value={v.mmsi}>
                  {v.name || `MMSI ${v.mmsi}`}
                </option>
              ))}
            </select>
            {focusMmsi != null && (
              <button
                type="button"
                data-testid="replay-focus-clear"
                onClick={() => onChangeFocusMmsi(null)}
                className="replay-chip active"
                title="Show all vessels again"
              >
                ✕ Focus
              </button>
            )}
          </div>

          <div className="replay-speed-group">
            <select
              id="replay-speed-select"
              data-testid="replay-speed-select"
              aria-label="Playback speed"
              value={speedSecPerSec}
              onChange={(e) => onChangeSpeed(Number(e.target.value))}
              className="replay-input replay-speed-select"
            >
              {REPLAY_SPEED_PRESETS.map((s) => (
                <option key={s.simSecPerRealSec} value={s.simSecPerRealSec}>
                  {s.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              data-testid="replay-config-toggle"
              aria-expanded={configOpen}
              onClick={() => setConfigOpen((v) => !v)}
              className={`replay-btn replay-btn-ghost replay-config-toggle${configOpen ? " active" : ""}`}
              title={configOpen ? "Hide date & area settings" : "Edit date, hours, or refresh viewport"}
              aria-label="Toggle replay window settings"
            >
              ⚙
            </button>
            {!configOpen && (
              <button
                type="button"
                data-testid="replay-exit-compact-btn"
                onClick={onClose}
                className="replay-btn replay-btn-ghost"
                title="Exit Replay Mode"
                aria-label="Exit Replay Mode"
              >
                ✕
              </button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
