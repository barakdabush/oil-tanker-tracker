"use client";

import React, { useMemo } from "react";
import { Polygon, Polyline, Rectangle, Tooltip } from "react-leaflet";
import type { Chokepoint, MonitoredZone } from "@/lib/types";
import { getCongestionColor, geojsonLineToLeaflet, geojsonToLeaflet } from "./utils";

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
