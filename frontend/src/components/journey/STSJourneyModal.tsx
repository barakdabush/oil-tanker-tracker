"use client";

import { useEffect, useState } from "react";
import { getSTSJourney } from "@/lib/api";
import type { STSEvent, STSJourney } from "@/lib/types";
import { JourneyDialog, OpenJourneyButton } from "./JourneyDialog";
import { SHIP_COLORS, STSRouteOverview } from "./STSRouteOverview";
import { STSSharedTimeline } from "./STSSharedTimeline";
import styles from "./stsJourney.module.css";

const eventShipNames = (event: STSEvent) => [
  event.vessel_a_name || `MMSI ${event.vessel_a_mmsi}`,
  event.vessel_b_name || `MMSI ${event.vessel_b_mmsi}`,
];

function Legend() {
  return (
    <div className={styles.legend}>
      <span><i style={{ height: 7, background: "currentColor" }} /> loaded</span>
      <span><i style={{ height: 7, border: "1px solid currentColor" }} /> empty</span>
      <span><i style={{ height: 7, border: "1px dotted currentColor" }} /> load unknown</span>
      <span><i className={styles.silenceGap} style={{ height: 7 }} /> no AIS signal</span>
      <span>Rows follow time order, not scale. Times are UTC. Oil amounts are estimates from crew-entered draft.</span>
    </div>
  );
}

function STSJourneyModal({ event, onClose }: { event: STSEvent; onClose: () => void }) {
  const [days, setDays] = useState(14);
  const [journey, setJourney] = useState<STSJourney | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [nameA, nameB] = eventShipNames(event);

  useEffect(() => {
    let cancelled = false;
    setJourney(null);
    setError(null);
    getSTSJourney(event.id, days)
      .then((loaded) => !cancelled && setJourney(loaded))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "Failed to load"));
    return () => {
      cancelled = true;
    };
  }, [event.id, days]);

  return (
    <JourneyDialog
      label="STS journey"
      title={<>🧭 <span style={{ color: SHIP_COLORS[0] }}>{nameA}</span> ⇄ <span style={{ color: SHIP_COLORS[1] }}>{nameB}</span></>}
      days={days}
      onDays={setDays}
      onClose={onClose}
      maxWidth={1080}
      rangePrefix="±"
    >
      {error && <div style={{ color: "#f87171", fontSize: 12 }}>{error}</div>}
      {!error && !journey && <div style={{ fontSize: 12 }}>Analyzing both tracks…</div>}
      {journey && (
        <>
          <STSRouteOverview journey={journey} />
          <STSSharedTimeline journey={journey} />
          <Legend />
        </>
      )}
    </JourneyDialog>
  );
}

export function STSJourneyButton({ event }: { event: STSEvent }) {
  return <OpenJourneyButton label="🧭 Full journey: source → destination" renderDialog={(close) => <STSJourneyModal event={event} onClose={close} />} />;
}
