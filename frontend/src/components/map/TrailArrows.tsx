import React, { useMemo, useState } from "react";
import L from "leaflet";
import { Polyline, useMap, useMapEvents } from "react-leaflet";
import { splitTrailSegments, type GapPoint } from "./trailGaps";
import { haversineKm } from "./utils";

export interface ArrowPoint extends GapPoint {
  speed?: number | null;
}

const SPACING_PX = 90;
/** Where a track runs over itself, a square this wide gets one arrow per direction. */
const CROWDED_PX = 40;
const ARROW_HALF_PX = 5;
/** A shorter move says nothing about the direction: position noise or a ship swinging at anchor. */
const MIN_LEG_KM = 1;
const MIN_LEG_PX = 12;
const SLOW_KN = 1;
/** Two slow positions closer than this are a waiting ship, not a voyage. */
const WAITING_KM = 5;
const MAX_POSSIBLE_KN = 40;
const KM_PER_NM = 1.852;

const isSlow = (p: ArrowPoint) => p.speed != null && p.speed < SLOW_KN;

function isImpossibleJump(a: ArrowPoint, b: ArrowPoint): boolean {
  const km = haversineKm(a.latitude, a.longitude, b.latitude, b.longitude);
  const hours = (Date.parse(b.time) - Date.parse(a.time)) / 3_600_000;
  // Across the 180° meridian the line is drawn the long way round
  return Math.abs(b.longitude - a.longitude) > 180 || (km > MIN_LEG_KM && km > hours * MAX_POSSIBLE_KN * KM_PER_NM);
}

/** One ">" per arrow, spaced by screen distance along the recorded movement inside the view. */
function placeArrows(map: L.Map, points: ArrowPoint[]): L.LatLng[][] {
  const zoom = map.getZoom();
  const view = map.getPixelBounds();
  const margin = view.getSize().divideBy(2);
  const bounds = L.bounds(view.min!.subtract(margin), view.max!.add(margin));
  const taken = new Set<string>();
  const arrows: L.LatLng[][] = [];

  const addArrow = (at: L.Point, angle: number) => {
    const sector = Math.round(angle / (Math.PI / 4));
    const cell = `${Math.floor(at.x / CROWDED_PX)}:${Math.floor(at.y / CROWDED_PX)}:${sector}`;
    if (taken.has(cell)) return;
    taken.add(cell);
    const along = L.point(Math.cos(angle), Math.sin(angle)).multiplyBy(ARROW_HALF_PX);
    const across = L.point(-along.y, along.x);
    const back = at.subtract(along);
    arrows.push([back.add(across), at.add(along), back.subtract(across)].map((p) => map.unproject(p, zoom)));
  };

  for (const segment of splitTrailSegments(points)) {
    const pixels = segment.map((p) => map.project([p.latitude, p.longitude], zoom));
    let start = 0; // where the current leg of movement began
    let untilNext = SPACING_PX / 2;
    for (let end = 1; end < segment.length; end++) {
      const from = segment[start];
      const to = segment[end];
      if (isImpossibleJump(segment[end - 1], to)) {
        start = end;
        continue;
      }
      const km = haversineKm(from.latitude, from.longitude, to.latitude, to.longitude);
      if (isSlow(from) && isSlow(to) && km < WAITING_KM) {
        start = end;
        continue;
      }
      const chord = pixels[end].subtract(pixels[start]);
      if (km < MIN_LEG_KM || pixels[start].distanceTo(pixels[end]) < MIN_LEG_PX) continue;

      const angle = Math.atan2(chord.y, chord.x);
      for (let i = start + 1; i <= end; i++) {
        const a = pixels[i - 1];
        const b = pixels[i];
        const length = a.distanceTo(b);
        const visible = L.LineUtil.clipSegment(a, b, bounds);
        if (visible) {
          const [near, far] = visible.map((p) => a.distanceTo(p));
          const skipped = Math.max(0, Math.ceil((near - untilNext) / SPACING_PX));
          for (let d = untilNext + skipped * SPACING_PX; d <= far; d += SPACING_PX) {
            addArrow(a.add(b.subtract(a).multiplyBy(d / length)), angle);
          }
        }
        untilNext -= length;
        if (untilNext < 0) untilNext = ((untilNext % SPACING_PX) + SPACING_PX) % SPACING_PX;
      }
      start = end;
    }
  }
  return arrows;
}

/** Arrows on a recorded track, in the order its positions were recorded. They take no clicks. */
export const TrailArrows = React.memo(function TrailArrows({ points }: { points: ArrowPoint[] }) {
  const map = useMap();
  const [viewChanges, setViewChanges] = useState(0);
  useMapEvents({ moveend: () => setViewChanges((n) => n + 1) });
  const arrows = useMemo(
    () => placeArrows(map, points),
    // viewChanges: arrows are spaced on screen, so place them again after a zoom or pan
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [map, points, viewChanges]
  );

  return (
    <>
      <Polyline positions={arrows} interactive={false} smoothFactor={0} className="trail-arrows-edge" pathOptions={{ color: "#0f172a", weight: 4.5, opacity: 0.8 }} />
      <Polyline positions={arrows} interactive={false} smoothFactor={0} className="trail-arrows" pathOptions={{ color: "#ffffff", weight: 2, opacity: 1 }} />
    </>
  );
});
