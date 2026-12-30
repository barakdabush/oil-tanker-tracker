import CalcInfoBadge from "@/components/CalcInfoBadge";
import type { NewsSummaryResponse } from "@/lib/types";

const BULLISH = "#34d399";
const BEARISH = "#f87171";

function pressureColor(score: number): string {
  if (score >= 10) return BULLISH;
  return score <= -10 ? BEARISH : "#cbd5e1";
}

function PressureGauge({ score }: { score: number }) {
  return (
    <div>
      <div
        aria-hidden
        style={{ position: "relative", height: 10, borderRadius: 999, background: "rgba(148, 163, 184, 0.18)", overflow: "hidden" }}
      >
        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: score >= 0 ? "50%" : `${50 - Math.abs(score) / 2}%`,
            width: `${Math.abs(score) / 2}%`,
            background: score >= 0 ? BULLISH : BEARISH,
          }}
        />
        <div style={{ position: "absolute", left: "50%", top: 0, bottom: 0, width: 2, background: "rgba(255, 255, 255, 0.45)" }} />
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", marginTop: 5, fontSize: 11, color: "var(--text-muted)" }}>
        <span>−100 all bearish</span>
        <span>0</span>
        <span>+100 all bullish</span>
      </div>
    </div>
  );
}

function PressureExplanation({ summary }: { summary: NewsSummaryResponse }) {
  return (
    <CalcInfoBadge
      title="News of the last 24 hours (−100 to +100)"
      subtitle="Do the headlines tell of less oil (bullish) or more oil (bearish)? It does not say where the price will go."
      rawData={[
        "Every news event of the last 24 hours. Articles about the same event count once.",
        "Its direction: from −1 (bearish) to +1 (bullish).",
        "Its importance: from 0 to 100, from how serious it is, the source, how many sources report it, and how new it is.",
      ]}
      steps={[
        {
          heading: "1. Add up all events",
          body: "Important events count more. Bullish events add, bearish events subtract.",
          formula: "sum = Σ (direction × importance / 100)",
        },
        {
          heading: "2. Put it on a scale from −100 to +100",
          body: "So that a very busy day stays readable.",
          formula: "score = tanh(sum / 4) × 100",
        },
        {
          heading: "3. Name it",
          body: "A sum of +0.4 or more is mostly bullish, −0.4 or less is mostly bearish, and between them is mixed.",
        },
      ]}
      liveNote={`${summary.events_24h} events, ${summary.high_impact_events_24h} of them important. Sum ${summary.net_pressure_24h.toFixed(2)}.`}
    />
  );
}

/** What the headlines of the last 24 hours say together. A count of the news, never a forecast of the price. */
export default function NewsPressureCard({ summary, loading }: { summary: NewsSummaryResponse | null; loading: boolean }) {
  const score = summary && summary.events_24h > 0 ? Math.round(summary.net_pressure_score) : null;

  return (
    <div
      data-testid="news-pressure-card"
      style={{ background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: 14, padding: "16px 18px", marginBottom: 18 }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: 12, color: "var(--text-muted)" }}>
        What the headlines of the last 24 hours say
        {summary && <PressureExplanation summary={summary} />}
      </div>
      <div style={{ display: "flex", alignItems: "baseline", flexWrap: "wrap", columnGap: 14, margin: "4px 0 10px" }}>
        <span style={{ fontSize: 20, fontWeight: 700, color: "var(--text-primary)" }}>
          {summary ? summary.pressure_label : loading ? "Loading…" : "Could not load the news figures"}
        </span>
        {score != null && (
          <span style={{ fontSize: 15, fontWeight: 700, color: pressureColor(score) }}>
            {score > 0 ? "+" : score < 0 ? "−" : ""}
            {Math.abs(score)}
          </span>
        )}
        {summary && (
          <span style={{ marginLeft: "auto", fontSize: 12, color: "var(--text-muted)" }}>
            {summary.events_24h} events · {summary.high_impact_events_24h} important
          </span>
        )}
      </div>
      {score != null && <PressureGauge score={score} />}
      <div style={{ marginTop: 10, fontSize: 11.5, color: "var(--text-muted)" }}>
        Bullish: news of less oil or more risk. Bearish: news of more oil or less demand. This is what the news says, not where the
        price will go.
      </div>
    </div>
  );
}
