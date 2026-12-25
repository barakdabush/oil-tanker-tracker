import type { DraftBasis, STSMeetingTime } from "@/lib/types";
import { formatShortTime } from "../journey/journeyFormat";

interface STSCountingNotesProps {
  meetings?: STSMeetingTime[];
  draftBasis?: DraftBasis | null;
  /** Name of the ship whose draft change covers several meetings. */
  sharedShip?: string | null;
}

function amountNote(basis: DraftBasis | null | undefined, ship: string): string | null {
  if (basis === "shared") {
    return `Amount unknown: ${ship} met other tankers before it reported a new draft, so the part of this meeting can't be told.`;
  }
  if (basis === "split") {
    return `${ship} reported one new draft after several meetings. The amount here is only the part of this meeting, estimated from the partners' own drafts.`;
  }
  return null;
}

/** Why an event covers several recordings, or has no amount of its own. */
export function STSCountingNotes({ meetings = [], draftBasis, sharedShip }: STSCountingNotesProps) {
  const note = amountNote(draftBasis, sharedShip || "One ship");
  if (!note && meetings.length < 2) return null;
  return (
    <div data-testid="sts-counting-notes" style={{ color: "var(--text-muted)", fontSize: 11 }}>
      {note && <div>{note}</div>}
      {meetings.length > 1 && (
        <details>
          <summary>One event, recorded in {meetings.length} parts</summary>
          <ul style={{ margin: "4px 0 0", padding: 0, listStyle: "none" }}>
            {meetings.map((meeting) => (
              <li key={meeting.start_time}>
                {formatShortTime(meeting.start_time)} → {meeting.end_time ? formatShortTime(meeting.end_time) : "now"}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
