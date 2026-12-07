/* Map utility functions and constants */
import type { Vessel } from "@/lib/types";

export const timeLabelMap: Record<number, string> = {
  0: "All",
  168: "1w",
  336: "2w",
};

/** Format an ISO timestamp in explicit UTC (e.g. "Dec 7, 14:16 UTC") to match DB & SAR scene times. */
export function formatUtcDateTime(dateStr?: string | null): string {
  if (!dateStr) return "—";
  const d = new Date(dateStr);
  if (Number.isNaN(d.getTime())) return "—";
  const formatted = d.toLocaleString("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  return `${formatted} UTC`;
}

export const STATE_COLORS: Record<string, string> = {
  // Moving / In Transit -> Green
  in_transit_laden: "#10b981",
  in_transit_ballast: "#10b981",
  // Stationary / Waiting (Port, Anchored, Idle/Drifting) -> Amber
  at_port: "#f59e0b",
  anchored_waiting: "#f59e0b",
  idle_drifting: "#f59e0b",
  // Special Offshore Ops (STS / Floating Storage) -> Purple
  sts_transfer: "#a855f7",
  floating_storage: "#a855f7",
  // Dark / AIS Off -> Red
  dark: "#ef4444",
};

export const STATE_LABELS: Record<string, string> = {
  dark: "Dark (AIS off)",
  sts_transfer: "STS Transfer",
  at_port: "At Port (Berthed)",
  anchored_waiting: "Anchored (Waiting)",
  floating_storage: "Floating Storage",
  in_transit_laden: "In Transit (Laden)",
  in_transit_ballast: "In Transit (Ballast)",
  idle_drifting: "Idle / Drifting",
};

export function getVesselStateKey(v: Vessel): string {
  const hoursSinceLastSeen = v.last_seen
    ? (Date.now() - new Date(v.last_seen).getTime()) / 3600000
    : 999;

  if (hoursSinceLastSeen > 6) return "dark";
  if (v.operational_state && v.operational_state !== "dark" && STATE_COLORS[v.operational_state]) {
    return v.operational_state;
  }
  if ((v.last_speed || 0) <= 1) return "at_port";
  if ((v.draft || 0) > 12) return "in_transit_laden";
  return "in_transit_ballast";
}

export function getVesselColor(v: Vessel): string {
  return STATE_COLORS[getVesselStateKey(v)] || STATE_COLORS.in_transit_ballast;
}

export function getVesselStatus(v: Vessel): string {
  const hoursSinceLastSeen = v.last_seen
    ? (Date.now() - new Date(v.last_seen).getTime()) / 3600000
    : 999;

  if (hoursSinceLastSeen > 24) return "EXTENDED DARK";
  if (hoursSinceLastSeen > 6) return "DARK";
  if (v.operational_state && v.operational_state !== "dark" && STATE_LABELS[v.operational_state]) {
    return STATE_LABELS[v.operational_state];
  }
  if ((v.last_speed || 0) <= 1) return "At Port";
  if ((v.draft || 0) > 12) return "Loaded";
  return "Ballast";
}

export function getCongestionColor(status: string): string {
  if (status === "congested") return "#ef4444";
  if (status === "low") return "#f59e0b";
  return "#10b981";
}

export function geojsonToLeaflet(geojson: any): [number, number][] {
  if (!geojson || geojson.type !== "Polygon" || !geojson.coordinates?.length) return [];
  return geojson.coordinates[0].map((coord: [number, number]) => [coord[1], coord[0]]);
}

export function geojsonMultiPolygonToLeaflet(geojson: any): [number, number][][] {
  if (!geojson || !geojson.coordinates?.length) return [];
  if (geojson.type === "Polygon") {
    return [geojson.coordinates[0].map((coord: [number, number]) => [coord[1], coord[0]])];
  }
  if (geojson.type === "MultiPolygon") {
    return geojson.coordinates
      .filter((poly: any) => Array.isArray(poly) && poly.length > 0)
      .map((poly: any) => poly[0].map((coord: [number, number]) => [coord[1], coord[0]]));
  }
  return [];
}

export function geojsonLineToLeaflet(geojson: any): [number, number][] {
  if (!geojson || geojson.type !== "LineString" || !geojson.coordinates?.length) return [];
  return geojson.coordinates.map((coord: [number, number]) => [coord[1], coord[0]]);
}

export function trailColor(idx: number, total: number): string {
  const t = total <= 1 ? 1 : idx / (total - 1);
  const r = Math.round(0 + t * 6);       // 0 -> 6
  const g = Math.round(100 + t * 82);    // 100 -> 182
  const b = Math.round(255);             // 255
  return `rgb(${r},${g},${b})`;
}

export const TRAIL_BREAK_DISTANCE_KM = 1500;

export function haversineKm(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
  return 2 * 6371 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, a))));
}

/** Split a chronological trail into contiguous segments whenever consecutive points exceed maxGapKm. */
export function splitTrailSegments<T extends { latitude: number; longitude: number }>(
  points: T[],
  maxGapKm: number = TRAIL_BREAK_DISTANCE_KM
): T[][] {
  if (points.length === 0) return [];
  const segments: T[][] = [[points[0]]];
  for (let i = 1; i < points.length; i++) {
    const prev = points[i - 1];
    const curr = points[i];
    if (haversineKm(prev.latitude, prev.longitude, curr.latitude, curr.longitude) > maxGapKm) {
      segments.push([curr]);
    } else {
      segments[segments.length - 1].push(curr);
    }
  }
  return segments;
}

export function kmToNauticalMiles(km: number): number {
  return km / 1.852;
}

export function formatDistanceNm(km: number): string {
  const nm = kmToNauticalMiles(km);
  if (nm < 10) return `${nm.toFixed(2)} NM`;
  if (nm < 100) return `${nm.toFixed(1)} NM`;
  return `${Math.round(nm).toLocaleString("en-US")} NM`;
}

export function formatDistanceKm(km: number): string {
  if (km < 10) return `${km.toFixed(2)} km`;
  if (km < 100) return `${km.toFixed(1)} km`;
  return `${Math.round(km).toLocaleString("en-US")} km`;
}


/** Dedicated STS pair colours (distinct from normal vessel/trail colours). */
export const STS_COLOR_A = "#f97316";
export const STS_COLOR_B = "#d946ef";
export const STS_COLOR_CONTACT = "#22d3ee";
export const STS_COLOR_CONTACT_GLOW = "#06b6d4";
export const STS_COLOR_CONTACT_CASING = "#083344";

export const STS_CLOSE_CONTACT_ENTER_M = 75;
export const STS_CLOSE_CONTACT_EXIT_M = 120;
export const STS_CONTACT_MAX_INTERP_GAP_MS = 3 * 3600_000;
export const STS_CONTACT_MAX_INTERP_JUMP_KM = 25;
export const STS_CONTACT_MAX_STEP_KM = 3;

export interface STSContactPointInput {
  latitude: number;
  longitude: number;
  time: string;
}

export interface STSContactSegment {
  coordsA: [number, number][];
  coordsB: [number, number][];
  midpoints: [number, number][];
  startMs: number;
  endMs: number;
  minDistanceM: number;
}

export interface STSContactSinglePoint {
  midpoint: [number, number];
  timeMs: number;
  distanceM: number;
}

export interface STSContactAnalysis {
  segments: STSContactSegment[];
  singlePoints: STSContactSinglePoint[];
  minDistanceM: number | null;
  contactDurationMin: number;
}

export interface STSContactOptions {
  enterM?: number;
  exitM?: number;
  maxInterpGapMs?: number;
  maxInterpJumpKm?: number;
  maxStepKm?: number;
}

interface NormalizedSTSPosition {
  ms: number;
  lat: number;
  lon: number;
}

function normalizeTrackPositions(positions: STSContactPointInput[]): NormalizedSTSPosition[] {
  const valid: NormalizedSTSPosition[] = [];
  for (const p of positions) {
    if (
      p == null ||
      !Number.isFinite(p.latitude) ||
      !Number.isFinite(p.longitude) ||
      (Math.abs(p.latitude) <= 0.001 && Math.abs(p.longitude) <= 0.001)
    ) {
      continue;
    }
    const ms = Date.parse(p.time);
    if (!Number.isFinite(ms)) continue;
    valid.push({ ms, lat: p.latitude, lon: p.longitude });
  }
  valid.sort((a, b) => a.ms - b.ms);
  const deduped: NormalizedSTSPosition[] = [];
  for (const item of valid) {
    if (deduped.length > 0 && deduped[deduped.length - 1].ms === item.ms) {
      deduped[deduped.length - 1] = item;
    } else {
      deduped.push(item);
    }
  }
  return deduped;
}

function interpolateTrackAt(
  pts: NormalizedSTSPosition[],
  tMs: number,
  maxGapMs: number,
  maxJumpKm: number
): [number, number] | null {
  if (pts.length === 0 || tMs < pts[0].ms || tMs > pts[pts.length - 1].ms) {
    return null;
  }
  let lo = 0;
  let hi = pts.length - 1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (pts[mid].ms <= tMs) {
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  const idx = hi;
  if (idx < 0) return null;
  if (pts[idx].ms === tMs) {
    return [pts[idx].lat, pts[idx].lon];
  }
  if (idx + 1 >= pts.length) return null;
  const p0 = pts[idx];
  const p1 = pts[idx + 1];
  const dt = p1.ms - p0.ms;
  if (dt <= 0 || dt > maxGapMs) return null;
  if (haversineKm(p0.lat, p0.lon, p1.lat, p1.lon) > maxJumpKm) return null;
  const frac = (tMs - p0.ms) / dt;
  return [p0.lat + frac * (p1.lat - p0.lat), p0.lon + frac * (p1.lon - p0.lon)];
}

export function computeSTSCloseContact(
  positionsA: STSContactPointInput[],
  positionsB: STSContactPointInput[],
  options: STSContactOptions = {}
): STSContactAnalysis {
  const enterM = options.enterM ?? STS_CLOSE_CONTACT_ENTER_M;
  const exitM = options.exitM ?? STS_CLOSE_CONTACT_EXIT_M;
  const maxInterpGapMs = options.maxInterpGapMs ?? STS_CONTACT_MAX_INTERP_GAP_MS;
  const maxInterpJumpKm = options.maxInterpJumpKm ?? STS_CONTACT_MAX_INTERP_JUMP_KM;
  const maxStepKm = options.maxStepKm ?? STS_CONTACT_MAX_STEP_KM;

  const ptsA = normalizeTrackPositions(positionsA);
  const ptsB = normalizeTrackPositions(positionsB);
  if (ptsA.length === 0 || ptsB.length === 0) {
    return { segments: [], singlePoints: [], minDistanceM: null, contactDurationMin: 0 };
  }

  const overlapStart = Math.max(ptsA[0].ms, ptsB[0].ms);
  const overlapEnd = Math.min(ptsA[ptsA.length - 1].ms, ptsB[ptsB.length - 1].ms);
  if (overlapStart > overlapEnd) {
    return { segments: [], singlePoints: [], minDistanceM: null, contactDurationMin: 0 };
  }

  const timeSet = new Set<number>();
  for (const p of ptsA) {
    if (p.ms >= overlapStart && p.ms <= overlapEnd) timeSet.add(p.ms);
  }
  for (const p of ptsB) {
    if (p.ms >= overlapStart && p.ms <= overlapEnd) timeSet.add(p.ms);
  }
  const times = Array.from(timeSet).sort((a, b) => a - b);

  interface ChunkAccumulator {
    coordsA: [number, number][];
    coordsB: [number, number][];
    midpoints: [number, number][];
    startMs: number;
    endMs: number;
    minDistanceM: number;
  }

  const chunks: ChunkAccumulator[] = [];
  let current: ChunkAccumulator | null = null;
  let inContact = false;
  let overallMinDistM: number | null = null;

  const flushChunk = () => {
    if (current && current.midpoints.length > 0) {
      chunks.push(current);
    }
    current = null;
  };

  for (const t of times) {
    const posA = interpolateTrackAt(ptsA, t, maxInterpGapMs, maxInterpJumpKm);
    const posB = interpolateTrackAt(ptsB, t, maxInterpGapMs, maxInterpJumpKm);
    if (posA && posB) {
      const distM = haversineKm(posA[0], posA[1], posB[0], posB[1]) * 1000;
      overallMinDistM = overallMinDistM === null ? distM : Math.min(overallMinDistM, distM);
      const isClose = inContact ? distM <= exitM : distM <= enterM;
      if (isClose) {
        const mid: [number, number] = [(posA[0] + posB[0]) / 2, (posA[1] + posB[1]) / 2];
        if (current) {
          const lastMid = current.midpoints[current.midpoints.length - 1];
          if (haversineKm(lastMid[0], lastMid[1], mid[0], mid[1]) > maxStepKm) {
            flushChunk();
          }
        }
        if (!current) {
          current = {
            coordsA: [posA],
            coordsB: [posB],
            midpoints: [mid],
            startMs: t,
            endMs: t,
            minDistanceM: distM,
          };
        } else {
          current.coordsA.push(posA);
          current.coordsB.push(posB);
          current.midpoints.push(mid);
          current.endMs = t;
          current.minDistanceM = Math.min(current.minDistanceM, distM);
        }
        inContact = true;
        continue;
      }
    }
    inContact = false;
    flushChunk();
  }
  flushChunk();

  const segments: STSContactSegment[] = [];
  const singlePoints: STSContactSinglePoint[] = [];
  for (const chunk of chunks) {
    if (chunk.midpoints.length >= 2) {
      segments.push(chunk);
    } else if (chunk.midpoints.length === 1) {
      singlePoints.push({
        midpoint: chunk.midpoints[0],
        timeMs: chunk.startMs,
        distanceM: chunk.minDistanceM,
      });
    }
  }

  const contactDurationMin = Math.round(
    segments.reduce((sum, s) => sum + Math.max(0, s.endMs - s.startMs) / 60000, 0)
  );

  return {
    segments,
    singlePoints,
    minDistanceM: overallMinDistM,
    contactDurationMin,
  };
}

