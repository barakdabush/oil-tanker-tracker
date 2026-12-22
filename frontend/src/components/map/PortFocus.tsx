import { useEffect } from "react";
import { useMap } from "react-leaflet";
import type { Port } from "@/lib/types";

/** Keeps the selected port on screen when the panel under the map shrinks it. */
export function PortFocus({ port }: { port: Port }) {
  const map = useMap();

  useEffect(() => {
    const reveal = () => map.panInside([port.latitude, port.longitude], { padding: [60, 60] });
    reveal();
    map.on("resize", reveal);
    return () => {
      map.off("resize", reveal);
    };
  }, [map, port]);

  return null;
}
