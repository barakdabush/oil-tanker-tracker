import { SanctionReason } from "../Sanction";
import type { STSJourneyShip } from "@/lib/types";
import { OtherIdentities } from "./OtherIdentities";
import { ShipTag } from "./ShipTag";
import styles from "./stsJourney.module.css";

function Result({ ship }: { ship: STSJourneyShip }) {
  if (ship.sanctions_program) {
    return (
      <>
        <span className={styles.sanctioned}>SANCTIONED by the US · {ship.sanctions_program}</span>
        <SanctionReason match={ship.sanction} />
      </>
    );
  }
  if (ship.sanction) return <SanctionReason match={ship.sanction} />;
  return (
    <span className={styles.muted}>
      Not on the US list{ship.imo == null && " (no IMO number, so not fully checked)"}
    </span>
  );
}

/** Each ship against the US (OFAC) list, the only sanctions list we hold. */
export function SanctionCheck({ ships }: { ships: STSJourneyShip[] }) {
  return (
    <ul data-testid="sts-sanctions" className={styles.sanctions} aria-label="US sanctions check (OFAC)">
      {ships.map((ship, index) => (
        <li key={ship.mmsi}><ShipTag ship={ship} index={index} /> <Result ship={ship} /><OtherIdentities identities={ship.other_identities} /></li>
      ))}
    </ul>
  );
}
