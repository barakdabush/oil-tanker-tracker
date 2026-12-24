import type { ReactNode } from "react";
import type { JourneyEndpoint, STSJourney } from "@/lib/types";
import { STS_COLOR_CONTACT } from "../map/utils";
import { ENDPOINT_LABELS, formatShortTime, SHIP_COLORS } from "./journeyFormat";
import { ShipTag } from "./ShipTag";
import styles from "./stsJourney.module.css";

type End = "source" | "destination";

function Row({ color, time, planned, testId, children }: { color: string; time: string; planned?: boolean; testId: string; children: ReactNode }) {
  return (
    <li data-testid={testId} className={styles.row}>
      <time className={styles.muted}>{time}</time>
      <i className={styles.bullet} style={{ borderColor: color, background: planned ? "transparent" : color }} />
      <div>{children}</div>
    </li>
  );
}

function endpointTime(endpoint: JourneyEndpoint | null): string {
  if (!endpoint?.time) return "";
  return `${endpoint.basis === "declared" ? "ETA " : ""}${formatShortTime(endpoint.time)}`;
}

/** Ships in time order; one with no known time goes on the outer side of the transfer. */
function inTimeOrder({ ships }: STSJourney, end: End) {
  const missing = end === "source" ? -Infinity : Infinity;
  const time = (index: number) => (ships[index][end]?.time ? Date.parse(ships[index][end].time) : missing);
  return time(0) <= time(1) ? [0, 1] : [1, 0];
}

function EndpointRows({ journey, end }: { journey: STSJourney; end: End }) {
  return inTimeOrder(journey, end).map((index) => {
    const ship = journey.ships[index];
    const endpoint = ship[end];
    const planned = !endpoint || endpoint.basis === "declared" || endpoint.basis === "reports";
    return (
      <Row key={ship.mmsi} testId={`sts-${end}-${index === 0 ? "a" : "b"}`} color={SHIP_COLORS[index]} time={endpointTime(endpoint)} planned={planned}>
        <ShipTag ship={ship} index={index} />
        <div>{endpoint ? <>{ENDPOINT_LABELS[endpoint.basis]} <b>{endpoint.place}</b></> : end === "source" ? "Source unknown" : journey.meeting.ongoing ? "Still together" : "Destination unknown"}</div>
      </Row>
    );
  });
}

function TransferRow({ journey: { meeting, ships } }: { journey: STSJourney }) {
  const giver = ships.findIndex((ship) => ship.role === "giver");
  const known = giver >= 0;
  const first = known ? giver : 0;
  const oil = meeting.flow.kind === "fuel_supply" ? "fuel" : "oil";
  return (
    <Row testId="sts-transfer" color={STS_COLOR_CONTACT} time={formatShortTime(meeting.start_time)}>
      <ShipTag ship={ships[first]} index={first} /> {known ? `gave ${oil} to` : "met"} <ShipTag ship={ships[1 - first]} index={1 - first} />
      <div>
        {meeting.place && <>at <b>{meeting.place}</b></>}
        {known ? meeting.flow.confidence === "medium" && " (probably)" : " · who gave oil is unknown"}
      </div>
    </Row>
  );
}

/** Where each ship came from, the transfer, and where each went next. */
export function STSSimpleTimeline({ journey }: { journey: STSJourney }) {
  return (
    <ol className={styles.timeline} aria-label="Timeline">
      <EndpointRows journey={journey} end="source" />
      <TransferRow journey={journey} />
      <EndpointRows journey={journey} end="destination" />
    </ol>
  );
}
