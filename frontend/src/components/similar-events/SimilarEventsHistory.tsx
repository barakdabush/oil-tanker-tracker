import type { EventPricePrediction } from "@/lib/types";
import { formatMove, HISTORY_WINDOW, HISTORY_WINDOWS, knownHistory, TOO_FEW_EVENTS } from "@/lib/similarEvents";
import MoveRangeBar from "./MoveRangeBar";

const WINDOW_LABEL = HISTORY_WINDOWS.find((window) => window.key === HISTORY_WINDOW)?.label;

/** What the oil price did after similar past events. This is history, never a forecast. */
export default function SimilarEventsHistory({
  prediction,
  oilName,
  scalePct,
}: {
  prediction: EventPricePrediction;
  oilName: string;
  scalePct: number;
}) {
  const outcome = prediction.horizons[HISTORY_WINDOW];
  const history = knownHistory(outcome);
  const actualPct = outcome?.actual_return_pct ?? null;

  return (
    <div data-testid="similar-events-history" style={{ fontSize: 12, color: "var(--text-muted)", minWidth: 0 }}>
      {history ? (
        <>
          <div>After {history.eventCount} similar events:</div>
          <div style={{ fontSize: 13, fontWeight: 700, color: "var(--text-primary)" }}>
            {oilName} median {formatMove(history.medianPct)} in {WINDOW_LABEL}
          </div>
          <MoveRangeBar history={history} scalePct={scalePct} actualPct={actualPct} />
        </>
      ) : (
        <div>{TOO_FEW_EVENTS}</div>
      )}
      <div style={{ display: "flex", justifyContent: "space-between", flexWrap: "wrap", columnGap: 10 }}>
        {history && (
          <span>
            From {formatMove(history.lowestPct)} to {formatMove(history.highestPct)}
          </span>
        )}
        {actualPct != null && (
          <span style={{ color: "#fbbf24" }}>
            This time: {formatMove(actualPct)}
            {history ? "" : ` in ${WINDOW_LABEL}`}
          </span>
        )}
      </div>
    </div>
  );
}
