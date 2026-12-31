"use client";

import { useEffect, useState } from "react";
import { getVesselJourney } from "@/lib/api";
import { SanctionReason } from "../Sanction";
import type { JourneyStep, VesselJourney } from "@/lib/types";
import { JourneyDialog, journeyButtonStyle, OpenJourneyButton } from "./JourneyDialog";
import { JourneyMeeting } from "./JourneyMeeting";
import { JourneyPassageRow } from "./JourneyPassageRow";
import { OtherIdentities } from "./OtherIdentities";
import { formatHours, formatShortTime, hoursBetween, LOAD_COLORS, LOAD_LABELS, SILENCE_WORTH_SHOWING_HOURS } from "./journeyFormat";

function Step({ step, mmsi, onOpen }: { step: JourneyStep; mmsi: number; onOpen: (mmsi: number) => void }) {
  const isStop = step.kind === "stop";
  const draftChanged = step.draft_in != null && step.draft_out != null && step.draft_in !== step.draft_out;
  return (
    <li data-testid={`journey-${step.kind}`} style={{ borderLeft: `4px ${isStop ? "solid" : "dashed"} ${LOAD_COLORS[step.load]}`, padding: "6px 0 10px 12px" }}>
      <div style={{ fontWeight: 700, fontSize: 13 }}>
        {isStop ? `⚓ ${step.place}` : `→ Sailing ${Math.round(step.distance_nm ?? 0).toLocaleString()} nm`}
      </div>
      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
        {formatShortTime(step.start_time)} UTC · {formatHours(hoursBetween(step.start_time, step.end_time))} · {LOAD_LABELS[step.load]}
        {isStop && step.draft_out != null && ` · draft ${draftChanged ? `${step.draft_in} → ${step.draft_out}` : step.draft_out} m`}
        {!isStop && (step.silent_hours ?? 0) >= SILENCE_WORTH_SHOWING_HOURS && ` · no signal for ${formatHours(step.silent_hours ?? 0)}`}
      </div>
      {step.passages?.map((passage) => (
        <JourneyPassageRow key={`${passage.name}-${passage.time ?? passage.silent_from}`} passage={passage} />
      ))}
      {step.encounters.map((meeting) => (
        <JourneyMeeting key={`${meeting.partner_mmsi}-${meeting.start_time}`} meeting={meeting} mmsi={mmsi} onOpen={onOpen} />
      ))}
    </li>
  );
}

function VesselJourneyModal({ mmsi: startMmsi, onClose }: { mmsi: number; onClose: () => void }) {
  const [mmsi, setMmsi] = useState(startMmsi);
  const [days, setDays] = useState(14);
  const [data, setData] = useState<VesselJourney | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    setError(null);
    getVesselJourney(mmsi, days)
      .then((journey) => !cancelled && setData(journey))
      .catch((e) => !cancelled && setError(e instanceof Error ? e.message : "Failed to load"));
    return () => {
      cancelled = true;
    };
  }, [mmsi, days]);

  return (
    <JourneyDialog
      label="Vessel journey"
      title={<>🧭 {data?.name || `MMSI ${mmsi}`}{data?.sanctioned && <span style={{ color: "#f87171" }}> · sanctioned</span>}{data?.sanction?.certain === false && <span style={{ color: "#fbbf24" }}> · possibly sanctioned</span>}</>}
      days={days}
      onDays={setDays}
      onClose={onClose}
      actions={mmsi !== startMmsi && (
        <button type="button" style={journeyButtonStyle()} onClick={() => setMmsi(startMmsi)}>← Back</button>
      )}
    >
      {error && <div style={{ color: "#f87171", fontSize: 12 }}>{error}</div>}
      {!error && !data && <div style={{ fontSize: 12 }}>Analyzing the track…</div>}
      <SanctionReason match={data?.sanction} />
      <OtherIdentities identities={data?.other_identities} />
      {data && data.steps.length === 0 && <div style={{ fontSize: 12 }}>No positions in this period.</div>}
      {data && (
        <ol style={{ listStyle: "none", margin: 0, padding: 0 }}>
          {data.steps.map((step) => (
            <Step key={`${step.kind}-${step.start_time}`} step={step} mmsi={data.mmsi} onOpen={setMmsi} />
          ))}
        </ol>
      )}
      {data?.destination && <div style={{ fontSize: 12 }}>Reported destination: <b>{data.destination}</b></div>}
      <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 8 }}>
        Line colour: orange loaded, grey empty, dark unknown. Estimates from AIS positions and crew-entered draft.
      </div>
    </JourneyDialog>
  );
}

export function VesselJourneyButton({ mmsi }: { mmsi: number }) {
  return <OpenJourneyButton label="🧭 Analyze journey" renderDialog={(close) => <VesselJourneyModal mmsi={mmsi} onClose={close} />} />;
}
