"use client";

import { useEffect } from "react";
import { useMap } from "react-leaflet";
import L from "leaflet";
import type { TrafficLanesResponse } from "@/lib/types";

const PANE = "traffic-lanes-pane";

/** Colour stops from quiet lane to the busiest corridors (reads on the dark base map). */
const RAMP: [number, [number, number, number]][] = [
  [0.0, [37, 99, 235]], // blue
  [0.35, [6, 182, 212]], // cyan
  [0.65, [250, 204, 21]], // yellow
  [0.85, [249, 115, 22]], // orange
  [1.0, [254, 243, 199]], // near white
];

/** 0..1 intensity on a log scale, saturating at a busy-but-not-extreme count so one
 *  jammed strait does not wash every other lane out to the faintest shade. */
export function laneIntensity(vessels: number, minVessels: number, top: number): number {
  const lo = Math.max(1, minVessels);
  const hi = Math.max(top, lo + 1);
  if (vessels <= lo) return 0;
  return Math.min(1, Math.log(vessels / lo) / Math.log(hi / lo));
}

export function laneColor(t: number): string {
  for (let i = 1; i < RAMP.length; i++) {
    const [t1, c1] = RAMP[i];
    if (t <= t1) {
      const [t0, c0] = RAMP[i - 1];
      const f = (t - t0) / (t1 - t0);
      const c = c0.map((v, j) => Math.round(v + (c1[j] - v) * f));
      return `rgb(${c[0]},${c[1]},${c[2]})`;
    }
  }
  const c = RAMP[RAMP.length - 1][1];
  return `rgb(${c[0]},${c[1]},${c[2]})`;
}

/**
 * Most common vessel paths: every tanker track of the last N days stacked on a grid,
 * coloured by how many distinct vessels crossed each cell.
 *
 * Drawn imperatively on one canvas (thousands of cells), below vessels and trails,
 * with a single hover tooltip looked up from the grid instead of one per cell.
 */
export function PathsLayer({ data }: { data: TrafficLanesResponse | null }) {
  const map = useMap();

  useEffect(() => {
    if (!data || !Array.isArray(data.cells) || data.cells.length === 0) return;

    if (!map.getPane(PANE)) {
      const pane = map.createPane(PANE);
      pane.style.zIndex = "350"; // above tiles, below overlays (trails, markers)
      pane.style.pointerEvents = "none";
    }
    const renderer = L.canvas({ pane: PANE, padding: 0.5 });
    const group = L.layerGroup();
    const size = data.cell_deg;
    const top = Math.min(data.max_vessels, Math.max(data.p90_vessels * 1.5, data.min_vessels + 1));
    const byKey = new Map<string, number>();

    // Draw quiet cells first so busy lanes sit on top where they touch.
    const cells = [...data.cells].sort((a, b) => a.vessels - b.vessels);
    for (const c of cells) {
      const t = laneIntensity(c.vessels, data.min_vessels, top);
      const color = laneColor(t);
      byKey.set(`${Math.round(c.lat / size)}:${Math.round(c.lon / size)}`, c.vessels);
      L.rectangle(
        [
          [c.lat, c.lon],
          [c.lat + size, c.lon + size],
        ],
        {
          renderer,
          interactive: false,
          stroke: false,
          color,
          opacity: 0.3 + 0.55 * t,
          fillColor: color,
          fillOpacity: 0.3 + 0.55 * t,
        },
      ).addTo(group);
    }
    group.addTo(map);

    // Zoomed out, a cell is about a pixel wide and the canvas draws lanes as broken
    // specks. A same-coloured outline gives every cell a minimum on-screen width;
    // zoomed in, cells are big enough on their own and the outline would double the
    // opacity at shared edges.
    const applyMinWidth = () => {
      const cellPx = (size / 360) * 256 * Math.pow(2, map.getZoom());
      const weight = cellPx >= 4 ? 0 : Math.min(3, 4 - cellPx);
      group.eachLayer((l) => (l as L.Rectangle).setStyle({ stroke: weight > 0, weight }));
    };
    applyMinWidth();
    map.on("zoomend", applyMinWidth);

    const tip = L.tooltip({ direction: "top", offset: [0, -6], className: "paths-tooltip" });
    const onMove = (e: L.LeafletMouseEvent) => {
      const lon = ((((e.latlng.lng + 180) % 360) + 360) % 360) - 180; // wrapped world copies
      const v = byKey.get(`${Math.floor(e.latlng.lat / size)}:${Math.floor(lon / size)}`);
      if (v === undefined) {
        if (map.hasLayer(tip)) map.closeTooltip(tip);
        return;
      }
      tip.setLatLng(e.latlng).setContent(
        `<div style="font-size:11px"><strong>${v} vessel${v === 1 ? "" : "s"}</strong> passed here<br/>last ${data.days} days</div>`,
      );
      if (!map.hasLayer(tip)) tip.openOn(map);
    };
    const onOut = () => {
      if (map.hasLayer(tip)) map.closeTooltip(tip);
    };
    map.on("mousemove", onMove);
    map.on("mouseout", onOut);

    return () => {
      map.off("mousemove", onMove);
      map.off("mouseout", onOut);
      map.off("zoomend", applyMinWidth);
      if (map.hasLayer(tip)) map.closeTooltip(tip);
      group.remove();
      renderer.remove();
    };
  }, [map, data]);

  return null;
}
