import type { AlertDirection, AlertMetric } from "./types";

interface AlertMetricInfo {
  icon: string;
  label: string;
  comparedTo: string;
  targetKind: "port" | "chokepoint" | null;
  unitLabel: string;
  defaultThreshold: number;
  format: (value: number) => string;
}

export const ALERT_METRICS: Record<AlertMetric, AlertMetricInfo> = {
  port_wait_hours: {
    icon: "⏱️",
    label: "Port wait time",
    comparedTo: "Last 7 days vs the 7 days before",
    targetKind: "port",
    unitLabel: "hours",
    defaultThreshold: 6,
    format: (v) => `${v.toFixed(1)} h`,
  },
  port_waiting_ships: {
    icon: "⚓",
    label: "Ships waiting at port",
    comparedTo: "Now vs the median of the last 7 days",
    targetKind: "port",
    unitLabel: "ships",
    defaultThreshold: 10,
    format: (v) => `${Math.round(v)} ships`,
  },
  chokepoint_transits: {
    icon: "🚢",
    label: "Strait traffic",
    comparedTo: "Last 24 h vs the daily average of the 7 days before",
    targetKind: "chokepoint",
    unitLabel: "tankers a day",
    defaultThreshold: 20,
    format: (v) => `${Math.round(v)} / day`,
  },
  brent_price: {
    icon: "🛢️",
    label: "Brent price",
    comparedTo: "Now vs 24 h earlier",
    targetKind: null,
    unitLabel: "USD",
    defaultThreshold: 3,
    format: (v) => `$${v.toFixed(2)}`,
  },
};

export const ALERT_DIRECTIONS: Record<AlertDirection, string> = {
  any: "↕ rises or falls",
  up: "↑ rises",
  down: "↓ falls",
};
