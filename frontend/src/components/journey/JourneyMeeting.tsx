import { SanctionReason } from "../Sanction";
import type { JourneyEncounter } from "@/lib/types";
import { formatBarrels, formatHours, formatShortTime, hoursBetween } from "./journeyFormat";

const VERDICTS = {
  transfer: { label: "Oil transfer", color: "#f97316" },
  possible: { label: "Possible transfer", color: "#facc15" },
  supply: { label: "Supply visit", color: "#94a3b8" },
  moored: { label: "Moored side by side", color: "#94a3b8" },
} as const;

function direction(meeting: JourneyEncounter, mmsi: number): string {
  if (meeting.cargo_from_mmsi == null) return "alongside";
  return meeting.cargo_from_mmsi === mmsi ? "gave oil to" : "received oil from";
}

/** Another tanker met during a stop. With ``onOpen`` its name links to its own journey. */
export function JourneyMeeting({ meeting, mmsi, onOpen }: { meeting: JourneyEncounter; mmsi: number; onOpen?: (mmsi: number) => void }) {
  const verdict = VERDICTS[meeting.verdict];
  const partner = meeting.partner_name || `MMSI ${meeting.partner_mmsi}`;
  return (
    <div data-testid="journey-meeting" style={{ marginTop: 6, padding: "6px 10px", borderRadius: 6, border: `1px solid ${verdict.color}`, fontSize: 12 }}>
      <b style={{ color: verdict.color }}>{verdict.label}</b> · {Math.round(meeting.confidence * 100)}% · {direction(meeting, mmsi)}{" "}
      {onOpen ? (
        <button
          type="button"
          onClick={() => onOpen(meeting.partner_mmsi)}
          style={{ background: "none", border: "none", padding: 0, color: "#22d3ee", cursor: "pointer", fontSize: 12, textDecoration: "underline" }}
        >
          {partner}
        </button>
      ) : (
        <b>{partner}</b>
      )}
      {meeting.partner_sanctioned && <span style={{ color: "#f87171", fontWeight: 700 }}> · sanctioned</span>}
      <SanctionReason match={meeting.partner_sanction} />
      <div style={{ color: "var(--text-muted)" }}>
        {formatShortTime(meeting.start_time)} → {formatShortTime(meeting.end_time)} ({formatHours(hoursBetween(meeting.start_time, meeting.end_time))})
        {meeting.estimated_volume_barrels != null && ` · ≈ ${formatBarrels(meeting.estimated_volume_barrels)}`}
        {meeting.draft_basis === "shared" && " · amount unknown: one new draft covers several meetings"}
      </div>
    </div>
  );
}
