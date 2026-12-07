import type { ReplayPointTuple, VesselReplayTrack } from "@/lib/types";
import { haversineKm } from "./utils";

/** Maximum time gap (seconds) across which we interpolate a vessel smoothly (6 hours). */
export const MAX_INTERP_GAP_SEC = 6 * 3600;
/** Maximum spatial jump (km) across which we interpolate a vessel smoothly. */
export const MAX_INTERP_JUMP_KM = 150;
/** Visibility window (seconds) around an isolated fix (no interpolation partner). */
export const SINGLE_FIX_VISIBLE_SEC = 45 * 60;

export const REPLAY_SPEED_PRESETS: Array<{ label: string; simSecPerRealSec: number }> = [
  { label: "15m/s", simSecPerRealSec: 900 },
  { label: "30m/s", simSecPerRealSec: 1800 },
  { label: "1h/s", simSecPerRealSec: 3600 },
  { label: "3h/s", simSecPerRealSec: 10800 },
  { label: "6h/s", simSecPerRealSec: 21600 },
  { label: "12h/s", simSecPerRealSec: 43200 },
];

export const REPLAY_DURATION_PRESETS: Array<{ label: string; hours: number }> = [
  { label: "6h", hours: 6 },
  { label: "12h", hours: 12 },
  { label: "24h", hours: 24 },
  { label: "48h", hours: 48 },
  { label: "72h", hours: 72 },
  { label: "7d", hours: 168 },
];

export interface InterpolatedVesselState {
  lat: number;
  lon: number;
  speed: number | null;
  course: number | null;
  moving: boolean;
}

function interpolateCourse(c0: number | null, c1: number | null, ratio: number): number | null {
  if (c0 == null && c1 == null) return null;
  if (c0 == null) return c1;
  if (c1 == null) return c0;
  let delta = ((c1 - c0 + 540) % 360) - 180;
  if (delta < -180) delta += 360;
  return (c0 + delta * ratio + 360) % 360;
}

function interpolateLon(lon0: number, lon1: number, ratio: number): number {
  let diff = lon1 - lon0;
  if (diff > 180) diff -= 360;
  if (diff < -180) diff += 360;
  let lon = lon0 + diff * ratio;
  if (lon > 180) lon -= 360;
  if (lon < -180) lon += 360;
  return lon;
}

/**
 * Binary-search the last index with `points[idx][0] <= targetSec`.
 * Returns -1 if all points are strictly after `targetSec`.
 */
function findFloorIndex(points: ReplayPointTuple[], targetSec: number): number {
  let lo = 0;
  let hi = points.length - 1;
  let ans = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid][0] <= targetSec) {
      ans = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return ans;
}

/**
 * Compute interpolated vessel position & kinematics at `targetSec` (Unix epoch seconds).
 * Returns `null` when the vessel is outside its active reporting window or inside a dark gap.
 */
export function interpolateTrackAt(
  track: VesselReplayTrack,
  targetSec: number
): InterpolatedVesselState | null {
  const pts = track.points;
  if (!pts || pts.length === 0) return null;

  const idx = findFloorIndex(pts, targetSec);

  // Target is before first fix
  if (idx === -1) {
    const first = pts[0];
    if (first[0] - targetSec <= SINGLE_FIX_VISIBLE_SEC) {
      const spd = first[3];
      return {
        lat: first[1],
        lon: first[2],
        speed: spd,
        course: first[4],
        moving: spd != null && spd > 1.5,
      };
    }
    return null;
  }

  // Target is at or after last fix
  if (idx === pts.length - 1) {
    const last = pts[idx];
    if (targetSec - last[0] <= SINGLE_FIX_VISIBLE_SEC) {
      const spd = last[3];
      return {
        lat: last[1],
        lon: last[2],
        speed: spd,
        course: last[4],
        moving: spd != null && spd > 1.5,
      };
    }
    return null;
  }

  const p0 = pts[idx];
  const p1 = pts[idx + 1];
  const dt = p1[0] - p0[0];
  const distKm = haversineKm(p0[1], p0[2], p1[1], p1[2]);

  // Break interpolation across dark gaps or sudden spatial jumps
  if (dt <= 0 || dt > MAX_INTERP_GAP_SEC || distKm > MAX_INTERP_JUMP_KM) {
    if (targetSec - p0[0] <= SINGLE_FIX_VISIBLE_SEC) {
      return {
        lat: p0[1],
        lon: p0[2],
        speed: p0[3],
        course: p0[4],
        moving: p0[3] != null && p0[3] > 1.5,
      };
    }
    if (p1[0] - targetSec <= SINGLE_FIX_VISIBLE_SEC) {
      return {
        lat: p1[1],
        lon: p1[2],
        speed: p1[3],
        course: p1[4],
        moving: p1[3] != null && p1[3] > 1.5,
      };
    }
    return null;
  }

  const ratio = Math.max(0, Math.min(1, (targetSec - p0[0]) / dt));
  const lat = p0[1] + (p1[1] - p0[1]) * ratio;
  const lon = interpolateLon(p0[2], p1[2], ratio);
  const speed =
    p0[3] != null && p1[3] != null
      ? p0[3] + (p1[3] - p0[3]) * ratio
      : (p0[3] ?? p1[3]);
  const course = interpolateCourse(p0[4], p1[4], ratio);
  const impliedKnots = dt > 0 ? (distKm / 1.852) / (dt / 3600) : 0;
  const moving = (speed != null ? speed > 1.5 : impliedKnots > 1.5);

  return { lat, lon, speed, course, moving };
}

/**
 * Extract contiguous wake-tail polyline segments for `[targetSec - tailSeconds, targetSec]`,
 * ending at the vessel's interpolated position at `targetSec`.
 */
export function extractWakeTail(
  track: VesselReplayTrack,
  targetSec: number,
  tailSeconds: number,
  currentState: InterpolatedVesselState | null
): [number, number][][] {
  if (!currentState || tailSeconds <= 0) return [];
  const pts = track.points;
  if (!pts || pts.length < 2) return [];

  const tailStart = targetSec - tailSeconds;
  const endIdx = findFloorIndex(pts, targetSec);
  if (endIdx < 0) return [];

  // Walk backwards from endIdx while inside the tail window and without crossing dark gaps
  const segment: [number, number][] = [[currentState.lat, currentState.lon]];
  let prevLat = currentState.lat;
  let prevLon = currentState.lon;
  let prevTime = targetSec;

  for (let i = endIdx; i >= 0; i--) {
    const pt = pts[i];
    const dt = prevTime - pt[0];
    const distKm = haversineKm(prevLat, prevLon, pt[1], pt[2]);
    if (dt > MAX_INTERP_GAP_SEC || distKm > MAX_INTERP_JUMP_KM || Math.abs(prevLon - pt[2]) > 180) {
      break;
    }

    if (pt[0] >= tailStart) {
      segment.push([pt[1], pt[2]]);
      prevLat = pt[1];
      prevLon = pt[2];
      prevTime = pt[0];
    } else {
      // Interpolate exact tailStart anchor on the edge [pt, nextPt]
      const span = prevTime - pt[0];
      if (span > 0) {
        const r = Math.max(0, Math.min(1, (tailStart - pt[0]) / span));
        const anchorLat = pt[1] + (prevLat - pt[1]) * r;
        const anchorLon = interpolateLon(pt[2], prevLon, r);
        segment.push([anchorLat, anchorLon]);
      }
      break;
    }
  }

  if (segment.length < 2) return [];
  segment.reverse();
  return [segment];
}

export function getReplayMarkerColor(
  track: VesselReplayTrack,
  state: InterpolatedVesselState
): string {
  if (track.is_sanctioned) return "#ef4444";
  if (state.moving) return "#10b981";
  return "#f59e0b";
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function formatReplayUtc(epochSec: number): string {
  const d = new Date(epochSec * 1000);
  if (Number.isNaN(d.getTime())) return "—";
  const mon = MONTHS[d.getUTCMonth()];
  const day = String(d.getUTCDate()).padStart(2, "0");
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${mon} ${day} · ${hh}:${mm} UTC`;
}

/** Format a Date as `YYYY-MM-DD` in UTC for `<input type="date">`. */
export function toUtcDateInputValue(d: Date): string {
  const yyyy = d.getUTCFullYear();
  const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
  const dd = String(d.getUTCDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

/** Format a Date as `HH:00` in UTC for `<input type="time">`. */
export function toUtcTimeInputValue(d: Date): string {
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${hh}:${mm}`;
}

/** Parse UTC date (`YYYY-MM-DD`) and time (`HH:MM`) strings into an ISO UTC string. */
export function buildUtcStartIso(dateStr: string, timeStr: string): string | null {
  if (!dateStr) return null;
  const cleanTime = timeStr && /^\d{2}:\d{2}/.test(timeStr) ? timeStr.slice(0, 5) : "00:00";
  const iso = `${dateStr}T${cleanTime}:00Z`;
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return null;
  return new Date(parsed).toISOString();
}
