import type { AreaShip } from "@/lib/types";

/** How sure AIS is about the place of a ship at the moment of the picture. */
export const CERTAINTY: Record<AreaShip["certainty"], { label: string; color: string; dash?: string }> = {
  still: { label: "lying still", color: "#a3e635" },
  moving: { label: "moving: near its line", color: "#fb923c", dash: "4 4" },
  one_report: { label: "heard only before or only after", color: "#cbd5e1", dash: "2 5" },
};

export const CERTAINTIES = Object.keys(CERTAINTY) as AreaShip["certainty"][];
