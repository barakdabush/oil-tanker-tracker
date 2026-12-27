"use client";

import React, { useMemo } from "react";
import { Polyline, Rectangle, Tooltip } from "react-leaflet";
import type { Chokepoint, MonitoredZone } from "@/lib/types";
import { getCongestionColor, geojsonLineToLeaflet } from "./utils";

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
  zones = [],
  showChokepoints,
}: {
  chokepoints: Chokepoint[];
  /** AIS fetch boxes served by the backend (/api/chokepoints/zones). */
  zones?: MonitoredZone[];
  showChokepoints: boolean;
}) {
  const preparedChokepoints = useMemo(() => {
    return chokepoints
      .map((cp) => {
        const line = geojsonLineToLeaflet(cp.gate_line_geojson);
        return line.length < 2 ? null : { cp, line, color: getCongestionColor(cp.congestion_status) };
      })
      .filter((x): x is NonNullable<typeof x> => x !== null);
  }, [chokepoints]);

  return (
    <>
      {showChokepoints &&
        preparedChokepoints.map(({ cp, line, color }) => (
          <Polyline key={`cp-${cp.id}`} positions={line} pathOptions={GATE_LINE_STYLE}>
            <Tooltip permanent direction="center" className="chokepoint-tooltip">
              <div style={{ textAlign: "center", fontSize: 11 }}>
                <strong>{cp.name}</strong>
                <br />
                <span style={{ color }}>
                  {cp.current_vessel_count == null ? "no ships heard here" : `${cp.current_vessel_count} passed in 24 h`}
                </span>
              </div>
            </Tooltip>
          </Polyline>
        ))}

      {zones.map((zone) => (
        <Rectangle
          key={`${zone.kind}-${zone.name}`}
          bounds={[
            [zone.max_lat, zone.min_lon],
            [zone.min_lat, zone.max_lon],
          ]}
          interactive={false}
          pathOptions={zone.kind === "primary" ? PRIMARY_ZONE_STYLE : CORRIDOR_ZONE_STYLE}
        />
      ))}
    </>
  );
});
