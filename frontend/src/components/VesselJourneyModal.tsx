"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { getVesselJourney } from "@/lib/api";
import type { JourneyEncounter, JourneyStep, VesselJourney } from "@/lib/types";

const RANGES = [7, 14, 30];
const LOAD_COLORS = { loaded: "#f59e0b", empty: "#64748b", unknown: "#334155" } as const;
const VERDICTS = {
  transfer: { label: "Oil transfer", color: "#f97316" },
  possible: { label: "Possible transfer", color: "#facc15" },
  supply: { label: "Supply visit", color: "#94a3b8" },
  moored: { label: "Moored side by side", color: "#94a3b8" },
} as const;

const headerButton = (active = false) => ({
  padding: "3px 10px",
  fontSize: 11,
  borderRadius: 6,
  cursor: "pointer",
  border: `1px solid ${active ? "#22d3ee" : "var(--border)"}`,
  background: active ? "rgba(34,211,238,0.15)" : "transparent",
  color: active ? "#22d3ee" : "var(--text-muted)",
});

const fmtTime = (value: string) =>
  new Date(value).toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "UTC" });

const hoursBetween = (start: string, end: string) =>
  Math.round((new Date(end).getTime() - new Date(start).getTime()) / 3_600_000);

function direction(meeting: JourneyEncounter, mmsi: number): string {
  if (meeting.cargo_from_mmsi == null) return "";
  return meeting.cargo_from_mmsi === mmsi ? "gave oil to" : "received oil from";
}

function Meeting({ meeting, mmsi, onOpen }: { meeting: JourneyEncounter; mmsi: number; onOpen: (mmsi: number) => void }) {
  const verdict = VERDICTS[meeting.verdict];
  return (
    <div data-testid="journey-meeting" style={{ marginTop: 6, padding: "6px 10px", borderRadius: 6, border: `1px solid ${verdict.color}`, fontSize: 12 }}>
      <b style={{ color: verdict.color }}>{verdict.label}</b> · {Math.round(meeting.confidence * 100)}% ·{" "}
      {direction(meeting, mmsi) || "alongside"}{" "}
      <button
        type="button"
        onClick={() => onOpen(meeting.partner_mmsi)}
        style={{ background: "none", border: "none", padding: 0, color: "#22d3ee", cursor: "pointer", fontSize: 12, textDecoration: "underline" }}
      >
        {meeting.partner_name || `MMSI ${meeting.partner_mmsi}`}
      </button>
      {meeting.partner_sanctioned && <span style={{ color: "#f87171", fontWeight: 700 }}> · sanctioned</span>}
      <div style={{ color: "var(--text-muted)" }}>
        {fmtTime(meeting.start_time)} → {fmtTime(meeting.end_time)} ({hoursBetween(meeting.start_time, meeting.end_time)}h)
        {meeting.estimated_volume_barrels != null && ` · ≈ ${Math.round(meeting.estimated_volume_barrels / 1000).toLocaleString()}k bbl`}
      </div>
    </div>
  );
}

function Step({ step, mmsi, onOpen }: { step: JourneyStep; mmsi: number; onOpen: (mmsi: number) => void }) {
  const isStop = step.kind === "stop";
  const draftChanged = step.draft_in != null && step.draft_out != null && step.draft_in !== step.draft_out;
  return (
    <li data-testid={`journey-${step.kind}`} style={{ borderLeft: `4px ${isStop ? "solid" : "dashed"} ${LOAD_COLORS[step.load]}`, padding: "6px 0 10px 12px" }}>
      <div style={{ fontWeight: 700, fontSize: 13 }}>
        {isStop ? `⚓ ${step.place}` : `→ Sailing ${Math.round(step.distance_nm ?? 0).toLocaleString()} nm`}
      </div>
      <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
        {fmtTime(step.start_time)} UTC · {hoursBetween(step.start_time, step.end_time)}h · {step.load === "unknown" ? "load unknown" : step.load}
        {isStop && step.draft_out != null && ` · draft ${draftChanged ? `${step.draft_in} → ${step.draft_out}` : step.draft_out} m`}
        {!isStop && (step.silent_hours ?? 0) >= 6 && ` · no signal for ${step.silent_hours}h`}
      </div>
      {step.encounters.map((meeting) => (
        <Meeting key={`${meeting.partner_mmsi}-${meeting.start_time}`} meeting={meeting} mmsi={mmsi} onOpen={onOpen} />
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
    <div
      role="dialog"
      aria-label="Vessel journey"
      onClick={onClose}
      style={{ position: "fixed", inset: 0, zIndex: 2000, background: "rgba(2,6,23,0.7)", display: "flex", alignItems: "center", justifyContent: "center", padding: 16 }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{ width: "min(640px, 100%)", maxHeight: "90vh", display: "flex", flexDirection: "column", background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: 10 }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 16px", borderBottom: "1px solid var(--border)", flexWrap: "wrap" }}>
          <h3 style={{ margin: 0, fontSize: 14, flex: 1 }}>
            🧭 {data?.name || `MMSI ${mmsi}`}
            {data?.sanctioned && <span style={{ color: "#f87171" }}> · sanctioned</span>}
          </h3>
          {mmsi !== startMmsi && (
            <button type="button" style={headerButton()} onClick={() => setMmsi(startMmsi)}>← Back</button>
          )}
          {RANGES.map((range) => (
            <button key={range} type="button" style={headerButton(days === range)} aria-pressed={days === range} onClick={() => setDays(range)}>
              {range}d
            </button>
          ))}
          <button type="button" style={headerButton()} aria-label="Close journey" onClick={onClose}>✕</button>
        </div>
        <div style={{ overflowY: "auto", padding: "12px 16px" }}>
          {error && <div style={{ color: "#f87171", fontSize: 12 }}>{error}</div>}
          {!error && !data && <div style={{ fontSize: 12 }}>Analyzing the track…</div>}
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
        </div>
      </div>
    </div>
  );
}

export function JourneyButton({ mmsi, label }: { mmsi: number; label: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        data-testid="journey-btn"
        onClick={() => setOpen(true)}
        style={{ alignSelf: "flex-start", padding: "5px 12px", fontSize: 12, fontWeight: 600, borderRadius: 6, cursor: "pointer", border: "1px solid #22d3ee", background: "rgba(34,211,238,0.1)", color: "#22d3ee" }}
      >
        {label}
      </button>
      {open && createPortal(<VesselJourneyModal mmsi={mmsi} onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}
