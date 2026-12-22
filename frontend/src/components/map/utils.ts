/* Map utility functions and constants */
import type { Vessel, Port } from "@/lib/types";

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
  in_transit_unknown: "#10b981",
  // At Berth / Terminal (Load/Unload) -> Sky Blue (matches /ports)
  at_port: "#38bdf8",
  // Anchored Queue Wait / Idle Drifting -> Amber
  anchored_waiting: "#f59e0b",
  idle_drifting: "#f59e0b",
  // Special Offshore Ops (STS / Floating Storage) -> Purple
  sts_transfer: "#a855f7",
  floating_storage: "#a855f7",
  // Dark / AIS Off -> Red
  dark: "#ef4444",
  // Silent outside our AIS coverage (not evidence of AIS off) -> Slate
  out_of_range: "#64748b",
};

export const STATE_LABELS: Record<string, string> = {
  dark: "Dark (AIS off)",
  out_of_range: "Out of AIS Range",
  sts_transfer: "STS Transfer",
  at_port: "At Berth (Port)",
  anchored_waiting: "Anchored (Queue Wait)",
  floating_storage: "Floating Storage",
  in_transit_laden: "In Transit (Laden)",
  in_transit_ballast: "In Transit (Ballast)",
  in_transit_unknown: "In Transit (Cargo Unknown)",
  idle_drifting: "Idle / Drifting",
};

export const STATE_REASON_LABELS: Record<string, { label: string; detail: string; anomaly?: boolean }> = {
  berth_polygon_moored: { label: "Berth Polygon · AIS Moored", detail: "Inside terminal berth polygon with AIS nav_status=Moored" },
  berth_polygon_locked: { label: "Berth Polygon · Locked (<55m)", detail: "Inside berth polygon with locked position & heading >=1h" },
  berth_polygon_stationary: { label: "Berth Polygon · Stationary", detail: "Inside terminal berth polygon at <=0.5 kn" },
  nav_moored: { label: "AIS Moored (<=5 km)", detail: "AIS nav_status=5 (Moored) within port radius" },
  nav_moored_near_port: { label: "AIS Moored (<=8 km)", detail: "AIS nav_status=5 (Moored) near oil terminal" },
  kinematic_locked_berth: { label: "Locked Berth (<55m · Fixed Hdg)", detail: "Position drift <=55m and heading spread <=15° for >=1h" },
  port_radius_stationary: { label: "Port Radius · Stationary", detail: "Stationary (<=0.5 kn) within 5 km of port center" },
  anchorage_polygon_swing: { label: "Anchorage Polygon · Swinging", detail: "Inside anchorage polygon with anchor-chain swing drift" },
  anchorage_polygon: { label: "Anchorage Polygon", detail: "Inside designated port anchorage polygon" },
  berth_zone_maneuvering: { label: "Berth Zone · Maneuvering", detail: "Moving slowly (0.5–1.5 kn) inside berth zone" },
  kinematic_anchor_swing: { label: "Anchor Swing (>80m / >35°)", detail: "Swinging on anchor chain near port (queue wait)" },
  nav_anchored: { label: "AIS At Anchor", detail: "AIS nav_status=1 (At Anchor) near port" },
  anchorage_radius_slow: { label: "Anchorage Radius · Slow", detail: "Slow (<=1.5 kn) within outer port anchorage radius" },
  nav_moored_swing_anomaly: {
    label: "Anomaly: AIS Moored · Swinging",
    detail: "AIS broadcasts Moored (5), but 3h kinematics show anchor-like swing (>80m or >35°)",
    anomaly: true,
  },
  nav_anchored_locked_anomaly: {
    label: "Anomaly: AIS At Anchor · Locked",
    detail: "AIS broadcasts At Anchor (1), but 3h kinematics show berth-like locked position (<55m)",
    anomaly: true,
  },
  anchorage_polygon_locked_anomaly: {
    label: "Anomaly: Anchorage · Locked (<55m)",
    detail: "Inside anchorage polygon, but position & heading stayed tightly locked for >=1h",
    anomaly: true,
  },
  dark_gap_open: { label: "Open AIS Dark Gap", detail: "Active dark-fleet AIS silence gap" },
  ais_stale_over_6h: { label: "AIS Stale (>6h)", detail: "No AIS signal received for over 6 hours" },
  out_of_coverage: {
    label: "Out of AIS Range",
    detail: "Silent for 6h+, but its last position or projected track is outside where our AIS feeds hear ships",
  },
  last_position_uncovered: {
    label: "Out of AIS Range · Last Position",
    detail: "Silent for 6h+; its last position is in an area where our AIS feeds rarely hear tankers",
  },
  sailed_out_of_coverage: {
    label: "Out of AIS Range · Projected",
    detail: "Silent for 6h+; projecting its recent track forward takes it out of the area our AIS feeds cover",
  },
  silent_near_port: {
    label: "Silent Near Port",
    detail: "Silent for 6h+ within 25 km of a port or its destination: most likely arrived; not projected out to sea",
  },
  silent_inside_coverage: {
    label: "Silent Inside Coverage",
    detail: "Silent for 6h+ while its projected track stays where our AIS feeds normally hear tankers",
  },
  silent_while_stationary: {
    label: "Silent While Stopped",
    detail: "Silent for 6h+ after stopping inside the area our AIS feeds cover",
  },
  coverage_unknown: {
    label: "Silent · Coverage Unknown",
    detail: "Silent for 6h+; the coverage map was not available to judge it",
  },
  active_sts_encounter: { label: "Active STS Encounter", detail: "Currently paired in an active ship-to-ship transfer" },
  offshore_laden_7d_plus: { label: "Laden Offshore >=7d", detail: "Laden tanker stationary offshore for 7+ days" },
  underway_laden: { label: "Underway (Laden)", detail: "Moving >3 kn in laden draft state" },
  underway_ballast: { label: "Underway (Ballast)", detail: "Moving >3 kn in ballast/unknown draft state" },
  offshore_low_speed: { label: "Offshore Low Speed", detail: "Slow/drifting outside port zones" },
};

export function getStateReasonMeta(reason?: string | null) {
  if (!reason) return null;
  return STATE_REASON_LABELS[reason] ?? { label: reason.replace(/_/g, " "), detail: `Condition: ${reason}` };
}

export function getVesselStateKey(v: Vessel): string {
  const hoursSinceLastSeen = v.last_seen
    ? (Date.now() - new Date(v.last_seen).getTime()) / 3600000
    : 999;

  if (v.operational_state === "out_of_range") return "out_of_range";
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

  if (v.operational_state === "out_of_range") return STATE_LABELS.out_of_range;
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

export interface TrailClickPointInput {
  time: string;
  latitude: number;
  longitude: number;
  speed?: number | null;
}

export interface TrailClickResolution {
  kind: "exact" | "estimated";
  lat: number;
  lon: number;
  timeMs: number;
  speed: number | null;
  prevTimeMs?: number;
  nextTimeMs?: number;
}

/**
 * Resolve a map click along a vessel trail to either an exact recorded AIS fix
 * (within `snapPointRadiusPx` in screen pixels) or a linearly interpolated
 * estimated position & timestamp between the two surrounding AIS fixes.
 */
export function resolveTrailClick(
  trailPoints: TrailClickPointInput[],
  projectedPoints: { x: number; y: number }[],
  clickPx: { x: number; y: number },
  snapPointRadiusPx: number = 10
): TrailClickResolution | null {
  if (trailPoints.length === 0 || projectedPoints.length !== trailPoints.length) {
    return null;
  }

  let bestPointIdx = 0;
  let bestPointDist = Infinity;
  for (let i = 0; i < projectedPoints.length; i++) {
    const d = Math.hypot(clickPx.x - projectedPoints[i].x, clickPx.y - projectedPoints[i].y);
    if (d < bestPointDist) {
      bestPointDist = d;
      bestPointIdx = i;
    }
  }

  const exactResult = (idx: number): TrailClickResolution => {
    const pt = trailPoints[idx];
    const ms = Date.parse(pt.time);
    return {
      kind: "exact",
      lat: pt.latitude,
      lon: pt.longitude,
      timeMs: Number.isFinite(ms) ? ms : 0,
      speed: typeof pt.speed === "number" && Number.isFinite(pt.speed) ? pt.speed : null,
    };
  };

  if (trailPoints.length === 1 || bestPointDist <= snapPointRadiusPx) {
    return exactResult(bestPointIdx);
  }

  let bestSegIdx = -1;
  let bestT = 0;
  let bestSegDist = Infinity;

  for (let i = 0; i < trailPoints.length - 1; i++) {
    const p1 = trailPoints[i];
    const p2 = trailPoints[i + 1];
    if (haversineKm(p1.latitude, p1.longitude, p2.latitude, p2.longitude) > TRAIL_BREAK_DISTANCE_KM) {
      continue;
    }
    const a = projectedPoints[i];
    const b = projectedPoints[i + 1];
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const lenSq = dx * dx + dy * dy;
    const t =
      lenSq > 1e-6
        ? Math.max(0, Math.min(1, ((clickPx.x - a.x) * dx + (clickPx.y - a.y) * dy) / lenSq))
        : 0;
    const qx = a.x + t * dx;
    const qy = a.y + t * dy;
    const d = Math.hypot(clickPx.x - qx, clickPx.y - qy);
    if (d < bestSegDist) {
      bestSegDist = d;
      bestSegIdx = i;
      bestT = t;
    }
  }

  if (bestSegIdx < 0) {
    return exactResult(bestPointIdx);
  }
  if (bestT <= 0.02) {
    return exactResult(bestSegIdx);
  }
  if (bestT >= 0.98) {
    return exactResult(bestSegIdx + 1);
  }

  const p1 = trailPoints[bestSegIdx];
  const p2 = trailPoints[bestSegIdx + 1];
  const t1 = Date.parse(p1.time);
  const t2 = Date.parse(p2.time);
  const hasBothTimes = Number.isFinite(t1) && Number.isFinite(t2);
  const timeMs = hasBothTimes
    ? Math.round(t1 + bestT * (t2 - t1))
    : Number.isFinite(t1)
      ? t1
      : Number.isFinite(t2)
        ? t2
        : 0;

  const s1 = typeof p1.speed === "number" && Number.isFinite(p1.speed) ? p1.speed : null;
  const s2 = typeof p2.speed === "number" && Number.isFinite(p2.speed) ? p2.speed : null;
  const speed = s1 !== null && s2 !== null ? s1 + bestT * (s2 - s1) : null;

  return {
    kind: "estimated",
    lat: p1.latitude + bestT * (p2.latitude - p1.latitude),
    lon: p1.longitude + bestT * (p2.longitude - p1.longitude),
    timeMs,
    speed,
    prevTimeMs: Number.isFinite(t1) ? t1 : undefined,
    nextTimeMs: Number.isFinite(t2) ? t2 : undefined,
  };
}

const TRAIL_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

export function formatTrailUtcDateTime(timeMs: number): string {
  const d = new Date(timeMs);
  if (Number.isNaN(d.getTime())) return "Unknown time";
  const mon = TRAIL_MONTHS[d.getUTCMonth()];
  const day = String(d.getUTCDate()).padStart(2, "0");
  const year = d.getUTCFullYear();
  const hh = String(d.getUTCHours()).padStart(2, "0");
  const mm = String(d.getUTCMinutes()).padStart(2, "0");
  return `${mon} ${day}, ${year} · ${hh}:${mm} UTC`;
}

export function formatTrailLocalDateTime(timeMs: number): string {
  const d = new Date(timeMs);
  if (Number.isNaN(d.getTime())) return "";
  try {
    return new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(d);
  } catch {
    return "";
  }
}

export function formatTrailUtcRange(prevMs: number, nextMs: number): string {
  const d1 = new Date(prevMs);
  const d2 = new Date(nextMs);
  if (Number.isNaN(d1.getTime()) || Number.isNaN(d2.getTime())) return "";
  const sameDay =
    d1.getUTCFullYear() === d2.getUTCFullYear() &&
    d1.getUTCMonth() === d2.getUTCMonth() &&
    d1.getUTCDate() === d2.getUTCDate();
  const hm = (d: Date) =>
    `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`;
  if (sameDay) {
    return `${hm(d1)} – ${hm(d2)} UTC`;
  }
  const mdhm = (d: Date) =>
    `${TRAIL_MONTHS[d.getUTCMonth()]} ${String(d.getUTCDate()).padStart(2, "0")} ${hm(d)}`;
  return `${mdhm(d1)} – ${mdhm(d2)} UTC`;
}



/** Top-middle of the port's berth square (the port point where no square is mapped). */
export function portLabelPosition(port: Port): [number, number] {
  const points = geojsonMultiPolygonToLeaflet(port.berth_boundary_geojson).flat();
  if (points.length === 0) return [port.latitude, port.longitude];
  const lons = points.map(([, lon]) => lon);
  return [Math.max(...points.map(([lat]) => lat)), (Math.min(...lons) + Math.max(...lons)) / 2];
}
