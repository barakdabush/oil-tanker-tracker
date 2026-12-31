import type { KnownHistory } from "@/lib/similarEvents";

const ACTUAL_COLOR = "#fbbf24";

/** Lowest to highest past move, with a mark at the median, a thin line at 0% and a dot for this event. */
export default function MoveRangeBar({
  history,
  scalePct,
  actualPct,
}: {
  history: KnownHistory;
  scalePct: number;
  actualPct: number | null;
}) {
  const position = (pct: number) => `${Math.max(2, Math.min(98, 50 + (pct / scalePct) * 48))}%`;
  const mark: React.CSSProperties = { position: "absolute", transform: "translateX(-50%)" };

  return (
    <div aria-hidden style={{ position: "relative", height: 14, margin: "3px 0" }}>
      <div style={{ ...mark, left: "50%", top: 0, width: 1, height: 14, background: "rgba(148, 163, 184, 0.55)" }} />
      <div
        style={{
          position: "absolute",
          left: position(history.lowestPct),
          right: `calc(100% - ${position(history.highestPct)})`,
          top: 5,
          height: 4,
          borderRadius: 2,
          background: "rgba(56, 189, 248, 0.45)",
        }}
      />
      <div
        style={{
          ...mark,
          left: position(history.medianPct),
          top: 1,
          width: 3,
          height: 12,
          borderRadius: 2,
          background: "#e0f2fe",
        }}
      />
      {actualPct != null && (
        <div
          style={{
            ...mark,
            left: position(actualPct),
            top: 3,
            width: 8,
            height: 8,
            borderRadius: 999,
            background: ACTUAL_COLOR,
            border: "1px solid #0f172a",
          }}
        />
      )}
    </div>
  );
}
