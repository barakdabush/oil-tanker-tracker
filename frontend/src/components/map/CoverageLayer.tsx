"use client";

import React from "react";
import { Rectangle, Tooltip } from "react-leaflet";
import type { CoverageCell, CoverageLevel } from "@/lib/types";

const LEVEL_STYLE: Record<CoverageLevel, { color: string; fillOpacity: number; label: string } | null> = {
  high: { color: "#22c55e", fillOpacity: 0.1, label: "High confidence" },
  medium: { color: "#eab308", fillOpacity: 0.16, label: "Medium confidence" },
  low: { color: "#f97316", fillOpacity: 0.24, label: "Low confidence" },
  gone_quiet: { color: "#ef4444", fillOpacity: 0.32, label: "Normally busy, silent now (possible blind spot)" },
  no_data: null, // open sea: draw nothing
};

export const CoverageLayer = React.memo(function CoverageLayer({
  cells,
  show,
}: {
  cells: CoverageCell[];
  show: boolean;
}) {
  if (!show) return null;
  return (
    <>
      {cells.map((c) => {
        const style = LEVEL_STYLE[c.level];
        if (!style) return null;
        return (
          <Rectangle
            key={`cov-${c.lat}-${c.lon}`}
            bounds={[
              [c.lat, c.lon],
              [c.lat + c.size_deg, c.lon + c.size_deg],
            ]}
            pathOptions={{ color: style.color, weight: 0.5, fillColor: style.color, fillOpacity: style.fillOpacity }}
          >
            <Tooltip sticky>
              <div style={{ fontSize: 11 }}>
                <strong>{style.label}</strong>
                <br />
                {c.vessels_now} vessels now · {c.sources_now} feed{c.sources_now === 1 ? "" : "s"}
                <br />
                {c.newest_age_min === null ? "no recent position" : `newest ${Math.round(c.newest_age_min)} min ago`}
                <br />
                {c.vessels_7d} vessels in 7d
              </div>
            </Tooltip>
          </Rectangle>
        );
      })}
    </>
  );
});
