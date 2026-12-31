import type { ChokepointTraffic, TrafficLevel } from "@/lib/types";

const ORDER: Record<TrafficLevel, number> = { far_below: 0, below: 1, above: 2, normal: 3, unknown: 3 };

/** The two directions through a line, the same in the chart and in the replay. */
export const INWARD_COLOR = "#0891b2";
export const OUTWARD_COLOR = "#d97706";

export const LEVELS: Record<TrafficLevel, { label: string; color: string } | null> = {
  far_below: { label: "▼▼ far fewer", color: "#f87171" },
  below: { label: "▼ fewer", color: "#fbbf24" },
  above: { label: "▲ more", color: "#38bdf8" },
  normal: null,
  unknown: null,
};

export interface ShownCount {
  perDay: number | null;
  /** The level to compare with, always from the same source. */
  usual: number | null;
  usualLabel: "normal" | "a year ago";
  isOwn: boolean;
}

/** The number that the verdict rests on. Two sources are never compared with each other. */
export function shownCount({ own, portwatch, level_source, level_against }: ChokepointTraffic): ShownCount {
  if (own && (level_source === "own" || !portwatch)) {
    return { perDay: own.per_day, usual: own.normal_per_day, usualLabel: "normal", isOwn: true };
  }
  const lastYear = level_against === "year_ago";
  return {
    perDay: portwatch?.per_day ?? null,
    usual: (lastYear ? portwatch?.year_ago_per_day : portwatch?.normal_per_day) ?? null,
    usualLabel: lastYear ? "a year ago" : "normal",
    isOwn: false,
  };
}

export function byUnusualFirst(chokepoints: ChokepointTraffic[]): ChokepointTraffic[] {
  return [...chokepoints].sort(
    (a, b) => ORDER[a.level] - ORDER[b.level] || (shownCount(b).perDay ?? 0) - (shownCount(a).perDay ?? 0)
  );
}

export function describeUnusual(chokepoints: ChokepointTraffic[]): string {
  const names = (...levels: TrafficLevel[]) =>
    chokepoints.filter((c) => levels.includes(c.level)).map((c) => c.name).join(", ");
  const fewer = names("far_below", "below");
  const more = names("above");
  const parts = [fewer && `Fewer tankers than usual: ${fewer}.`, more && `More than usual: ${more}.`].filter(Boolean);
  if (parts.length > 0) return parts.join(" ");
  return chokepoints.some((c) => c.level === "normal") ? "No place is unusual now." : "Not enough days yet to say what is unusual.";
}

export const formatCount = (count: number) => (count < 10 ? count.toFixed(1) : Math.round(count).toString());

export const formatDay = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
