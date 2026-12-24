import type { STSEvent, STSType } from "@/lib/types";

export interface STSTypeInfo {
  id: STSType;
  label: string;
  /** The exact rule, as applied by backend/app/utils/sts_flow.py. Keep both in step. */
  definition: string;
}

/** In the order the rules are tried: an event gets the first type that fits. */
export const STS_TYPES: STSTypeInfo[] = [
  {
    id: "gas",
    label: "Gas ship",
    definition:
      "At least one ship is a gas carrier: its name says so (such as GAS, LNG or LPG), or it has the long, narrow hull of a large LNG carrier and never reported a draft over 13 m. A medium-sized gas ship without such a name is not recognised.",
  },
  {
    id: "storage",
    label: "Floating storage",
    definition: "One ship is 100,000 DWT or more and met at least 5 different small tankers within 90 days of this meeting, or at least 3 within 5 km of the same spot with the first and last at least 5 days apart.",
  },
  {
    id: "fuel_supply",
    label: "Fuel supply",
    definition:
      "Exactly one ship is a fuel barge, and no draft change says it received oil. A fuel barge is a small tanker that met at least 3 different tankers 1.5 times its size or more within 90 days of this meeting, or has \"bunker\" in its name.",
  },
  {
    id: "cargo",
    label: "Cargo transfer",
    definition:
      "Neither ship is storage or a fuel barge, and draft changed by 1 m or more: one ship rose and the other sank, or only one changed and both are larger than a small tanker.",
  },
  {
    id: "small_visit",
    label: "Small ship visit",
    definition:
      "None of the above, and a small tanker lay beside a ship at least 10 times its size. It can carry a tenth of the larger ship at most, so this is probably ship fuel, supplies or waste, but nothing shows which.",
  },
  {
    id: "possible_cargo",
    label: "Possible cargo",
    definition: "Neither ship is storage or a fuel barge, both are larger than a small tanker, but no draft change proves that oil moved.",
  },
  {
    id: "unknown",
    label: "Unclear",
    definition: "Everything else: a small tanker that does not behave like a fuel barge beside a ship less than 10 times its size, a ship of unknown size, two fuel barges, or clues that disagree.",
  },
];

export const SMALL_TANKER_RULE = "A small tanker is 12,000 DWT or less. DWT is estimated from length and width when it is not reported.";

export const DRAFT_RULE =
  "Draft is how deep a ship sits: the ship that rises gave oil, the one that sinks took it. An unchanged draft is ignored, because crews often do not update it.";

export const stsTypeInfo = (type: STSType): STSTypeInfo => STS_TYPES.find((info) => info.id === type)!;

/** An event from an older server, without a type, counts as unclear. */
export const typeOf = (event: STSEvent): STSType => event.sts_type ?? "unknown";
