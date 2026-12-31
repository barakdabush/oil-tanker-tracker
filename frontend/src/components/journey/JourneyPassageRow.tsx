import type { JourneyPassage } from "@/lib/types";
import { formatShortTime } from "./journeyFormat";

/** A chokepoint on the way. A dashed frame marks an estimate. */
export function JourneyPassageRow({ passage }: { passage: JourneyPassage }) {
  const { name, direction, estimated, time, silent_from, silent_to, other_way_possible, or_ways } = passage;
  return (
    <div data-testid="journey-passage" style={{ marginTop: 6, padding: "4px 10px", borderRadius: 6, border: `1px ${estimated ? "dashed" : "solid"} var(--text-muted)`, fontSize: 12 }}>
      <b>◇ {estimated ? `${other_way_possible ? "Possibly" : "Probably"} passed ${name}` : `Passed ${name}`}</b>
      {direction && ` · ${direction}`}
      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
        {estimated
          ? `Estimate: no signal from ${formatShortTime(silent_from!)} to ${formatShortTime(silent_to!)} UTC${other_way_possible ? ". Another way also fits" : ""}`
          : `${formatShortTime(time!)} UTC`}
      </div>
      {or_ways?.map((names) => (
        <div key={names.join()} style={{ marginTop: 4 }}>
          <b>or</b> passed {names.join(", ")}
        </div>
      ))}
    </div>
  );
}
