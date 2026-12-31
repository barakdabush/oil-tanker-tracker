import React, { useEffect, useState } from "react";
import Link from "next/link";
import type { ChokepointReplay } from "@/lib/types";
import { INWARD_COLOR, OUTWARD_COLOR, formatDay } from "../chokepoints/traffic";
import type { ReplayClockBridge } from "../map/ReplayLayer";
import { REPLAY_SPEED_PRESETS, formatReplayUtc } from "../map/replayUtils";

interface StraitReplayPanelProps {
  replay: ChokepointReplay | null;
  failed: boolean;
  /** Some ships are drawn where they were not heard. */
  hasEstimates: boolean;
  day: string | null;
  clock: ReplayClockBridge;
  isPlaying: boolean;
  onTogglePlay: () => void;
  speed: number;
  onChangeSpeed: (speed: number) => void;
}

function Counter({ label, count, total, color, testId }: { label: string; count: number; total: number; color: string; testId: string }) {
  return (
    <div className="strait-counter" style={{ borderColor: color }} data-testid={testId}>
      <div>
        <strong style={{ color }}>{count}</strong>
        <span> / {total}</span>
      </div>
      <div>{label}</div>
    </div>
  );
}

/** The two counters, the clock and what the count leaves out. */
export default function StraitReplayPanel(props: StraitReplayPanelProps) {
  const { replay, failed, hasEstimates, day, clock, isPlaying, onTogglePlay, speed, onChangeSpeed } = props;
  const [sec, setSec] = useState(clock.currentSec);

  useEffect(() => {
    clock.listeners.add(setSec);
    setSec(clock.currentSec);
    return () => {
      clock.listeners.delete(setSec);
    };
  }, [clock, replay]);

  const close = (
    <Link href="/analytics" className="replay-btn replay-btn-ghost" aria-label="Close the replay">
      ✕
    </Link>
  );
  if (!replay) {
    return (
      <div className="strait-replay-panel">
        <div className="strait-replay-title">
          <span>{failed ? "The replay could not be loaded." : "Loading…"}</span>
          {close}
        </div>
      </div>
    );
  }

  const passages = replay.passages.map((p) => ({ ...p, at: Date.parse(p.passed_at) / 1000 }));
  const passed = passages.filter((p) => p.at <= sec);
  const count = (list: typeof passages, inward: boolean) => list.filter((p) => p.inward === inward).length;
  const last = passed.at(-1);
  const lastName = last && (replay.vessels.find((v) => v.mmsi === last.mmsi)?.name || `MMSI ${last.mmsi}`);
  const inwardLabel = replay.inward_label ?? "in";
  const outwardLabel = replay.outward_label ?? "out";

  return (
    <div className="strait-replay-panel">
      <div className="strait-replay-title">
        <span>
          <strong>{replay.name}</strong> · {day ? `${formatDay(day)} (UTC)` : "last 24 hours"}
        </span>
        {close}
      </div>
      <div className="strait-counters">
        <Counter testId="count-inward" label={inwardLabel} count={count(passed, true)} total={count(passages, true)} color={INWARD_COLOR} />
        <Counter testId="count-outward" label={outwardLabel} count={count(passed, false)} total={count(passages, false)} color={OUTWARD_COLOR} />
      </div>
      {passages.length === 0 ? (
        <div>No ship was counted in this time.</div>
      ) : (
        <>
          <div className="strait-replay-transport">
            <button type="button" className="replay-btn replay-btn-primary" onClick={onTogglePlay} aria-label={isPlaying ? "Pause replay" : "Play replay"}>
              {isPlaying ? "⏸" : "▶"}
            </button>
            <input
              type="range"
              className="replay-scrubber"
              aria-label="Replay timeline"
              data-testid="replay-scrubber"
              min={Math.floor(Date.parse(replay.start_time) / 1000)}
              max={Math.ceil(Date.parse(replay.end_time) / 1000)}
              value={Math.round(sec)}
              onChange={(e) => clock.seekTo?.(Number(e.target.value))}
            />
            <select aria-label="Playback speed" className="replay-input" value={speed} onChange={(e) => onChangeSpeed(Number(e.target.value))}>
              {REPLAY_SPEED_PRESETS.map((preset) => (
                <option key={preset.simSecPerRealSec} value={preset.simSecPerRealSec}>
                  {preset.label}
                </option>
              ))}
            </select>
          </div>
          <div className="replay-clock">{formatReplayUtc(sec)}</div>
          <div data-testid="last-passage">
            {last
              ? `Last: ${lastName}, ${last.inward ? inwardLabel : outwardLabel}` +
                (last.silence_hours >= 1 ? ` · not heard for ${Math.round(last.silence_hours)} h, so the time is an estimate` : "")
              : "No ship has passed yet."}
          </div>
        </>
      )}
      {hasEstimates && (
        <div className="strait-replay-note" data-testid="estimate-note">
          A faint ship was not heard then, so its place is an estimate. The dashed line is its likely way.
        </div>
      )}
      <div className="strait-replay-note">
        {replay.few_heard && <span className="strait-replay-warning">We heard few ships here then. </span>}
        Only tankers heard on both sides of the yellow line count, so these are at least the ships that passed.
      </div>
    </div>
  );
}
