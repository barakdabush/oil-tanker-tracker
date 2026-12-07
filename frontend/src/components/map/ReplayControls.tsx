import React from "react";
import type { VesselReplayResponse } from "@/lib/types";
import {
  REPLAY_DURATION_PRESETS,
  REPLAY_SPEED_PRESETS,
  formatReplayUtc,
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
  currentTimeSec: number;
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
  activeVesselCount: number;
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
  currentTimeSec,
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
  activeVesselCount,
  onLoadViewport,
  onClose,
}: ReplayControlsProps) {
  const hasTimeline = Boolean(replayData && endSec > startSec);

  const handleHoursInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = parseInt(e.target.value, 10);
    if (Number.isNaN(raw)) return;
    onChangeHours(Math.max(1, Math.min(168, raw)));
  };

  return (
    <div
      className="replay-hud"
      data-testid="replay-controls"
      onClick={(e) => e.stopPropagation()}
      onPointerDown={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
    >
      {/* Row 1: Window configuration & current viewport loader */}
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
            min={1}
            max={168}
            value={hours}
            onChange={handleHoursInput}
            className="replay-input replay-input-hours"
            aria-label="Replay duration in hours (1 to 168)"
          />
        </div>

        <div className="replay-config-actions">
          <button
            type="button"
            data-testid="replay-load-btn"
            onClick={onLoadViewport}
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
      {!error && replayData?.truncated && (
        <div className="replay-status-banner replay-status-info">
          Showing top {replayData.vessel_count} moving/active tankers in this area. Zoom in further to inspect every vessel.
        </div>
      )}

      {/* Row 2: Transport, scrubber, speed, and live clock */}
      {hasTimeline && replayData && replayData.vessel_count > 0 && (
        <div className="replay-hud-row replay-hud-transport">
          <div className="replay-transport-btns">
            <button
              type="button"
              data-testid="replay-play-pause"
              onClick={onTogglePlay}
              className={`replay-btn ${isPlaying ? "replay-btn-amber" : "replay-btn-emerald"}`}
              aria-label={isPlaying ? "Pause replay" : "Play replay"}
            >
              {isPlaying ? "⏸ Pause" : "▶ Play"}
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
              className={`replay-chip${loop ? " active" : ""}`}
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
              〰 Tails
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
              value={Math.max(startSec, Math.min(endSec, Math.round(currentTimeSec)))}
              onChange={(e) => onSeek(Number(e.target.value))}
              className="replay-scrubber"
            />
            <div className="replay-clock-row">
              <span className="replay-clock" data-testid="replay-clock">
                {formatReplayUtc(currentTimeSec)}
              </span>
              <span className="replay-vessel-count" data-testid="replay-vessel-count">
                {activeVesselCount} active / {replayData.vessel_count} vessels
              </span>
            </div>
          </div>

          <div className="replay-speed-group">
            <label className="replay-label" htmlFor="replay-speed-select">
              Speed
            </label>
            <select
              id="replay-speed-select"
              data-testid="replay-speed-select"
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
          </div>
        </div>
      )}
    </div>
  );
}
