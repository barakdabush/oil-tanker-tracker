import { useCallback, useEffect, useMemo, useState } from "react";
import { getAreaImageUrl, getAreaPasses, getAreaShips } from "@/lib/api";
import type { AreaPass, AreaPassesResponse, AreaShip } from "@/lib/types";
import { loadPicture, type Picture } from "./loadPicture";

export interface Spot {
  lat: number;
  lon: number;
}

export type Loaded<T> = { status: "loading" } | { status: "failed"; reason: string } | { status: "ready"; value: T };

const LOADING = { status: "loading" } as const;

/** Radar first: it also sees at night and through cloud. */
const newestPass = (passes: AreaPass[]) =>
  passes.findLast((p) => p.mission === "sentinel-1") ?? passes.at(-1) ?? null;

/** Choosing a spot on the map, its satellite passes, and the picture and ship positions of one pass. */
export function useSatelliteCompare() {
  const [isPicking, setIsPicking] = useState(false);
  const [spot, setSpot] = useState<Spot | null>(null);
  const [search, setSearch] = useState<Loaded<AreaPassesResponse>>(LOADING);
  const [passId, setPassId] = useState<string | null>(null);
  const [picture, setPicture] = useState<Loaded<Picture>>(LOADING);
  const [ships, setShips] = useState<Loaded<AreaShip[]>>(LOADING);

  const found = search.status === "ready" ? search.value : null;
  const pass = useMemo(() => found?.passes.find((p) => p.product_id === passId) ?? null, [found, passId]);

  useEffect(() => {
    if (!spot) return;
    const controller = new AbortController();
    getAreaPasses(spot, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        if (result.catalog_error) {
          setSearch({ status: "failed", reason: "Copernicus did not answer. Try again in a minute." });
          return;
        }
        setSearch({ status: "ready", value: result });
        setPassId(newestPass(result.passes)?.product_id ?? null);
      })
      .catch(() => {
        if (!controller.signal.aborted) setSearch({ status: "failed", reason: "Could not search for satellite images." });
      });
    return () => controller.abort();
  }, [spot]);

  useEffect(() => {
    if (!spot || !pass) return;
    const controller = new AbortController();
    let pictureUrl: string | null = null;
    setPicture(LOADING);
    setShips(LOADING);

    loadPicture(getAreaImageUrl(spot, pass.product_id), controller.signal).then((result) => {
      if (result.status === "ready") pictureUrl = result.value.url;
      if (!controller.signal.aborted) setPicture(result);
      else if (pictureUrl) URL.revokeObjectURL(pictureUrl);
    });
    getAreaShips(spot, pass.acquired_at, controller.signal)
      .then((result) => {
        if (!controller.signal.aborted) setShips({ status: "ready", value: result.ships });
      })
      .catch(() => {
        if (!controller.signal.aborted) setShips({ status: "failed", reason: "Could not load our ship positions." });
      });
    return () => {
      controller.abort();
      if (pictureUrl) URL.revokeObjectURL(pictureUrl);
    };
  }, [spot, pass]);

  const startPicking = useCallback(() => {
    setSpot(null);
    setIsPicking(true);
  }, []);
  const openSpot = useCallback((lat: number, lon: number) => {
    setIsPicking(false);
    setSearch(LOADING);
    setPassId(null);
    setSpot({ lat, lon });
  }, []);
  const close = useCallback(() => {
    setIsPicking(false);
    setSpot(null);
  }, []);

  return {
    isPicking,
    isOpen: isPicking || spot !== null,
    spot,
    search,
    found: spot ? found : null,
    pass,
    picture,
    ships,
    startPicking,
    openSpot,
    selectPass: setPassId,
    close,
  };
}

export type SatelliteCompare = ReturnType<typeof useSatelliteCompare>;
