/* Silences in a recorded trail. Nothing here adds a position to the trail. */
import type { JoinedMmsi } from "@/lib/types";
import { haversineKm } from "./utils";

/** Farther apart than this, two positions belong to separate voyages. */
const BREAK_DISTANCE_KM = 1500;
const SILENCE_HOURS = 12;
/** A new MMSI is worth marking sooner: normal reports are at most half an hour apart. */
const SILENCE_AT_NEW_MMSI_HOURS = 1;
const HOUR_MS = 3_600_000;

export interface GapPoint {
  time: string;
  latitude: number;
  longitude: number;
  /** Missing when the point did not come with one. */
  mmsi?: number;
}

export interface TrailGap {
  from: GapPoint;
  to: GapPoint;
  hours: number;
  mmsiChanged: boolean;
  /** The two MMSIs are joined by IMO number only. */
  probable: boolean;
}

const changedMmsi = (a: GapPoint, b: GapPoint) => a.mmsi != null && b.mmsi != null && a.mmsi !== b.mmsi;

const hoursBetween = (a: GapPoint, b: GapPoint) => (Date.parse(b.time) - Date.parse(a.time)) / HOUR_MS;

const isSilence = (a: GapPoint, b: GapPoint) =>
  hoursBetween(a, b) >= (changedMmsi(a, b) ? SILENCE_AT_NEW_MMSI_HOURS : SILENCE_HOURS);

/** Whether no recorded line may join these two consecutive positions. */
export const isTrailBreak = (a: GapPoint, b: GapPoint) =>
  isSilence(a, b) || haversineKm(a.latitude, a.longitude, b.latitude, b.longitude) > BREAK_DISTANCE_KM;

/** Split a chronological trail into the parts that were really recorded. */
export function splitTrailSegments<T extends GapPoint>(points: T[]): T[][] {
  const segments: T[][] = [];
  points.forEach((point, i) => {
    if (i === 0 || isTrailBreak(points[i - 1], point)) segments.push([point]);
    else segments[segments.length - 1].push(point);
  });
  return segments;
}

/** Every silence in the trail, oldest first. */
export function findTrailGaps(points: GapPoint[], joined: JoinedMmsi[]): TrailGap[] {
  const probable = new Set(joined.filter((j) => j.probable).map((j) => j.mmsi));
  return points.slice(1).flatMap((to, i) => {
    const from = points[i];
    if (!isSilence(from, to)) return [];
    const mmsiChanged = changedMmsi(from, to);
    const uncertain = mmsiChanged && (probable.has(from.mmsi!) || probable.has(to.mmsi!));
    return [{ from, to, hours: hoursBetween(from, to), mmsiChanged, probable: uncertain }];
  });
}

export const PROBABLY_SAME_SHIP = "Probably the same ship (matched by IMO)";

/** For example "No signal for 31 days. MMSI changed from 613442805 to 631010156." */
export function describeGap({ hours, mmsiChanged, from, to }: TrailGap): string {
  const [count, unit] = hours < 48 ? [Math.round(hours), "hour"] : [Math.round(hours / 24), "day"];
  const silence = `No signal for ${count} ${unit}${count === 1 ? "" : "s"}.`;
  return mmsiChanged ? `${silence} MMSI changed from ${from.mmsi} to ${to.mmsi}.` : silence;
}

const formatDay = (time: string) =>
  new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

export const formatGapPeriod = ({ from, to }: TrailGap) => `${formatDay(from.time)} – ${formatDay(to.time)}`;
