import { describeListAges, SanctionReason, sureLists } from "../Sanction";
import type { SanctionsListAge, STSJourneyShip } from "@/lib/types";
import { OtherIdentities } from "./OtherIdentities";
import { ShipTag } from "./ShipTag";
import styles from "./stsJourney.module.css";

function Result({ ship, checked }: { ship: STSJourneyShip; checked: string[] }) {
  const lists = sureLists(ship.sanction);
  if (lists.length > 0) {
    return (
      <>
        <span className={styles.sanctioned}>SANCTIONED by the {lists.join(" and the ")}</span>
        <SanctionReason match={ship.sanction} />
      </>
    );
  }
  if (ship.sanction) return <SanctionReason match={ship.sanction} />;
  if (checked.length === 0) return <span className={styles.muted}>Not checked: we hold no sanctions list now</span>;
  return (
    <span className={styles.muted}>
      Not on the {checked.join(" or ")} list{ship.imo == null && " (no IMO number, so not fully checked)"}
    </span>
  );
}

/** Each ship against the sanctions lists that we hold, and how old those are. */
export function SanctionCheck({ ships, lists }: { ships: STSJourneyShip[]; lists: SanctionsListAge[] }) {
  const checked = lists.map((list) => list.listed_by);
  return (
    <>
      <ul data-testid="sts-sanctions" className={styles.sanctions} aria-label="Sanctions check">
        {ships.map((ship, index) => (
          <li key={ship.mmsi}><ShipTag ship={ship} index={index} /> <Result ship={ship} checked={checked} /><OtherIdentities identities={ship.other_identities} /></li>
        ))}
      </ul>
      {lists.length > 0 && <div data-testid="sanctions-lists" className={styles.muted}>{describeListAges(lists)}</div>}
    </>
  );
}
