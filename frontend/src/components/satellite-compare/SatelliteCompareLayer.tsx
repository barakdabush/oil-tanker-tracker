import React, { useEffect, useMemo } from "react";
import { CircleMarker, ImageOverlay, Polyline, Rectangle, Tooltip, useMap, useMapEvents } from "react-leaflet";
import type { AreaShip } from "@/lib/types";
import { formatUtcDateTime } from "../map/utils";
import { CERTAINTY } from "./shipCertainty";
import type { SatelliteCompare } from "./useSatelliteCompare";

const RING_RADIUS_PX = 13;

function SpotPicker({ onPick }: { onPick: (lat: number, lon: number) => void }) {
  const map = useMapEvents({
    click: (event) => {
      const { lat, lng } = event.latlng.wrap();
      onPick(lat, lng);
    },
  });
  useEffect(() => {
    const container = map.getContainer();
    container.classList.add("measure-mode-active");
    return () => container.classList.remove("measure-mode-active");
  }, [map]);
  return null;
}

/** A ring where AIS puts the ship, hollow so that the ship in the picture stays visible. */
function ShipRing({ ship }: { ship: AreaShip }) {
  const { label, color, dash } = CERTAINTY[ship.certainty];
  return (
    <>
      {ship.certainty === "moving" && ship.before && ship.after && (
        <Polyline
          positions={[[ship.before.lat, ship.before.lon], [ship.after.lat, ship.after.lon]]}
          interactive={false}
          pathOptions={{ color, weight: 2, opacity: 0.8, dashArray: dash }}
        />
      )}
      <CircleMarker
        center={[ship.lat, ship.lon]}
        radius={RING_RADIUS_PX}
        pathOptions={{ color, weight: 2, dashArray: dash, fillOpacity: 0, className: "satellite-ship-ring" }}
      >
        <Tooltip direction="top" offset={[0, -RING_RADIUS_PX]}>
          <strong>{ship.name ?? `MMSI ${ship.mmsi}`}</strong>, {label}
          {ship.before && <div>Report before: {formatUtcDateTime(ship.before.time)}</div>}
          {ship.after && <div>Report after: {formatUtcDateTime(ship.after.time)}</div>}
        </Tooltip>
      </CircleMarker>
    </>
  );
}

/** The satellite picture at its true place on the map, with our ships at the moment it was taken. */
export function SatelliteCompareLayer({ compare }: { compare: SatelliteCompare }) {
  const map = useMap();
  const { found, picture, ships, pass } = compare;
  const bounds = useMemo<[[number, number], [number, number]] | null>(
    () => found && [[found.bounds[0], found.bounds[1]], [found.bounds[2], found.bounds[3]]],
    [found]
  );

  useEffect(() => {
    // Room for the bar at the bottom
    if (bounds) map.fitBounds(bounds, { paddingTopLeft: [10, 10], paddingBottomRight: [10, 150], animate: false });
  }, [map, bounds]);

  if (compare.isPicking) return <SpotPicker onPick={compare.openSpot} />;
  if (!bounds || !pass) return null;
  return (
    <>
      <Rectangle bounds={bounds} interactive={false} pathOptions={{ color: "#38bdf8", weight: 1, fillOpacity: 0 }} />
      {picture.status === "ready" && <ImageOverlay key={picture.value.url} url={picture.value.url} bounds={bounds} />}
      {ships.status === "ready" && ships.value.map((ship) => <ShipRing key={`${pass.product_id}-${ship.mmsi}`} ship={ship} />)}
    </>
  );
}
