import type { EventPricePrediction, HorizonPrediction } from "@/lib/types";

/** One fixed window for every headline: picking the window with the biggest move would flatter the history. */
export const HISTORY_WINDOW = "3d";

export const HISTORY_WINDOWS = [
  { key: "4h", label: "4 hours" },
  { key: "24h", label: "24 hours" },
  { key: "3d", label: "3 days" },
  { key: "7d", label: "7 days" },
];

export const TOO_FEW_EVENTS = "Too few similar events";

export interface KnownHistory {
  eventCount: number;
  medianPct: number;
  lowestPct: number;
  highestPct: number;
}

/** Null when there were too few similar events to say anything. */
export function knownHistory(outcome: HorizonPrediction | undefined): KnownHistory | null {
  const history = outcome?.history;
  if (!history || history.median_pct == null || history.lowest_pct == null || history.highest_pct == null) return null;
  return {
    eventCount: history.event_count,
    medianPct: history.median_pct,
    lowestPct: history.lowest_pct,
    highestPct: history.highest_pct,
  };
}

export function formatMove(pct: number): string {
  const rounded = Math.abs(pct) < 0.05 ? 0 : pct;
  const sign = rounded > 0 ? "+" : rounded < 0 ? "−" : "";
  return `${sign}${Math.abs(rounded).toFixed(1)}%`;
}

/** The largest move of all headlines on the page, so that their bars can be compared with each other. */
export function sharedScalePct(predictions: (EventPricePrediction | null | undefined)[]): number {
  const moves = predictions.flatMap((prediction) => {
    const outcome = prediction?.horizons[HISTORY_WINDOW];
    const history = knownHistory(outcome);
    return history ? [history.lowestPct, history.highestPct, outcome?.actual_return_pct ?? 0] : [];
  });
  return Math.max(1, ...moves.map(Math.abs));
}
