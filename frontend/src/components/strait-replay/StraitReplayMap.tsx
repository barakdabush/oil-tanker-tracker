"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { CircleMarker, MapContainer, Polyline, Tooltip } from "react-leaflet";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import { getChokepointReplay, getEstimatedRoutes } from "@/lib/api";
import type { ChokepointReplay, VesselReplayTrack } from "@/lib/types";
import { INWARD_COLOR, OUTWARD_COLOR } from "../chokepoints/traffic";
import { BaseTiles } from "../map/BaseTiles";
import { ReplayLayer, createReplayClockBridge, type ReplayClockBridge } from "../map/ReplayLayer";
import StraitReplayPanel from "./StraitReplayPanel";
import { fillSilences, findSilentCrossings, type SilentCrossing } from "./silentCrossings";

const NOT_YET_PASSED = "#cbd5e1";
/** A ship that was not heard then is drawn fainter: its place is an estimate. */
const ESTIMATE_OPACITY = 0.65;
const MAX_ROUTES = 60; // The server refuses more
/** The route of a silent ship is drawn this long before and after it passes. */
const ROUTE_SHOWN_SEC = 90 * 60;
/** A ship stands out this long before and after it passes. */
const HIGHLIGHT_SEC = 20 * 60;

const showAll = () => true;
const ignore = () => {};

function SideLabel({ at, other, text, color }: { at: [number, number]; other: [number, number]; text: string; color: string }) {
  // Away from the other side, so the two labels never cover each other
  const isNorthSouth = Math.abs(at[0] - other[0]) >= Math.abs(at[1] - other[1]);
  const direction = isNorthSouth ? (at[0] > other[0] ? "top" : "bottom") : at[1] > other[1] ? "right" : "left";
  const offsets = { top: [0, -28], bottom: [0, 28], right: [28, 0], left: [-28, 0] } as const;
  return (
    <CircleMarker center={at} radius={0} opacity={0} interactive={false}>
      <Tooltip permanent direction={direction} offset={[...offsets[direction]]} className="chokepoint-tooltip">
        <strong style={{ color }}>{text}</strong>
      </Tooltip>
    </CircleMarker>
  );
}

/** The likely way of one ship, the one passing now: all of them together cannot be told apart. */
function PassingRoute({ crossings, routes, clock }: {
  crossings: SilentCrossing[];
  routes: ([number, number][] | null)[];
  clock: ReplayClockBridge;
}) {
  const [index, setIndex] = useState(-1);

  useEffect(() => {
    const pick = (sec: number) => {
      let nearest = -1;
      let distance = ROUTE_SHOWN_SEC;
      crossings.forEach((c, i) => {
        if (Math.abs(c.passedAt - sec) <= distance) [nearest, distance] = [i, Math.abs(c.passedAt - sec)];
      });
      setIndex(nearest);
    };
    clock.listeners.add(pick);
    pick(clock.currentSec);
    return () => {
      clock.listeners.delete(pick);
    };
  }, [crossings, clock]);

  const crossing = crossings[index];
  const route = routes[index];
  if (!crossing || !route) return null;
  const { from, to, inward } = crossing;
  return (
    <Polyline
      positions={[[from[1], from[2]], ...route.slice(1, -1), [to[1], to[2]]]}
      pathOptions={{
        color: inward ? INWARD_COLOR : OUTWARD_COLOR, weight: 2.5, dashArray: "4 8", className: "estimated-route",
      }}
      interactive={false}
    />
  );
}

/** Only the counting line of one place and the ships that were counted there, moving through the chosen time. */
export default function StraitReplayMap({ chokepointId, day }: { chokepointId: number; day: string | null }) {
  const [replay, setReplay] = useState<ChokepointReplay | null>(null);
  const [failed, setFailed] = useState(false);
  const [routes, setRoutes] = useState<([number, number][] | null)[]>([]);
  const [isPlaying, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(1800);
  const clock = useMemo(createReplayClockBridge, []);

  useEffect(() => {
    getChokepointReplay(chokepointId, day)
      .then((data) => {
        clock.currentSec = Date.parse(data.start_time) / 1000;
        setReplay(data);
        setPlaying(data.passages.length > 0);
      })
      .catch(() => setFailed(true));
  }, [chokepointId, day, clock]);

  const crossings = useMemo(() => (replay ? findSilentCrossings(replay) : []), [replay]);

  useEffect(() => {
    if (crossings.length === 0) return;
    getEstimatedRoutes(
      crossings.slice(0, MAX_ROUTES).map(({ from, to }) => ({
        from_lat: from[1], from_lon: from[2], to_lat: to[1], to_lon: to[2], hours: (to[0] - from[0]) / 3600,
      }))
    )
      .then((answer) => setRoutes(answer.routes))
      .catch(() => setRoutes([])); // The ships then wait where they were last heard
  }, [crossings]);

  const shown = useMemo(
    () => replay && { vessels: fillSilences(replay.vessels, crossings, routes, replay.line) },
    [replay, crossings, routes]
  );

  const passagesByShip = useMemo(() => {
    const byShip = new Map<number, { at: number; inward: boolean }[]>();
    for (const passage of replay?.passages ?? []) {
      const passages = byShip.get(passage.mmsi) ?? [];
      passages.push({ at: Date.parse(passage.passed_at) / 1000, inward: passage.inward });
      byShip.set(passage.mmsi, passages);
    }
    return byShip;
  }, [replay]);

  const lookAt = useCallback(
    (track: VesselReplayTrack, sec: number) => {
      const passages = passagesByShip.get(track.mmsi) ?? [];
      const passed = passages.findLast((p) => p.at <= sec);
      const color = passed ? (passed.inward ? INWARD_COLOR : OUTWARD_COLOR) : NOT_YET_PASSED;
      const isPassing = passages.some((p) => Math.abs(p.at - sec) <= HIGHLIGHT_SEC);
      const isEstimate = crossings.some((c) => c.mmsi === track.mmsi && sec > c.from[0] && sec < c.to[0]);
      return { color, emphasis: isPassing ? ("selected" as const) : null, opacity: isEstimate ? ESTIMATE_OPACITY : 1 };
    },
    [passagesByShip, crossings]
  );
  const stop = useCallback(() => setPlaying(false), []);

  const startSec = replay ? Date.parse(replay.start_time) / 1000 : 0;
  const endSec = replay ? Date.parse(replay.end_time) / 1000 : 0;

  return (
    <div className="strait-replay" data-testid="strait-replay">
      <div className="strait-replay-map">
        {replay && (
          <MapContainer
            bounds={L.latLngBounds(replay.line).pad(1)}
            boundsOptions={{ maxZoom: 10 }}
            style={{ height: "100%", width: "100%" }}
          >
            <BaseTiles />
            <Polyline positions={replay.line} pathOptions={{ color: "#facc15", weight: 3 }} />
            <SideLabel at={replay.inward_side} other={replay.outward_side} text={replay.inward_label ?? "in"} color={INWARD_COLOR} />
            <SideLabel at={replay.outward_side} other={replay.inward_side} text={replay.outward_label ?? "out"} color={OUTWARD_COLOR} />
            <PassingRoute crossings={crossings} routes={routes} clock={clock} />
            <ReplayLayer
              replayData={shown}
              clockBridge={clock}
              startSec={startSec}
              endSec={endSec}
              isPlaying={isPlaying}
              speedSecPerSec={speed}
              loop={false}
              showWakeTails
              selectedMmsi={null}
              colour="status"
              lookAt={lookAt}
              isShown={showAll}
              onSelectVessel={ignore}
              onPlaybackEnd={stop}
            />
          </MapContainer>
        )}
      </div>
      <StraitReplayPanel
        replay={replay}
        hasEstimates={crossings.length > 0}
        failed={failed}
        day={day}
        clock={clock}
        isPlaying={isPlaying}
        onTogglePlay={() => {
          if (!isPlaying && clock.currentSec >= endSec) clock.seekTo?.(startSec);
          setPlaying(!isPlaying);
        }}
        speed={speed}
        onChangeSpeed={setSpeed}
      />
    </div>
  );
}
