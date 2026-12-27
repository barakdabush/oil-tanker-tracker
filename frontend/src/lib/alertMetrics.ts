import type { AlertDirection, AlertMetric } from "./types";

interface AlertMetricInfo {
  icon: string;
  label: string;
  /** The two compared values: what each one is and the time it covers */
  currentPeriod: string;
  beforePeriod: string;
  /** The same two periods in a few words, written on the bars */
  currentShort: string;
  beforeShort: string;
  targetKind: "port" | "chokepoint" | null;
  unitLabel: string;
  defaultThreshold: number;
  format: (value: number) => string; // always with its unit
}

export const ALERT_METRICS: Record<AlertMetric, AlertMetricInfo> = {
  port_wait_hours: {
    icon: "⏱️",
    label: "Port wait time",
    currentPeriod: "average of the last 7 days",
    beforePeriod: "average of the 7 days before that",
    currentShort: "last 7 days",
    beforeShort: "7 days before",
    targetKind: "port",
    unitLabel: "hours",
    defaultThreshold: 6,
    format: (v) => `${v.toFixed(1)} hours`,
  },
  port_waiting_ships: {
    icon: "⚓",
    label: "Ships waiting at port",
    currentPeriod: "waiting now",
    beforePeriod: "median of the last 7 days",
    currentShort: "now",
    beforeShort: "usual",
    targetKind: "port",
    unitLabel: "ships",
    defaultThreshold: 10,
    format: (v) => `${Math.round(v)} ships`,
  },
  chokepoint_transits: {
    icon: "🚢",
    label: "Strait traffic",
    currentPeriod: "entered in the last 24 hours",
    beforePeriod: "daily average of the 7 days before that",
    currentShort: "last 24 h",
    beforeShort: "usual day",
    targetKind: "chokepoint",
    unitLabel: "tankers a day",
    defaultThreshold: 20,
    format: (v) => `${Math.round(v)} tankers a day`,
  },
  brent_price: {
    icon: "🛢️",
    label: "Brent price",
    currentPeriod: "latest price",
    beforePeriod: "24 hours earlier",
    currentShort: "now",
    beforeShort: "24 h earlier",
    targetKind: null,
    unitLabel: "USD a barrel",
    defaultThreshold: 3,
    format: (v) => `$${v.toFixed(2)} a barrel`,
  },
};

export const ALERT_DIRECTIONS: Record<AlertDirection, string> = {
  any: "↕ rises or falls",
  up: "↑ rises",
  down: "↓ falls",
};

export function comparisonLabel(metric: AlertMetric): string {
  const { currentPeriod, beforePeriod } = ALERT_METRICS[metric];
  return `Compares: ${currentPeriod} with ${beforePeriod}`;
}
