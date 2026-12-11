"use client";

import React, { useEffect, useMemo, useState } from "react";
import { CircleMarker, Marker, Pane, Polygon, Popup, useMap, useMapEvents } from "react-leaflet";
import L from "leaflet";
import type { Port } from "@/lib/types";
import { geojsonMultiPolygonToLeaflet } from "./utils";

const PORT_BADGE_MIN_ZOOM = 6;
const PORT_ZONES_MIN_ZOOM = 8;

interface PreparedPort {
  port: Port;
  berthPolys: [number, number][][];
  anchoragePolys: [number, number][][];
  hasZones: boolean;
  inside: number;
  waiting: number;
  cap: number | null;
  avg: number | null;
  util: number | null;
  usageColor: string;
  usageLabel: string;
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

function renderPortPopup(item: PreparedPort) {
  const { port, hasZones, inside, waiting, cap, avg, util, usageColor, usageLabel } = item;
  return (
    <div style={{ color: "#111", minWidth: 190, fontSize: 12 }}>
      <strong>⚓ {port.name}</strong>
      <div style={{ fontSize: 11.5, color: "#475569" }}>
        {port.country} · {port.region}
      </div>
      <div
        style={{
          marginTop: 6,
          padding: "5px 7px",
          borderRadius: 6,
          background: "#f8fafc",
          border: "1px solid #e2e8f0",
          display: "grid",
          gap: 3,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
          <span style={{ color: "#64748b" }}>Inside Berth:</span>
          <strong style={{ color: "#0f172a" }}>
            {cap ? `${inside} / ${cap}` : inside}
            {util != null ? (
              <span style={{ color: usageColor, marginLeft: 4 }}>
                ({Math.round(util)}% · {usageLabel})
              </span>
            ) : null}
          </strong>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
          <span style={{ color: "#64748b" }}>30d Avg Inside:</span>
          <strong>{avg != null ? `${avg.toFixed(1)} vessels` : "—"}</strong>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", gap: 10 }}>
          <span style={{ color: "#64748b" }}>Queue Waiting:</span>
          <strong style={{ color: waiting > 0 ? "#d97706" : "#334155" }}>{waiting}</strong>
        </div>
      </div>
      {hasZones && (
        <div style={{ fontSize: 10, color: "#0284c7", marginTop: 4 }}>
          Berth &amp; Anchorage zones mapped
        </div>
      )}
      <div style={{ marginTop: 6 }}>
        <a
          href={`/ports?port_id=${port.id}`}
          style={{ fontSize: 11, fontWeight: 600, color: "#0284c7", textDecoration: "underline" }}
        >
          View Port Stats →
        </a>
      </div>
    </div>
  );
}

export const PortLayer = React.memo(function PortLayer({
  ports,
  showPorts,
  measureEnabled,
}: {
  ports: Port[];
  showPorts: boolean;
  measureEnabled: boolean;
}) {
  const map = useMap();
  const [showBadges, setShowBadges] = useState<boolean>(() => map.getZoom() >= PORT_BADGE_MIN_ZOOM);
  const [showZones, setShowZones] = useState<boolean>(() => map.getZoom() >= PORT_ZONES_MIN_ZOOM);

  useMapEvents({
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
      const inside = port.live_berthed_count ?? 0;
      const waiting = port.live_waiting_count ?? 0;
      const cap = port.max_parallel_berths ?? null;
      const avg = port.avg_berthed_count ?? null;
      const util = port.berth_utilization_pct ?? null;
      const usage = port.usage_level ?? null;

      const usageColor =
        usage === "full"
          ? "#ef4444"
          : usage === "high"
          ? "#f59e0b"
          : usage === "normal"
          ? "#38bdf8"
          : "#94a3b8";
      const usageLabel =
        usage === "full"
          ? "Full"
          : usage === "high"
          ? "High"
          : usage === "normal"
          ? "Normal"
          : "Low";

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

      const showCounterBadge = berthPolys.length > 0 || inside > 0;
      const countText = cap ? `${inside}/${cap}` : `${inside}`;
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
        inside,
        waiting,
        cap,
        avg,
        util,
        usageColor,
        usageLabel,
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
        const popupBody = renderPortPopup(item);
        return (
          <React.Fragment key={`port-${item.port.id}`}>
            <CircleMarker
              center={[item.port.latitude, item.port.longitude]}
              radius={5}
              interactive={!measureEnabled}
              pathOptions={dotPathOptions}
            >
              <Popup>{popupBody}</Popup>
            </CircleMarker>
            {showBadges && item.badgeIcon && (
              <Marker
                position={item.badgePos}
                icon={item.badgeIcon}
                interactive={!measureEnabled}
                zIndexOffset={120}
              >
                <Popup>{popupBody}</Popup>
              </Marker>
            )}
          </React.Fragment>
        );
      })}
    </>
  );
});
