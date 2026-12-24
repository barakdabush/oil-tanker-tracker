import { useCallback, useEffect, useState } from "react";

const STORAGE_KEY = "map-ship-colour";

export type ShipColour = "status" | "type";

/** What the colour of a ship on the map means, remembered on this device. */
export function useShipColour(): [ShipColour, (next: ShipColour) => void] {
  const [colour, setColour] = useState<ShipColour>("status");

  // After the first render, because the server has no saved choice to render
  useEffect(() => {
    try {
      if (localStorage.getItem(STORAGE_KEY) === "type") setColour("type");
    } catch {
      // Storage blocked: use the default
    }
  }, []);

  const choose = useCallback((next: ShipColour) => {
    setColour(next);
    try {
      localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // Storage blocked: the choice lasts until the page closes
    }
  }, []);
  return [colour, choose];
}
