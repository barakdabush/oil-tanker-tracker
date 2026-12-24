import type { JourneyEndpoint, JourneyLoad } from "@/lib/types";

export const LOAD_COLORS = { loaded: "#f59e0b", empty: "#64748b", unknown: "#334155" } as const;

export const LOAD_LABELS: Record<JourneyLoad, string> = { loaded: "loaded", empty: "empty", unknown: "load unknown" };

export const CARGO_LABELS = {
  confirmed: "Oil moved",
  possible: "Possibly moved",
  unlikely: "Unlikely (supply visit)",
  unknown: "No draft evidence",
} as const;

export const ENDPOINT_LABELS: Record<JourneyEndpoint["basis"], string> = {
  loaded: "Loaded at",
  departed: "Sailed from",
  first_seen: "First seen",
  unloaded: "Unloaded at",
  next_stop: "Next stop",
  arrived: "Arrived at",
  declared: "Heading to",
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
