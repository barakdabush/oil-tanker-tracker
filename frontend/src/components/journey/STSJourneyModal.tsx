"use client";

import { useEffect, useState } from "react";
import { getSTSJourney } from "@/lib/api";
import type { STSEvent, STSJourney } from "@/lib/types";
import { DirectionEvidence } from "./DirectionEvidence";
import { JourneyDialog, OpenJourneyButton } from "./JourneyDialog";
import { STSDistanceGraph } from "./STSDistanceGraph";
import { STSHeadline } from "./STSHeadline";
import { STSSimpleTimeline } from "./STSSimpleTimeline";

function STSJourneyModal({ event, onClose }: { event: STSEvent; onClose: () => void }) {
  const [days, setDays] = useState(14);
  const [journey, setJourney] = useState<STSJourney | null>(null);
  const [error, setError] = useState<string | null>(null);
  const loading = !error && journey?.days !== days;

  useEffect(() => {
    let cancelled = false;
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
      title="🧭 STS journey"
      days={days}
      onDays={setDays}
      onClose={onClose}
      rangePrefix="±"
    >
      {error && <div style={{ color: "#f87171", fontSize: 12 }}>{error}</div>}
      {loading && <div role="status" style={{ fontSize: 12 }}>Analyzing both tracks…</div>}
      {journey && !error && (
        <div aria-busy={loading} style={{ opacity: loading ? 0.5 : 1 }}>
          <STSHeadline journey={journey} />
          <DirectionEvidence flow={journey.meeting.flow} />
          <STSDistanceGraph journey={journey} />
          <STSSimpleTimeline journey={journey} />
        </div>
      )}
    </JourneyDialog>
  );
}

export function STSJourneyButton({ event }: { event: STSEvent }) {
  return <OpenJourneyButton label="🧭 Full journey: source → destination" renderDialog={(close) => <STSJourneyModal event={event} onClose={close} />} />;
}
