"use client";

import React, { useMemo } from "react";
import { Polygon, Polyline, Rectangle, Tooltip } from "react-leaflet";
import type { Chokepoint } from "@/lib/types";
import { getCongestionColor, geojsonLineToLeaflet, geojsonToLeaflet } from "./utils";

// IMPORTANT: keep these in sync with CHOKEPOINT_BBOXES / CORRIDOR_BBOXES in
// backend/app/services/ais_ingestion.py (the areas AIS data is actually fetched for).
// Backend format (min_lat, min_lon, max_lat, max_lon) -> Leaflet [[max_lat, min_lon], [min_lat, max_lon]].
const PRIMARY_CHOKEPOINT_ZONES: { name: string; bounds: [[number, number], [number, number]] }[] = [
  { name: "Strait of Hormuz", bounds: [[30.5, 48.0], [22.0, 62.0]] },
  { name: "Strait of Malacca", bounds: [[7.0, 98.0], [0.5, 105.5]] },
  { name: "Suez Canal", bounds: [[32.5, 31.5], [20.0, 35.5]] },
  { name: "Bab el-Mandeb", bounds: [[20.0, 38.0], [10.5, 46.5]] },
  { name: "Turkish Straits (Bosporus)", bounds: [[42.0, 27.5], [40.0, 30.5]] },
  { name: "Danish Straits", bounds: [[57.5, 9.5], [54.0, 14.5]] },
  { name: "Cape of Good Hope", bounds: [[-32.0, 16.5], [-37.0, 21.5]] },
  { name: "Panama Canal", bounds: [[10.5, -80.5], [7.5, -77.5]] },
];

const CORRIDOR_ZONES: { name: string; bounds: [[number, number], [number, number]] }[] = [
  { name: "West India & Sri Lanka", bounds: [[23.5, 66.0], [5.0, 82.0]] },
  { name: "Eastern Med & Aegean", bounds: [[38.0, 22.0], [30.5, 36.5]] },
  { name: "Strait of Gibraltar", bounds: [[38.5, -9.0], [34.5, 3.0]] },
  { name: "English Channel & ARA", bounds: [[54.0, -5.5], [49.0, 6.5]] },
  { name: "East / South China Sea", bounds: [[33.0, 113.0], [21.0, 125.0]] },
  { name: "US Gulf Coast", bounds: [[30.5, -98.0], [25.0, -87.0]] },
];

const PRIMARY_ZONE_STYLE = {
  color: "#06b6d4",
  weight: 2,
  dashArray: "6 4",
  fillColor: "#06b6d4",
  fillOpacity: 0.08,
};

const CORRIDOR_ZONE_STYLE = {
  color: "#6366f1",
  weight: 1.5,
  dashArray: "4 6",
  fillColor: "#6366f1",
  fillOpacity: 0.04,
};

const GATE_LINE_STYLE = {
  color: "#facc15",
  weight: 2.5,
  opacity: 0.9,
  dashArray: "8 6",
};

export const ChokepointLayer = React.memo(function ChokepointLayer({
  chokepoints,
  showChokepoints,
}: {
  chokepoints: Chokepoint[];
  showChokepoints: boolean;
}) {
  const preparedChokepoints = useMemo(() => {
    return chokepoints
      .map((cp) => {
        const pos = geojsonToLeaflet(cp.boundary_geojson);
        const gatePos = geojsonLineToLeaflet(cp.gate_line_geojson);
        if (pos.length === 0 && gatePos.length === 0) return null;
        const color = getCongestionColor(cp.congestion_status);
        return {
          cp,
          pos,
          gatePos,
          color,
          polyOptions: { color, weight: 2, fillOpacity: 0.15, dashArray: "5 5" },
        };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [chokepoints]);

  return (
    <>
      {showChokepoints &&
        preparedChokepoints.map(({ cp, pos, gatePos, color, polyOptions }) => (
          <React.Fragment key={`cp-${cp.id}`}>
            {pos.length > 0 && (
              <Polygon positions={pos} interactive={false} pathOptions={polyOptions}>
                <Tooltip permanent direction="center" className="chokepoint-tooltip">
                  <div style={{ textAlign: "center", fontSize: 11 }}>
                    <strong>{cp.name}</strong>
                    <br />
                    <span style={{ color }}>{`${cp.current_vessel_count || 0} vessels / 24h`}</span>
                  </div>
                </Tooltip>
              </Polygon>
            )}
            {gatePos.length >= 2 && (
              <Polyline positions={gatePos} pathOptions={GATE_LINE_STYLE}>
                <Tooltip sticky>
                  <div style={{ fontSize: 11 }}>
                    <strong>{cp.name}</strong> — Gate Line
                  </div>
                </Tooltip>
              </Polyline>
            )}
          </React.Fragment>
        ))}

      {PRIMARY_CHOKEPOINT_ZONES.map((zone) => (
        <Rectangle
          key={zone.name}
          bounds={zone.bounds}
          interactive={false}
          pathOptions={PRIMARY_ZONE_STYLE}
        />
      ))}

      {CORRIDOR_ZONES.map((zone) => (
        <Rectangle
          key={`corridor-${zone.name}`}
          bounds={zone.bounds}
          interactive={false}
          pathOptions={CORRIDOR_ZONE_STYLE}
        />
      ))}
    </>
  );
});
