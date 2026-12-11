"use client";

import React, { useMemo, useState } from "react";
import { ImageOverlay, Marker, Pane, Popup, TileLayer, useMap, useMapEvents } from "react-leaflet";
import L from "leaflet";
import { getSatelliteChipUrl } from "@/lib/api";
import type { SatelliteDetection } from "@/lib/types";
import { formatUtcDateTime } from "./utils";

export const HORMUZ_SAR_BOUNDS: [[number, number], [number, number]] = [
  [25.5, 55.0],
  [27.0, 57.5],
];

// Switch from the single wide-area overview overlay (~100 m/px) to native-resolution
// 512px slippy tiles (68 m/px down to 8.6 m/px) once the user zooms into Hormuz.
export const HIGH_RES_SAR_MIN_ZOOM = 11;

interface SatelliteLayerProps {
  detections: SatelliteDetection[];
  overlayUrl?: string | null;
  tileUrl?: string | null;
  overlayOpacity?: number;
  overlayBounds?: [[number, number], [number, number]];
  imageryUnavailable?: boolean;
  onImageryError?: () => void;
}

export const SAR_DARK_COLOR = "#22d3ee";    // Electric cyan (distinct from all vessel states)
export const SAR_MATCHED_COLOR = "#a3e635"; // Bright lime (distinct from all vessel states)

function formatSourceLabel(source: string): string {
  if (source === "copernicus_s1") return "ESA Sentinel-1 SAR";
  if (source === "gfw_sar") return "Global Fishing Watch SAR";
  return source;
}

function createSarIcon(isDark: boolean): L.DivIcon {
  if (isDark) {
    // Hollow electric cyan targeting reticle so the bright SAR ship return stays visible at center
    return L.divIcon({
      className: "sar-marker-icon",
      iconSize: [26, 26],
      iconAnchor: [13, 13],
      popupAnchor: [0, -13],
      html: `
        <div style="position:relative;width:26px;height:26px;display:flex;align-items:center;justify-content:center;">
          <div style="position:absolute;inset:1px;border-radius:50%;border:2px dashed ${SAR_DARK_COLOR};background:transparent;box-shadow:0 0 6px rgba(34,211,238,0.65);"></div>
          <div style="position:absolute;top:0;left:12px;width:2px;height:5px;background:${SAR_DARK_COLOR};"></div>
          <div style="position:absolute;bottom:0;left:12px;width:2px;height:5px;background:${SAR_DARK_COLOR};"></div>
          <div style="position:absolute;left:0;top:12px;width:5px;height:2px;background:${SAR_DARK_COLOR};"></div>
          <div style="position:absolute;right:0;top:12px;width:5px;height:2px;background:${SAR_DARK_COLOR};"></div>
        </div>
      `,
    });
  }

  // Hollow lime diamond ring for AIS-matched SAR targets (keeps center radar pixel unobstructed)
  return L.divIcon({
    className: "sar-marker-icon",
    iconSize: [20, 20],
    iconAnchor: [10, 10],
    popupAnchor: [0, -10],
    html: `
      <div style="position:relative;width:20px;height:20px;display:flex;align-items:center;justify-content:center;">
        <div style="width:12px;height:12px;background:transparent;border:2px solid ${SAR_MATCHED_COLOR};transform:rotate(45deg);box-shadow:0 0 6px rgba(163,230,53,0.75);"></div>
      </div>
    `,
  });
}

export const SatelliteLayer = React.memo(function SatelliteLayer({
  detections,
  overlayUrl,
  tileUrl,
  overlayOpacity = 0.78,
  overlayBounds = HORMUZ_SAR_BOUNDS,
  imageryUnavailable = false,
  onImageryError,
}: SatelliteLayerProps) {
  const map = useMap();
  const [isHighResZoom, setIsHighResZoom] = useState<boolean>(
    () => map.getZoom() >= HIGH_RES_SAR_MIN_ZOOM
  );
  const darkIcon = useMemo(() => createSarIcon(true), []);
  const matchedIcon = useMemo(() => createSarIcon(false), []);
  const [openPopupId, setOpenPopupId] = useState<string | null>(null);
  const [failedChipIds, setFailedChipIds] = useState<Record<string, boolean>>({});

  useMapEvents({
    zoomend: () => {
      const next = map.getZoom() >= HIGH_RES_SAR_MIN_ZOOM;
      setIsHighResZoom((prev) => (prev === next ? prev : next));
    },
  });

  const hasDetections = Boolean(detections && detections.length > 0);
  const hasImagery = !imageryUnavailable && Boolean(overlayUrl || tileUrl);
  if (!hasImagery && !hasDetections) return null;

  const useHighResTiles = Boolean(tileUrl) && isHighResZoom;

  return (
    <>
      {hasImagery && (
        <Pane name="satellite-sar-overlay-pane" style={{ zIndex: 350 }}>
          {useHighResTiles && tileUrl ? (
            <TileLayer
              key={tileUrl}
              url={tileUrl}
              bounds={overlayBounds}
              opacity={overlayOpacity}
              tileSize={512}
              zoomOffset={-1}
              minZoom={HIGH_RES_SAR_MIN_ZOOM}
              maxNativeZoom={14}
              maxZoom={18}
              keepBuffer={1}
              updateWhenZooming={false}
              updateWhenIdle={true}
              zIndex={350}
              eventHandlers={onImageryError ? { tileerror: () => onImageryError() } : undefined}
            />
          ) : overlayUrl ? (
            <ImageOverlay
              key={overlayUrl}
              url={overlayUrl}
              bounds={overlayBounds}
              opacity={overlayOpacity}
              zIndex={350}
              eventHandlers={onImageryError ? { error: () => onImageryError() } : undefined}
            />
          ) : null}
        </Pane>
      )}
      {hasDetections && (
        <Pane name="satellite-sar-pane" style={{ zIndex: 620 }}>
          {detections.map((det) => {
            const chipEligible =
              !imageryUnavailable &&
              det.source === "copernicus_s1" &&
              Boolean(det.scene_id) &&
              openPopupId === det.id &&
              !failedChipIds[det.id];
            const chipUrl =
              chipEligible && det.scene_id
                ? getSatelliteChipUrl(det.scene_id, det.latitude, det.longitude, 2)
                : null;

            return (
              <Marker
                key={`sat-${det.id}`}
                position={[det.latitude, det.longitude]}
                icon={det.is_dark ? darkIcon : matchedIcon}
                zIndexOffset={det.is_dark ? 200 : 100}
                eventHandlers={{
                  popupopen: () => setOpenPopupId(det.id),
                  popupclose: () => setOpenPopupId((cur) => (cur === det.id ? null : cur)),
                }}
              >
                <Popup pane="popupPane">
                  <div style={{ color: "#111", minWidth: 220, fontSize: 12, lineHeight: 1.45 }}>
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 4 }}>
                      <strong>🛰️ {formatSourceLabel(det.source)}</strong>
                      <span
                        style={{
                          padding: "2px 6px",
                          borderRadius: 4,
                          fontSize: 10,
                          fontWeight: 700,
                          background: det.is_dark ? "#cffafe" : "#ecfccb",
                          color: det.is_dark ? "#155e75" : "#3f6212",
                        }}
                      >
                        {det.is_dark ? "DARK (NO AIS)" : "AIS MATCHED"}
                      </span>
                    </div>
                    {chipUrl && (
                      <div style={{ margin: "6px 0 8px", textAlign: "center" }}>
                        <div
                          style={{
                            position: "relative",
                            width: 184,
                            height: 184,
                            margin: "0 auto",
                            borderRadius: 6,
                            overflow: "hidden",
                            background: "#060e18",
                            border: "1px solid #334155",
                          }}
                        >
                          {/* eslint-disable-next-line @next/next/no-img-element */}
                          <img
                            src={chipUrl}
                            alt="Zoomed Sentinel-1 SAR radar chip"
                            width={184}
                            height={184}
                            style={{ display: "block", width: "100%", height: "100%", objectFit: "cover" }}
                            onError={() =>
                              setFailedChipIds((prev) => ({ ...prev, [det.id]: true }))
                            }
                          />
                          <div
                            style={{
                              position: "absolute",
                              left: "50%",
                              top: "50%",
                              width: 24,
                              height: 24,
                              marginLeft: -12,
                              marginTop: -12,
                              borderRadius: "50%",
                              border: `1.5px dashed ${det.is_dark ? SAR_DARK_COLOR : SAR_MATCHED_COLOR}`,
                              pointerEvents: "none",
                            }}
                          />
                        </div>
                        <div style={{ fontSize: 10, color: "#475569", marginTop: 3 }}>
                          4 km × 4 km native SAR chip (~15 m/px)
                        </div>
                      </div>
                    )}
                    {imageryUnavailable && det.source === "copernicus_s1" && det.scene_id && (
                      <div
                        style={{
                          margin: "6px 0 8px",
                          padding: "6px 8px",
                          borderRadius: 5,
                          background: "#f1f5f9",
                          color: "#64748b",
                          fontSize: 11,
                        }}
                      >
                        SAR radar imagery temporarily unavailable
                      </div>
                    )}
                    <div>
                      <strong>Coords:</strong> {det.latitude.toFixed(4)}°N, {det.longitude.toFixed(4)}°E
                    </div>
                    <div>
                      <strong>Detected:</strong> {formatUtcDateTime(det.detected_at)}
                    </div>
                    {det.chokepoint_name && (
                      <div>
                        <strong>Zone:</strong> {det.chokepoint_name}
                      </div>
                    )}
                    {det.estimated_length_m != null && (
                      <div>
                        <strong>Est. Hull Length:</strong> ~{Math.round(det.estimated_length_m)} m
                      </div>
                    )}
                    {det.radar_strength_db != null && (
                      <div>
                        <strong>Radar Backscatter:</strong> {det.radar_strength_db.toFixed(1)} dB
                      </div>
                    )}
                    {det.matched_mmsi && (
                      <div style={{ marginTop: 4, paddingTop: 4, borderTop: "1px solid #e5e7eb" }}>
                        <strong>Matched AIS:</strong> {det.matched_vessel_name || `MMSI ${det.matched_mmsi}`}
                        {det.match_distance_km != null && ` (${det.match_distance_km.toFixed(1)} km)`}
                      </div>
                    )}
                    {det.detection_count > 1 && (
                      <div>
                        <strong>Cell Detections:</strong> {det.detection_count}
                      </div>
                    )}
                  </div>
                </Popup>
              </Marker>
            );
          })}
        </Pane>
      )}
    </>
  );
});
