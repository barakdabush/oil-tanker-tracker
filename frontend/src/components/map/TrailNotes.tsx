import type { JoinedMmsi } from "@/lib/types";
import { PROBABLY_SAME_SHIP, describeGap, formatGapPeriod, type TrailGap } from "./trailGaps";

/** Under the trail controls: which other MMSIs the trail includes, and where the signal was lost. */
export function TrailNotes({ joined, gaps }: { joined: JoinedMmsi[]; gaps: TrailGap[] }) {
  if (joined.length === 0 && gaps.length === 0) return null;
  const changes = gaps.filter((gap) => gap.mmsiChanged).reverse();
  return (
    <div data-testid="trail-notes" style={{ flexBasis: "100%", fontSize: 11, lineHeight: 1.5, color: "var(--text-secondary)" }}>
      {joined.map(({ mmsi, name, probable }) => (
        <div key={mmsi}>
          Includes MMSI {mmsi}{name && ` (${name})`}. {probable ? PROBABLY_SAME_SHIP : "Same ship, matched by IMO"}.
        </div>
      ))}
      {changes.map((gap) => (
        <div key={gap.from.time}>{describeGap(gap)} {formatGapPeriod(gap)}</div>
      ))}
      {gaps.length > 0 && (
        <div style={{ color: "var(--text-muted)" }}>
          No signal {gaps.length === 1 ? "once" : `${gaps.length} times`}. Dashed lines are estimated, not recorded; tap one for details.
        </div>
      )}
    </div>
  );
}
