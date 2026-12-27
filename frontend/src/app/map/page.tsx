"use client";

import { Suspense } from "react";
import dynamic from "next/dynamic";
import { useSearchParams } from "next/navigation";

// Leaflet must be rendered client-side only (no SSR)
const MapView = dynamic(() => import("@/components/MapView"), { ssr: false });
const StraitReplayMap = dynamic(() => import("@/components/strait-replay/StraitReplayMap"), { ssr: false });

/** `?strait=<id>&day=<YYYY-MM-DD>` shows how that count was made instead of the live map. */
function MapOrStraitReplay() {
  const params = useSearchParams();
  const strait = Number(params.get("strait"));
  const day = params.get("day");
  if (!strait) return <MapView />;
  return <StraitReplayMap key={`${strait}-${day}`} chokepointId={strait} day={day} />;
}

export default function MapPage() {
  return (
    <div className="map-page-wrapper">
      <Suspense>
        <MapOrStraitReplay />
      </Suspense>
    </div>
  );
}
