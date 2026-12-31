import type { ChokepointReplay, ReplayPointTuple, VesselReplayTrack } from "@/lib/types";
import { MAX_INTERP_GAP_SEC, MAX_INTERP_JUMP_KM } from "../map/replayUtils";
import { haversineKm } from "../map/utils";

type LatLon = [number, number];

/** How often a place is put on the way, well inside what the replay moves a ship across. */
const STEP_SEC = 30 * 60;

/** A counted passage during a silence: the replay alone would hide the ship just when it passes. */
export interface SilentCrossing {
  mmsi: number;
  inward: boolean;
  passedAt: number;
  from: ReplayPointTuple;
  to: ReplayPointTuple;
}

export function findSilentCrossings(replay: ChokepointReplay): SilentCrossing[] {
  return replay.passages.flatMap((passage) => {
    const passedAt = Date.parse(passage.passed_at) / 1000;
    const points = replay.vessels.find((v) => v.mmsi === passage.mmsi)?.points ?? [];
    const next = points.findIndex((p) => p[0] > passedAt);
    if (next < 1) return [];
    const from = points[next - 1];
    const to = points[next];
    const isShown =
      to[0] - from[0] <= MAX_INTERP_GAP_SEC && haversineKm(from[1], from[2], to[1], to[2]) <= MAX_INTERP_JUMP_KM;
    return isShown ? [] : [{ mmsi: passage.mmsi, inward: passage.inward, passedAt, from, to }];
  });
}

/** How far along the way (0 to 1) it meets the counting line; null when it does not. */
function shareAtLine(way: LatLon[], lengths: number[], line: LatLon[]): number | null {
  const total = lengths.reduce((a, b) => a + b, 0);
  let before = 0;
  for (let i = 0; i < way.length - 1; i++) {
    const [aLat, aLon] = way[i];
    const dLat = way[i + 1][0] - aLat;
    const dLon = way[i + 1][1] - aLon;
    for (let j = 0; j < line.length - 1; j++) {
      const [cLat, cLon] = line[j];
      const eLat = line[j + 1][0] - cLat;
      const eLon = line[j + 1][1] - cLon;
      const cross = dLat * eLon - dLon * eLat;
      if (cross === 0) continue;
      const onWay = ((cLat - aLat) * eLon - (cLon - aLon) * eLat) / cross;
      const onLine = ((cLat - aLat) * dLon - (cLon - aLon) * dLat) / cross;
      if (onWay >= 0 && onWay <= 1 && onLine >= 0 && onLine <= 1) return (before + onWay * lengths[i]) / total;
    }
    before += lengths[i];
  }
  return null;
}

function placeAt(way: LatLon[], lengths: number[], share: number): LatLon {
  let left = share * lengths.reduce((a, b) => a + b, 0);
  for (let i = 0; i < lengths.length; i++) {
    if (left <= lengths[i] && lengths[i] > 0) {
      const ratio = left / lengths[i];
      return [way[i][0] + (way[i + 1][0] - way[i][0]) * ratio, way[i][1] + (way[i + 1][1] - way[i][1]) * ratio];
    }
    left -= lengths[i];
  }
  return way[way.length - 1];
}

/**
 * Estimated places during the silence. On a sea route the ship reaches the line when it was counted.
 * Without one it stays where it was last heard until then, and after that where it was heard again:
 * a straight line could cross land.
 */
function placesDuring({ from, to, passedAt }: SilentCrossing, route: LatLon[] | null, line: LatLon[]): ReplayPointTuple[] {
  const start: LatLon = [from[1], from[2]];
  const end: LatLon = [to[1], to[2]];
  const way: LatLon[] | null = route && [start, ...route.slice(1, -1), end];
  const lengths = way ? way.slice(1).map((p, i) => haversineKm(way[i][0], way[i][1], p[0], p[1])) : [];
  const atLine = way ? shareAtLine(way, lengths, line) : null;
  const fromSec = from[0];
  const toSec = to[0];

  const times = [passedAt];
  for (let sec = fromSec + STEP_SEC; sec < toSec; sec += STEP_SEC) times.push(sec);
  return times
    .sort((a, b) => a - b)
    .map((sec) => {
      let place = sec < passedAt ? start : end;
      if (way) {
        let share = (sec - fromSec) / (toSec - fromSec);
        if (atLine != null) {
          share =
            sec <= passedAt
              ? (atLine * (sec - fromSec)) / (passedAt - fromSec)
              : atLine + ((1 - atLine) * (sec - passedAt)) / (toSec - passedAt);
        }
        place = placeAt(way, lengths, share);
      }
      return [sec, place[0], place[1], null, null];
    });
}

/** The tracks with every silent crossing filled in, so the ship stays on the map. Only for drawing. */
export function fillSilences(
  vessels: VesselReplayTrack[],
  crossings: SilentCrossing[],
  routes: (LatLon[] | null)[],
  line: LatLon[]
): VesselReplayTrack[] {
  return vessels.map((vessel) => {
    const added = crossings.flatMap((c, i) => (c.mmsi === vessel.mmsi ? placesDuring(c, routes[i] ?? null, line) : []));
    if (added.length === 0) return vessel;
    return { ...vessel, points: [...vessel.points, ...added].sort((a, b) => a[0]! - b[0]!) };
  });
}
