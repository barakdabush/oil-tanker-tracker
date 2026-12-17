"use client";

import { useEffect, useMemo, useRef, useState } from "react";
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

/** Zoomed in, the world grid's 0.2° cells read as blocks. From DETAIL_MIN_ZOOM the
 *  map loads tiles of the area on screen on a finer grid, one level per zoom band,
 *  so a cell stays roughly 2–4 px wide at any zoom. Finest level first. */
export const DETAIL_LEVELS = [
  { minZoom: 10, tile: 1, cell: 0.005 },
  { minZoom: 9, tile: 2, cell: 0.0125 },
  { minZoom: 7, tile: 5, cell: 0.025 },
  { minZoom: 6, tile: 10, cell: 0.05 },
  { minZoom: 5, tile: 20, cell: 0.1 },
] as const;
export const DETAIL_MIN_ZOOM = 5;
/** More tiles than this on screen (a big desktop window): use the next coarser level
 *  rather than fire a burst of scans. */
const MAX_DETAIL_TILES = 12;
const TILE_TTL_MS = 60 * 60 * 1000; // the backend caches each tile for an hour
const TILE_RETRY_MS = 60 * 1000;

type TileEntry = { at: number; data: TrafficLanesResponse | null }; // null: failed
const tileCache = new Map<string, TileEntry>();
const inflight = new Set<string>();

function tilesAt(size: number, south: number, west: number, north: number, east: number): string[] | null {
  const s = Math.max(-80, south);
  const n = Math.min(85, north);
  const out: string[] = [];
  for (let lat = Math.floor(s / size) * size; lat < n; lat += size) {
    for (let x = Math.floor(west / size) * size; x < east; x += size) {
      const lon = ((((x + 180) % 360) + 360) % 360) - 180; // wrapped world copies
      const k = `${size}:${lat}:${lon}`;
      if (!out.includes(k)) out.push(k);
      if (out.length > MAX_DETAIL_TILES) return null;
    }
  }
  return out;
}

/** Tiles ("size:lat:lon", south-west corners) covering the view at the finest level
 *  the zoom allows, or null when the world grid should be shown. */
export function visibleTiles(
  zoom: number,
  south: number,
  west: number,
  north: number,
  east: number,
): string[] | null {
  if (zoom < DETAIL_MIN_ZOOM || east - west >= 360) return null;
  for (const lvl of DETAIL_LEVELS) {
    if (zoom < lvl.minZoom) continue;
    const t = tilesAt(lvl.tile, south, west, north, east);
    if (t) return t;
  }
  return null;
}

export interface PathsView {
  /** Showing fine-grid tiles rather than the world grid. */
  detail: boolean;
  /** Tiles for this view are still loading (the last complete drawing shows meanwhile). */
  loading: boolean;
  /** Busiest cell on screen's grid, for the legend. */
  maxVessels: number;
}

/**
 * Most common vessel paths: every tanker track of the last N days stacked on a grid,
 * coloured by how many distinct vessels crossed each cell.
 *
 * Zoomed out it draws the world grid (`data`). Zoomed in it loads the tiles on
 * screen on a grid matched to the zoom and draws those instead. While they load,
 * whatever was drawn last stays up (the world grid at first); if one fails, the
 * world grid shows.
 *
 * Drawn imperatively on one canvas (thousands of cells), below vessels and trails,
 * with a single hover tooltip looked up from the grid instead of one per cell.
 */
export function PathsLayer({
  data,
  apiBase,
  days,
  onView,
}: {
  data: TrafficLanesResponse | null;
  apiBase: string;
  days: number;
  onView?: (v: PathsView) => void;
}) {
  const map = useMap();
  const [tiles, setTiles] = useState<string[] | null>(null);
  const [tick, setTick] = useState(0); // bumped when a tile answers
  const mounted = useRef(true);

  useEffect(() => {
    mounted.current = true;
    const update = () => {
      const b = map.getBounds();
      const next = visibleTiles(map.getZoom(), b.getSouth(), b.getWest(), b.getNorth(), b.getEast());
      setTiles((prev) =>
        prev && next && prev.length === next.length && prev.every((k, i) => k === next[i]) ? prev : next,
      );
    };
    update();
    map.on("moveend", update);
    return () => {
      mounted.current = false;
      map.off("moveend", update);
    };
  }, [map]);

  useEffect(() => {
    if (!tiles) return;
    for (const k of tiles) {
      const key = `${days}|${k}`;
      const hit = tileCache.get(key);
      if (hit && Date.now() - hit.at < (hit.data ? TILE_TTL_MS : TILE_RETRY_MS)) continue;
      if (inflight.has(key)) continue;
      inflight.add(key);
      const [size, lat, lon] = k.split(":");
      fetch(`${apiBase}/api/vessels/lanes?days=${days}&tile_size=${size}&tile_lat=${lat}&tile_lon=${lon}`)
        .then((r) => (r.ok ? r.json() : null))
        .then((json) => {
          const ok = json && Array.isArray(json.cells);
          // A failed refresh keeps the tile already loaded.
          if (ok || !hit?.data) tileCache.set(key, { at: Date.now(), data: ok ? json : null });
          else tileCache.set(key, { at: Date.now() - TILE_TTL_MS + TILE_RETRY_MS, data: hit.data });
        })
        .catch(() => {
          if (!hit?.data) tileCache.set(key, { at: Date.now(), data: null });
        })
        .finally(() => {
          inflight.delete(key);
          if (mounted.current) setTick((t) => t + 1);
        });
    }
  }, [tiles, days, apiBase]);

  // Last complete drawing, kept up while the next zoom level's tiles load so zooming
  // does not flash back to the coarse world grid.
  const lastGood = useRef<{ days: number; grids: TrafficLanesResponse[]; detail: boolean } | null>(null);
  const view = useMemo(() => {
    const world = { grids: data ? [data] : [], detail: false, loading: false };
    let v = world;
    if (tiles) {
      const got = tiles.map((k) => tileCache.get(`${days}|${k}`));
      if (got.some((g) => !g)) {
        const keep = lastGood.current?.days === days ? lastGood.current : null;
        return { grids: keep?.grids ?? world.grids, detail: keep?.detail ?? false, loading: true };
      }
      if (got.every((g) => g!.data)) {
        v = { grids: got.map((g) => g!.data!), detail: true, loading: false };
      }
    }
    if (v.grids.length) lastGood.current = { days, grids: v.grids, detail: v.detail };
    return v;
    // tick: re-read the tile cache when a tile answers
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tiles, days, data, tick]);

  const maxVessels = view.grids.reduce((m, g) => Math.max(m, g.max_vessels), 0);
  useEffect(() => {
    onView?.({ detail: view.detail, loading: view.loading, maxVessels });
  }, [onView, view.detail, view.loading, maxVessels]);

  const grids = view.grids;
  useEffect(() => {
    const first = grids[0];
    if (!first || grids.every((g) => !Array.isArray(g.cells) || g.cells.length === 0)) return;

    if (!map.getPane(PANE)) {
      const pane = map.createPane(PANE);
      pane.style.zIndex = "350"; // above tiles, below overlays (trails, markers)
      pane.style.pointerEvents = "none";
    }
    const renderer = L.canvas({ pane: PANE, padding: 0.5 });
    const group = L.layerGroup();
    const size = first.cell_deg;
    const minVessels = first.min_vessels;
    const max = Math.max(...grids.map((g) => g.max_vessels));
    const p90 = Math.max(...grids.map((g) => g.p90_vessels));
    const top = Math.min(max, Math.max(p90 * 1.5, minVessels + 1));
    const byKey = new Map<string, number>();

    // Draw quiet cells first so busy lanes sit on top where they touch.
    const cells = grids.flatMap((g) => g.cells).sort((a, b) => a.vessels - b.vessels);
    for (const c of cells) {
      const t = laneIntensity(c.vessels, minVessels, top);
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
        `<div style="font-size:11px"><strong>${v} vessel${v === 1 ? "" : "s"}</strong> passed here<br/>last ${first.days} days</div>`,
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
  }, [map, grids]);

  return null;
}
