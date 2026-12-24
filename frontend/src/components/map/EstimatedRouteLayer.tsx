"use client";

import React, { useEffect, useMemo, useState } from "react";
import L from "leaflet";
import { Polyline, Popup, useMap } from "react-leaflet";
import type { EstimatedRoutesResponse } from "@/lib/types";
import { splitAntimeridianSegments } from "./DestinationRouteLayer";
import { PROBABLY_SAME_SHIP, describeGap, formatGapPeriod, type TrailGap } from "./trailGaps";
import { haversineKm } from "./utils";

type LatLon = [number, number];

const MAX_ROUTES = 60; // The server refuses more; the newest silences are drawn
const BARELY_MOVED_KM = 50; // Below this there is no sea route, and a straight line misleads nobody
const TAP_RADIUS_PX = 12;

/** One entry per gap, null when no sea route fits. Undefined until the server answers. */
function useSeaRoutes(gaps: TrailGap[], apiBase: string): (LatLon[] | null)[] | undefined {
  // As text, so that a live position added to the trail does not ask again
  const request = JSON.stringify({
    legs: gaps.map(({ from, to, hours }) => ({
      from_lat: from.latitude, from_lon: from.longitude, to_lat: to.latitude, to_lon: to.longitude, hours,
    })),
  });
  const [answer, setAnswer] = useState<{ request: string; routes: (LatLon[] | null)[] } | null>(null);
  const isEmpty = gaps.length === 0;

  useEffect(() => {
    if (isEmpty) return;
    const controller = new AbortController();
    (async () => {
      try {
        const res = await fetch(`${apiBase}/api/vessels/estimated-routes`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: request,
          signal: controller.signal,
        });
        if (!res.ok) return;
        const { routes }: EstimatedRoutesResponse = await res.json();
        setAnswer({ request, routes });
      } catch {
        // Without an answer the silence stays an open break in the trail
      }
    })();
    return () => controller.abort();
  }, [apiBase, request, isEmpty]);

  return answer?.request === request ? answer.routes : undefined;
}

const barelyMoved = ({ from, to }: TrailGap) =>
  haversineKm(from.latitude, from.longitude, to.latitude, to.longitude) < BARELY_MOVED_KM;

function toLines(gap: TrailGap, route?: LatLon[] | null): LatLon[][] {
  const start: LatLon = [gap.from.latitude, gap.from.longitude];
  const end: LatLon = [gap.to.latitude, gap.to.longitude];
  if (route) return splitAntimeridianSegments([start, ...route.slice(1, -1), end]);
  return barelyMoved(gap) ? splitAntimeridianSegments([start, end]) : [];
}

/** Dashed guesses of where the ship sailed while we could not hear it. Tap one for the reason. */
export const EstimatedRouteLayer = React.memo(function EstimatedRouteLayer({
  gaps,
  apiBase,
  interactive,
}: {
  gaps: TrailGap[];
  apiBase: string;
  interactive: boolean;
}) {
  const map = useMap();
  const newest = useMemo(() => gaps.slice(-MAX_ROUTES), [gaps]);
  const routes = useSeaRoutes(newest, apiBase);
  const drawn = useMemo(
    () => newest.map((gap, i) => ({ gap, isRoute: !!routes?.[i], lines: toLines(gap, routes?.[i]) })),
    [newest, routes]
  );
  const [tapped, setTapped] = useState<{ gap: TrailGap; isRoute: boolean; at: L.LatLng } | null>(null);

  // On the map, not on the lines: the vessel canvas lies above them and takes every tap
  useEffect(() => {
    if (!interactive) return;
    const handleTap = (e: L.LeafletMouseEvent) => {
      const toPixel = (p: LatLon) => map.latLngToLayerPoint(p);
      const hit = drawn.find(({ gap, lines }) => {
        const ends = [gap.from, gap.to].map((p) => toPixel([p.latitude, p.longitude]));
        if (ends.some((end) => end.distanceTo(e.layerPoint) <= TAP_RADIUS_PX)) return false; // A recorded position
        return lines.some((line) =>
          line.some(
            (p, i) =>
              i > 0 &&
              L.LineUtil.pointToSegmentDistance(e.layerPoint, toPixel(line[i - 1]), toPixel(p)) <= TAP_RADIUS_PX
          )
        );
      });
      if (hit) setTapped({ gap: hit.gap, isRoute: hit.isRoute, at: e.latlng });
    };
    map.on("click", handleTap);
    return () => {
      map.off("click", handleTap);
    };
  }, [drawn, interactive, map]);

  return (
    <>
      {drawn.map(({ gap, isRoute, lines }) =>
        lines.length === 0 ? null : (
          <Polyline
            key={`${gap.from.time}-${isRoute}`}
            positions={lines}
            interactive={false}
            pathOptions={{
              color: "#e2e8f0",
              weight: isRoute ? 3 : 2,
              opacity: isRoute ? 0.85 : 0.5,
              dashArray: "4, 9",
              className: "estimated-route",
            }}
          />
        )
      )}
      {tapped && (
        <Popup
          key={`${tapped.gap.from.time}-${tapped.at.lat}-${tapped.at.lng}`}
          position={tapped.at}
          eventHandlers={{ remove: () => setTapped(null) }}
        >
          <div data-testid="estimated-route-popup" style={{ width: 210, fontSize: 12, lineHeight: 1.45, color: "#0f172a" }}>
            <b>{tapped.isRoute ? "Estimated route, not recorded" : "Not recorded"}</b>
            <div>{describeGap(tapped.gap)}</div>
            <div style={{ color: "#475569" }}>{formatGapPeriod(tapped.gap)}</div>
            {tapped.gap.probable && <div style={{ marginTop: 4, fontWeight: 600 }}>{PROBABLY_SAME_SHIP}</div>}
          </div>
        </Popup>
      )}
    </>
  );
});
