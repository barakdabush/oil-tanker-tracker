import type { STSJourneyShip } from "@/lib/types";
import { SHIP_COLORS, shipName } from "./journeyFormat";
import styles from "./stsJourney.module.css";

/** A ship's name beside the colour of its line. */
export function ShipTag({ ship, index }: { ship: STSJourneyShip; index: number }) {
  return (
    <span className={styles.shipTag}>
      <i className={styles.swatch} style={{ background: SHIP_COLORS[index] }} />
      <b>{shipName(ship)}</b>
      {ship.sanctions_program && <span title="Sanctioned" aria-label="sanctioned">⛔</span>}
      {ship.sanction?.certain === false && <span title="Possibly sanctioned" aria-label="possibly sanctioned">⚠️</span>}
    </span>
  );
}
