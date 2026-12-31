import type { STSJourney, STSJourneyShip } from "@/lib/types";
import { flowTitle, formatBarrels, formatHours, formatShortTime, hoursBetween } from "./journeyFormat";
import { ShipTag } from "./ShipTag";
import { SanctionCheck } from "./SanctionCheck";
import { STSCountingNotes } from "../sts/STSCountingNotes";
import styles from "./stsJourney.module.css";

/** Giver first, or both in their own order when the direction is unknown. */
function Direction({ ships }: { ships: STSJourneyShip[] }) {
  const giver = ships.findIndex((ship) => ship.role === "giver");
  const [first, second] = giver === 1 ? [1, 0] : [0, 1];
  return (
    <div className={styles.direction}>
      <ShipTag ship={ships[first]} index={first} />
      <span className={styles.arrow} aria-label={giver >= 0 ? "gave to" : "met"}>{giver >= 0 ? "➜" : "⇄"}</span>
      <ShipTag ship={ships[second]} index={second} />
    </div>
  );
}

/** The answer in one glance: what kind of transfer, and who gave to whom. */
export function STSHeadline({ journey: { meeting, ships, sanctions_lists } }: { journey: STSJourney }) {
  const facts = [
    meeting.place,
    formatShortTime(meeting.start_time),
    `${formatHours(hoursBetween(meeting.start_time, meeting.end_time))} together${meeting.ongoing ? " so far" : ""}`,
    meeting.estimated_volume_barrels != null && `≈ ${formatBarrels(meeting.estimated_volume_barrels)}`,
  ];
  return (
    <section data-testid="sts-headline" className={styles.headline}>
      <div className={styles.type}>{flowTitle(meeting.flow)}</div>
      <Direction ships={ships} />
      <div className={styles.muted}>{facts.filter(Boolean).join(" · ")}</div>
      <STSCountingNotes
        meetings={meeting.recordings}
        draftBasis={meeting.draft_basis}
        sharedShip={ships.find((ship) => ship.mmsi === meeting.draft_shared_mmsi)?.name}
      />
      <SanctionCheck ships={ships} lists={sanctions_lists ?? []} />
    </section>
  );
}
