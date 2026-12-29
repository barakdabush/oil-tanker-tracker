import type { EventPricePrediction } from "@/lib/types";
import { formatMove, HISTORY_WINDOWS, knownHistory } from "@/lib/similarEvents";

const cell: React.CSSProperties = { padding: "6px", textAlign: "right", whiteSpace: "nowrap" };

/** Per window: the price moves after similar past events, next to the move after this event. */
export default function SimilarEventsTable({
  prediction,
  oilName,
}: {
  prediction: EventPricePrediction;
  oilName: string;
}) {
  return (
    <div data-testid="similar-events-table">
      <div
        style={{
          fontSize: 11,
          fontWeight: 700,
          marginBottom: 6,
          color: "#fbbf24",
          textTransform: "uppercase",
          letterSpacing: 0.4,
        }}
      >
        {oilName} after similar events, and this time
      </div>
      <div style={{ overflowX: "auto" }}>
        <table
          style={{
            width: "100%",
            borderCollapse: "collapse",
            fontSize: 11,
            background: "rgba(15, 23, 42, 0.65)",
            borderRadius: 6,
          }}
        >
          <thead>
            <tr style={{ borderBottom: "1px solid var(--border)", color: "var(--text-muted)" }}>
              <th style={{ ...cell, textAlign: "left" }}>After</th>
              <th style={cell}>Median</th>
              <th style={cell}>Range</th>
              <th style={cell}>This time</th>
            </tr>
          </thead>
          <tbody>
            {HISTORY_WINDOWS.map(({ key, label }) => {
              const outcome = prediction.horizons[key];
              if (!outcome) return null;
              const history = knownHistory(outcome);
              const actualPct = outcome.actual_return_pct;
              return (
                <tr key={key} style={{ borderBottom: "1px solid rgba(148, 163, 184, 0.1)" }}>
                  <td style={{ ...cell, textAlign: "left", fontWeight: 700, color: "var(--text-primary)" }}>
                    {label}
                    {history && (
                      <div style={{ fontSize: 10, fontWeight: 400, color: "var(--text-muted)" }}>
                        {history.eventCount} events
                      </div>
                    )}
                  </td>
                  {history ? (
                    <>
                      <td style={{ ...cell, fontWeight: 700, color: "var(--text-primary)" }}>
                        {formatMove(history.medianPct)}
                      </td>
                      <td style={{ ...cell, whiteSpace: "normal" }}>
                        {formatMove(history.lowestPct)} to {formatMove(history.highestPct)}
                      </td>
                    </>
                  ) : (
                    <td colSpan={2} style={{ ...cell, color: "var(--text-muted)" }}>
                      Too few
                    </td>
                  )}
                  <td style={{ ...cell, fontWeight: 700, color: actualPct == null ? "var(--text-muted)" : "#fbbf24" }}>
                    {actualPct != null ? formatMove(actualPct) : outcome.is_matured ? "No price" : "Not yet"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
