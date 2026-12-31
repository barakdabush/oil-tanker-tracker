import { useEffect, useCallback, useRef } from "react";
import L from "leaflet";
import { useMap } from "react-leaflet";
import type { Vessel } from "@/lib/types";

export interface ViewportBounds {
  south: number;
  west: number;
  north: number;
  east: number;
}

export function ViewportFetcher({
  apiBase,
  onVesselsLoaded,
  sanctionedOnly = false,
}: {
  apiBase: string;
  onVesselsLoaded: (vessels: Vessel[], viewportBounds?: ViewportBounds) => void;
  sanctionedOnly?: boolean;
}) {
  const map = useMap();
  const lastBoundsRef = useRef<L.LatLngBounds | null>(null);
  const debounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const fetchViewport = useCallback(async () => {
    const bounds = map.getBounds();

    if (lastBoundsRef.current) {
      const prev = lastBoundsRef.current;
      const latSpan = Math.abs(bounds.getNorth() - bounds.getSouth());
      const lonSpan = Math.abs(bounds.getEast() - bounds.getWest());
      const prevLatSpan = Math.abs(prev.getNorth() - prev.getSouth());
      const prevLonSpan = Math.abs(prev.getEast() - prev.getWest());
      const latDiff = Math.abs(bounds.getCenter().lat - prev.getCenter().lat);
      const lonDiff = Math.abs(bounds.getCenter().lng - prev.getCenter().lng);
      const spanChanged =
        Math.abs(latSpan - prevLatSpan) > prevLatSpan * 0.15 ||
        Math.abs(lonSpan - prevLonSpan) > prevLonSpan * 0.15;
      if (!spanChanged && latDiff < latSpan * 0.15 && lonDiff < lonSpan * 0.15) return;
    }

    lastBoundsRef.current = bounds;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    const vpBounds: ViewportBounds = {
      south: bounds.getSouth(),
      west: bounds.getWest(),
      north: bounds.getNorth(),
      east: bounds.getEast(),
    };

    const params = new URLSearchParams({
      lat_min: vpBounds.south.toFixed(5),
      lon_min: vpBounds.west.toFixed(5),
      lat_max: vpBounds.north.toFixed(5),
      lon_max: vpBounds.east.toFixed(5),
      seen_within_hours: "48",
      limit: "3000",
    });
    if (sanctionedOnly) params.set("sanctioned_only", "true");

    try {
      const res = await fetch(`${apiBase}/api/vessels?${params}`, { signal: controller.signal });
      if (!res.ok || controller.signal.aborted) return;
      const data = await res.json();
      if (!controller.signal.aborted && Array.isArray(data?.vessels)) {
        onVesselsLoaded(data.vessels, vpBounds);
      }
    } catch (_) {}
  }, [map, apiBase, onVesselsLoaded, sanctionedOnly]);

  useEffect(() => {
    const handler = () => {
      if (debounceRef.current) clearTimeout(debounceRef.current);
      debounceRef.current = setTimeout(fetchViewport, 600);
    };
    map.on("moveend", handler);
    fetchViewport();
    return () => {
      map.off("moveend", handler);
      if (debounceRef.current) clearTimeout(debounceRef.current);
      abortRef.current?.abort();
      lastBoundsRef.current = null; // The cancelled request must be sent again after a remount
    };
  }, [map, fetchViewport]);

  return null;
}
