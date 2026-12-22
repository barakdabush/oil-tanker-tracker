"use client";

import { useEffect, useState } from "react";
import { Rectangle } from "react-leaflet";

/** (min_lat, min_lon, max_lat, max_lon) */
type Box = [number, number, number, number];

/** Filled where we ask Open Waters for positions; bare map is where we don't. */
export function OpenWatersLayer({ apiBase }: { apiBase: string }) {
  const [boxes, setBoxes] = useState<Box[]>([]);

  useEffect(() => {
    fetch(`${apiBase}/api/system/openwaters-boxes`)
      .then((r) => (r.ok ? r.json() : []))
      .then(setBoxes)
      .catch(() => {});
  }, [apiBase]);

  return boxes.map(([minLat, minLon, maxLat, maxLon]) => (
    <Rectangle
      key={`${minLat},${minLon},${maxLat},${maxLon}`}
      bounds={[
        [minLat, minLon],
        [maxLat, maxLon],
      ]}
      pathOptions={{ color: "#22d3ee", weight: 1.5, fillOpacity: 0.3 }}
      interactive={false}
    />
  ));
}
