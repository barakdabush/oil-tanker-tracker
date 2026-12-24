import type { JourneyEndpoint, JourneyLoad, STSFlow, STSJourneyShip } from "@/lib/types";
import { STS_COLOR_A, STS_COLOR_B } from "../map/utils";

export const SHIP_COLORS = [STS_COLOR_A, STS_COLOR_B];

export const shipName = (ship: STSJourneyShip) => ship.name || `MMSI ${ship.mmsi}`;

export const LOAD_COLORS = { loaded: "#f59e0b", empty: "#64748b", unknown: "#334155" } as const;

export const LOAD_LABELS: Record<JourneyLoad, string> = { loaded: "loaded", empty: "empty", unknown: "load unknown" };

export const CARGO_LABELS = {
  confirmed: "Oil moved",
  possible: "Possibly moved",
  unlikely: "Small ship: maybe fuel supply",
  unknown: "Unknown",
} as const;

const FLOW_LABELS = { fuel_supply: "fuel supply", storage: "floating storage supply", cargo: "oil cargo transfer" } as const;

export function flowTitle(flow: STSFlow): string {
  if (flow.kind === "unknown") return "Purpose unknown";
  return `${flow.confidence === "high" ? "Very likely" : "Probably"} ${FLOW_LABELS[flow.kind]}`;
}

export const ENDPOINT_LABELS: Record<JourneyEndpoint["basis"], string> = {
  loaded: "Loaded at",
  departed: "Sailed from",
  first_seen: "First seen",
  local: "Stayed around",
  unloaded: "Unloaded at",
  next_stop: "Next stop",
  arrived: "Arrived at",
  declared: "Heading to",
  reports: "Reports",
};

export const SILENCE_WORTH_SHOWING_HOURS = 6;

export const formatShortTime = (value: string | number) =>
  new Date(value).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

export const hoursBetween = (start: string, end: string) =>
  (new Date(end).getTime() - new Date(start).getTime()) / 3_600_000;

export function formatHours(hours: number): string {
  if (hours < 1) return `${Math.round(hours * 60)}m`;
  const rounded = Math.round(hours);
  if (rounded < 48) return `${rounded}h`;
  const rest = rounded % 24;
  return `${Math.floor(rounded / 24)}d${rest ? ` ${rest}h` : ""}`;
}

export const formatBarrels = (barrels: number) =>
  barrels >= 1_000_000 ? `${(barrels / 1_000_000).toFixed(2)}M bbl` : `${Math.round(barrels / 1000).toLocaleString()}k bbl`;
