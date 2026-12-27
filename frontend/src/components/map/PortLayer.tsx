"use client";

import React, { useEffect, useMemo, useState } from "react";
import { CircleMarker, Marker, Pane, Polygon, useMap, useMapEvents } from "react-leaflet";
import L from "leaflet";
import type { Port } from "@/lib/types";
import { geojsonMultiPolygonToLeaflet } from "./utils";

const PORT_BADGE_MIN_ZOOM = 6;
const PORT_ZONES_MIN_ZOOM = 8;
const PORT_DOT_HIT_PX = 10;

interface PreparedPort {
  port: Port;
  berthPolys: [number, number][][];
  anchoragePolys: [number, number][][];
  hasZones: boolean;
  badgePos: [number, number];
  badgeIcon: L.DivIcon | null;
}

const ANCHORAGE_BASE_STYLE = {
  color: "#f97316",
  weight: 1.5,
  dashArray: "5 4",
  fillColor: "#f97316",
  fillOpacity: 0.08,
};

const BERTH_BASE_STYLE = {
  color: "#38bdf8",
  weight: 1.5,
  fillColor: "#38bdf8",
  fillOpacity: 0.14,
};

const PORT_DOT_BASE_STYLE = {
  color: "#3b82f6",
  fillColor: "#3b82f6",
  fillOpacity: 0.6,
  weight: 1,
};

export const PortLayer = React.memo(function PortLayer({
  ports,
  showPorts,
  measureEnabled,
  onSelectPort,
}: {
  ports: Port[];
  showPorts: boolean;
  measureEnabled: boolean;
  onSelectPort: (port: Port) => void;
}) {
  const map = useMap();
  const [showBadges, setShowBadges] = useState<boolean>(() => map.getZoom() >= PORT_BADGE_MIN_ZOOM);
  const [showZones, setShowZones] = useState<boolean>(() => map.getZoom() >= PORT_ZONES_MIN_ZOOM);

  useMapEvents({
    // The vessel canvas lies over the port dots and takes their DOM events, so hit-test
    // on map clicks instead (a click on a vessel never reaches the map).
    click: (e) => {
      if (!showPorts || measureEnabled) return;
      let nearest: Port | null = null;
      let nearestPx = PORT_DOT_HIT_PX;
      for (const port of ports) {
        const px = map.latLngToContainerPoint([port.latitude, port.longitude]).distanceTo(e.containerPoint);
        if (px <= nearestPx) {
          nearest = port;
          nearestPx = px;
        }
      }
      if (nearest) onSelectPort(nearest);
    },
    zoomend: () => {
      const z = map.getZoom();
      setShowBadges((prev) => {
        const next = z >= PORT_BADGE_MIN_ZOOM;
        return prev === next ? prev : next;
      });
      setShowZones((prev) => {
        const next = z >= PORT_ZONES_MIN_ZOOM;
        return prev === next ? prev : next;
      });
    },
  });

  // Dedicated Canvas renderers avoid hundreds of SVG <path> elements for ports & zones
  const dotRenderer = useMemo(() => L.canvas({ padding: 0.5 }), []);
  const zoneRenderer = useMemo(() => L.canvas({ padding: 0.5, pane: "portZonesPane" }), []);

  useEffect(() => {
    return () => {
      dotRenderer.remove();
      zoneRenderer.remove();
    };
  }, [dotRenderer, zoneRenderer]);

  const dotPathOptions = useMemo(() => ({ ...PORT_DOT_BASE_STYLE, renderer: dotRenderer }), [dotRenderer]);
  const anchoragePathOptions = useMemo(() => ({ ...ANCHORAGE_BASE_STYLE, renderer: zoneRenderer }), [zoneRenderer]);
  const berthPathOptions = useMemo(() => ({ ...BERTH_BASE_STYLE, renderer: zoneRenderer }), [zoneRenderer]);

  // Pre-parse GeoJSON polygons and cache L.divIcon instances once per ports array change
  const preparedPorts = useMemo<PreparedPort[]>(() => {
    return ports.map((port) => {
      const berthPolys = geojsonMultiPolygonToLeaflet(port.berth_boundary_geojson);
      const anchoragePolys = geojsonMultiPolygonToLeaflet(port.anchorage_boundary_geojson);
      const hasZones = berthPolys.length > 0 || anchoragePolys.length > 0;
      const inside = port.live_berthed_count ?? null;
      const cap = port.max_parallel_berths ?? null;
      const avg = port.avg_berthed_count ?? null;
      const usage = port.usage_level ?? null;

      const usageColor =
        usage === "full"
          ? "#ef4444"
          : usage === "high"
          ? "#f59e0b"
          : usage === "normal"
          ? "#38bdf8"
          : "#94a3b8";
      // Place the berth counter pill cleanly on the top edge of the blue berth square
      let badgePos: [number, number] = [port.latitude, port.longitude];
      if (berthPolys.length > 0) {
        let maxLat = -90;
        let minLon = 180;
        let maxLon = -180;
        for (const ring of berthPolys) {
          for (const [lat, lon] of ring) {
            if (lat > maxLat) maxLat = lat;
            if (lon < minLon) minLon = lon;
            if (lon > maxLon) maxLon = lon;
          }
        }
        if (maxLat > -90 && minLon < 180) {
          badgePos = [maxLat, (minLon + maxLon) / 2];
        }
      }

      const showCounterBadge = berthPolys.length > 0 || Boolean(inside);
      const countText = inside == null ? "No data" : cap ? `${inside}/${cap}` : `${inside}`;
      const avgText = avg != null ? ` · avg ${avg.toFixed(1)}` : "";
      const badgeIcon = showCounterBadge
        ? L.divIcon({
            className: "port-berth-counter-icon",
            iconSize: [0, 0],
            iconAnchor: [0, 18],
            html: `<div style="display:inline-flex;align-items:center;gap:4px;transform:translate(-50%,0);white-space:nowrap;padding:2px 6px;border-radius:999px;background:rgba(15,23,42,0.88);border:1px solid ${usageColor};color:#f8fafc;font-size:10px;font-weight:700;font-family:Inter,system-ui,sans-serif;box-shadow:0 2px 6px rgba(0,0,0,0.45);cursor:pointer;line-height:1.2;"><span style="width:6px;height:6px;border-radius:50%;background:${usageColor};display:inline-block;flex-shrink:0;"></span><span>${countText}</span><span style="color:#94a3b8;font-weight:500;">${avgText}</span></div>`,
          })
        : null;

      return {
        port,
        berthPolys,
        anchoragePolys,
        hasZones,
        badgePos,
        badgeIcon,
      };
    });
  }, [ports]);

  if (!showPorts || preparedPorts.length === 0) return null;

  return (
    <>
      <Pane name="portZonesPane" style={{ zIndex: 350, pointerEvents: "none" }}>
        {showZones &&
          preparedPorts.map((item) => {
            if (!item.hasZones) return null;
            return (
              <React.Fragment key={`port-zones-${item.port.id}`}>
                {item.anchoragePolys.map((positions, idx) => (
                  <Polygon
                    key={`port-anch-${item.port.id}-${idx}`}
                    positions={positions}
                    interactive={false}
                    pathOptions={anchoragePathOptions}
                  />
                ))}
                {item.berthPolys.map((positions, idx) => (
                  <Polygon
                    key={`port-berth-${item.port.id}-${idx}`}
                    positions={positions}
                    interactive={false}
                    pathOptions={berthPathOptions}
                  />
                ))}
              </React.Fragment>
            );
          })}
      </Pane>

      {preparedPorts.map((item) => {
        return (
          <React.Fragment key={`port-${item.port.id}`}>
            <CircleMarker
              center={[item.port.latitude, item.port.longitude]}
              radius={5}
              interactive={false}
              pathOptions={dotPathOptions}
            />
            {showBadges && item.badgeIcon && (
              <Marker
                position={item.badgePos}
                icon={item.badgeIcon}
                interactive={!measureEnabled}
                zIndexOffset={120}
                eventHandlers={{ click: () => onSelectPort(item.port) }}
              />
            )}
          </React.Fragment>
        );
      })}
    </>
  );
});
