/* What a tanker carries and how large it is: names, colours and drawn sizes. */
import type { SizeClass, TankerType, TankerTypeSource, Vessel } from "@/lib/types";

export type ShipKind = TankerType | "unknown";

export const SHIP_KINDS: { id: ShipKind; label: string; color: string }[] = [
  { id: "crude", label: "Crude oil", color: "#f97316" },
  { id: "product", label: "Oil products", color: "#38bdf8" },
  { id: "chemical", label: "Chemicals", color: "#facc15" },
  { id: "lng", label: "LNG", color: "#c084fc" },
  { id: "lpg", label: "LPG", color: "#f472b6" },
  { id: "special", label: "Bunker / bitumen", color: "#34d399" },
  { id: "unknown", label: "Unknown type", color: "#94a3b8" },
];

/** Largest first. `length` is the drawn length in px at zoom 11, `dot` the radius when zoomed out. */
export const SHIP_SIZES: { id: SizeClass; tonnes: string; length: number; dot: number }[] = [
  { id: "VLCC", tonnes: "200K+ t", length: 46, dot: 5.5 },
  { id: "Suezmax", tonnes: "120–200K t", length: 39, dot: 5 },
  { id: "Aframax", tonnes: "80–120K t", length: 33, dot: 4.5 },
  { id: "Panamax", tonnes: "55–80K t", length: 28, dot: 4 },
  { id: "MR", tonnes: "25–55K t", length: 23, dot: 3.5 },
  { id: "Handy", tonnes: "10–25K t", length: 18, dot: 3 },
  { id: "Small", tonnes: "under 10K t", length: 13, dot: 2.6 },
];

const KIND_BY_ID = Object.fromEntries(SHIP_KINDS.map((kind) => [kind.id, kind])) as Record<ShipKind, (typeof SHIP_KINDS)[number]>;
const SIZE_BY_ID = Object.fromEntries(SHIP_SIZES.map((size, rank) => [size.id, { ...size, rank }])) as Record<
  SizeClass,
  (typeof SHIP_SIZES)[number] & { rank: number }
>;

export const kindOf = (v: Pick<Vessel, "tanker_type">) => KIND_BY_ID[v.tanker_type ?? "unknown"] ?? KIND_BY_ID.unknown;

/** A ship of unknown size is drawn as a small one. */
export const sizeOf = (v: Pick<Vessel, "size_class">) => SIZE_BY_ID[v.size_class ?? "Small"] ?? SIZE_BY_ID.Small;

const SOURCE_TEXT: Record<TankerTypeSource, string> = {
  registry: "from the ship register",
  name: "from its name",
  hull: "from its hull size",
  hormuz_now: "from hormuz.now",
  size: "probably, from its size",
};

export const typeSourceText = (source?: TankerTypeSource | null) => (source ? SOURCE_TEXT[source] : null);

export const isGasCarrier = (v: Pick<Vessel, "tanker_type">) => v.tanker_type === "lng" || v.tanker_type === "lpg";

/** How full the hull is drawn, 0..1; null = unknown. A loaded ship without an amount counts as full. */
export function fillOf(v: Vessel): number | null {
  if (v.cargo_fill != null) return Math.min(1, Math.max(0, v.cargo_fill));
  if (isGasCarrier(v)) return null; // Gas is light, so the draft says little
  if (v.cargo_status === "ballast") return 0;
  return v.cargo_status === "laden" ? 1 : null;
}

// Slower than this, the course is mostly GPS noise (same rule as bow_direction in the backend)
export const MIN_SPEED_FOR_COURSE_KN = 2;

/** The course as a direction of the bow; null for a slow ship or no course (AIS sends 360 for that). */
export function courseOfMovingShip(speed: number | null | undefined, course: number | null | undefined): number | null {
  return (speed ?? 0) >= MIN_SPEED_FOR_COURSE_KN && course != null && course >= 0 && course < 360 ? course : null;
}

/** Where the bow points. A stopped ship keeps its last known direction; null when there is none. */
export const bowOf = (v: Pick<Vessel, "last_heading" | "last_course" | "last_speed">): number | null =>
  v.last_heading ?? courseOfMovingShip(v.last_speed, v.last_course);
