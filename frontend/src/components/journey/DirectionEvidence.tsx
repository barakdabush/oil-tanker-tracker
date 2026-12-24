import type { STSFlow } from "@/lib/types";
import styles from "./stsJourney.module.css";

const LEVELS = {
  high: { bars: 3, label: "Very likely", meaning: "Strong clues, but still an estimate and not proof." },
  medium: { bars: 2, label: "Probably", meaning: "Some clues point this way. It could be wrong." },
  unknown: { bars: 0, label: "Not known", meaning: "Not enough clear clues to say who gave oil." },
} as const;

const BARS = [1, 2, 3];

/** How the direction was decided and how far to trust it. */
export function DirectionEvidence({ flow }: { flow: STSFlow }) {
  const level = LEVELS[(flow.from_mmsi != null && flow.confidence) || "unknown"];
  return (
    <section data-testid="sts-evidence" className={styles.evidence} aria-label="How sure are we of the direction">
      <div className={styles.level}>
        <span>How sure are we of the direction?</span>
        <span className={styles.bars} aria-hidden>
          {BARS.map((bar) => <i key={bar} className={bar <= level.bars ? styles.barOn : styles.bar} />)}
        </span>
        <b>{level.label}</b>
      </div>
      <div className={styles.muted}>{level.meaning}</div>
      <ul className={styles.reasons}>{flow.reasons.map((reason) => <li key={reason}>{reason}</li>)}</ul>
      <details className={styles.muted}>
        <summary>How do we decide?</summary>
        <ul className={styles.reasons}>
          <li>Draft (how deep a ship sits): the one that rises gave oil, the one that sinks took it. Ignored if it did not change, because crews often do not update it.</li>
          <li>Fuel barge: a small ship that keeps meeting larger ones, or reports bunkering, gives fuel to the other.</li>
          <li>Floating storage: a very large ship visited by many small tankers fills them.</li>
          <li>If the clues disagree, we show no direction.</li>
        </ul>
      </details>
    </section>
  );
}
