import type { ReplayPointTuple, VesselReplayTrack } from "@/lib/types";
import { MIN_SPEED_FOR_COURSE_KN, courseOfMovingShip } from "./shipTypes";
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
  /** null = it sent no speed, and there is no next position to tell. */
  moving: boolean | null;
  /** Where the bow points in degrees; null = not known up to this moment. */
  bow: number | null;
}

const MOVING_MIN_KN = 1.5;
// A shorter step can be GPS noise, so it says nothing about the direction
const MIN_TRACK_STEP_KM = 0.3;

const isMoving = (speed: number | null) => (speed == null ? null : speed > MOVING_MIN_KN);

function bearingDeg(from: ReplayPointTuple, to: ReplayPointTuple): number {
  const rad = Math.PI / 180;
  const dLon = (to[2] - from[2]) * rad;
  const y = Math.sin(dLon) * Math.cos(to[1] * rad);
  const x =
    Math.cos(from[1] * rad) * Math.sin(to[1] * rad) - Math.sin(from[1] * rad) * Math.cos(to[1] * rad) * Math.cos(dLon);
  return (Math.atan2(y, x) / rad + 360) % 360;
}

/** Direction of the track from one position to the next; null when the ship lay still or fell silent between them. */
function trackDirection(from: ReplayPointTuple, to: ReplayPointTuple | undefined): number | null {
  if (!to) return null;
  const hours = (to[0] - from[0]) / 3600;
  const km = haversineKm(from[1], from[2], to[1], to[2]);
  if (hours <= 0 || hours * 3600 > MAX_INTERP_GAP_SEC || km < MIN_TRACK_STEP_KM || km > MAX_INTERP_JUMP_KM) return null;
  return km / 1.852 / hours >= MIN_SPEED_FOR_COURSE_KN ? bearingDeg(from, to) : null;
}

const bowsByTrack = new WeakMap<ReplayPointTuple[], (number | null)[]>();

/** The bow at each position: the course while moving, else the track, else the last known direction. */
function trackBows(points: ReplayPointTuple[]): (number | null)[] {
  let bows = bowsByTrack.get(points);
  if (!bows) {
    let last: number | null = null;
    bows = points.map((point, i) => {
      // A ship that says it is stopped is not turned towards its next position
      const track = point[3] != null && point[3] < MIN_SPEED_FOR_COURSE_KN ? null : trackDirection(point, points[i + 1]);
      last = courseOfMovingShip(point[3], point[4]) ?? track ?? last;
      return last;
    });
    bowsByTrack.set(points, bows);
  }
  return bows;
}

function stateAtPoint(points: ReplayPointTuple[], index: number): InterpolatedVesselState {
  const [, lat, lon, speed, course] = points[index];
  return { lat, lon, speed, course, moving: isMoving(speed), bow: trackBows(points)[index] };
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
      return stateAtPoint(pts, 0);
    }
    return null;
  }

  // Target is at or after last fix
  if (idx === pts.length - 1) {
    const last = pts[idx];
    if (targetSec - last[0] <= SINGLE_FIX_VISIBLE_SEC) {
      return stateAtPoint(pts, idx);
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
      return stateAtPoint(pts, idx);
    }
    if (p1[0] - targetSec <= SINGLE_FIX_VISIBLE_SEC) {
      return stateAtPoint(pts, idx + 1);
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
  // A missing speed is not a stop: the distance sailed tells
  const moving = isMoving(p0[3] != null && p1[3] != null ? speed : impliedKnots);
  // Between a stop and the first course under way the ship turns towards that course, the short way round
  const bows = trackBows(pts);
  const bow = bows[idx] == null && !moving ? null : interpolateCourse(bows[idx], bows[idx + 1], ratio);

  return { lat, lon, speed, course, moving, bow };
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

export const REPLAY_MOTION_COLORS = { moving: "#10b981", stopped: "#f59e0b", unknown: "#64748b" };

/** Only what is known of that moment: moving, stopped or no speed sent. A sanctioned ship has a red edge. */
export function getReplayMotionColor({ moving }: InterpolatedVesselState): string {
  if (moving == null) return REPLAY_MOTION_COLORS.unknown;
  return moving ? REPLAY_MOTION_COLORS.moving : REPLAY_MOTION_COLORS.stopped;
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
