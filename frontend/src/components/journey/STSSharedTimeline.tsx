import type { JourneyLoad, JourneyStep, STSJourney, STSJourneyShip } from "@/lib/types";
import { STS_COLOR_CONTACT } from "../map/utils";
import { JourneyMeeting } from "./JourneyMeeting";
import { formatHours, formatShortTime, hoursBetween, LOAD_LABELS, SILENCE_WORTH_SHOWING_HOURS } from "./journeyFormat";
import { SHIP_COLORS, shipName } from "./STSRouteOverview";
import { buildTimelineRows, type TimelineRows } from "./timelineRows";
import styles from "./stsJourney.module.css";

const SHIP_COLUMNS = [1, 3];
const HEADER_ROWS = 1;

function loadBarStyle(load: JourneyLoad, color: string) {
  if (load === "loaded") return { background: color };
  return { border: `1px ${load === "empty" ? "solid" : "dotted"} ${color}` };
}

/** Share of the leg with no AIS signal: the ship could have been anywhere. */
function SilenceBar({ step }: { step: JourneyStep }) {
  const silent = step.silent_hours ?? 0;
  if (silent < SILENCE_WORTH_SHOWING_HOURS) return null;
  const share = Math.min(1, silent / Math.max(hoursBetween(step.start_time, step.end_time), silent));
  return (
    <div data-testid="journey-silence" className={styles.silence}>
      <div className={styles.silenceTrack}>
        <div className={styles.silenceGap} style={{ width: `${Math.round(share * 100)}%` }} />
      </div>
      no signal {formatHours(silent)}
    </div>
  );
}

function StepSummary({ step }: { step: JourneyStep }) {
  const duration = formatHours(hoursBetween(step.start_time, step.end_time));
  if (step.kind === "sail") {
    return (
      <>
        <b>⛴ {Math.round(step.distance_nm ?? 0).toLocaleString()} nm</b>
        <div>{step.from_place} → {step.to_place}</div>
        <div className={styles.muted}>{duration} · {LOAD_LABELS[step.load]}</div>
        <SilenceBar step={step} />
      </>
    );
  }
  const change = (step.draft_out ?? 0) - (step.draft_in ?? 0);
  return (
    <>
      <b>⚓ {step.place}</b>
      <div className={styles.muted}>
        {duration} · {LOAD_LABELS[step.load]}
        {step.draft_out != null && ` · draft ${change ? `${step.draft_in} → ${step.draft_out} m ${change > 0 ? "▼" : "▲"}` : `${step.draft_out} m`}`}
      </div>
    </>
  );
}

function StepBlock({ step, ship, index, gridRow }: { step: JourneyStep; ship: STSJourneyShip; index: number; gridRow: string }) {
  return (
    <div
      data-testid={`sts-step-${index === 0 ? "a" : "b"}`}
      className={`${styles.step} ${index === 0 ? styles.stepLeft : styles.stepRight} ${step.kind === "stop" ? styles.stop : ""}`}
      style={{ gridRow, gridColumn: SHIP_COLUMNS[index] }}
    >
      <div className={styles.loadBar} style={loadBarStyle(step.load, SHIP_COLORS[index])} />
      <div className={styles.stepBody}>
        <StepSummary step={step} />
        {step.encounters.map((meeting) => (
          <JourneyMeeting key={`${meeting.partner_mmsi}-${meeting.start_time}`} meeting={meeting} mmsi={ship.mmsi} />
        ))}
      </div>
    </div>
  );
}

function Section({ rows, ships, offset, hiddenTime }: { rows: TimelineRows; ships: STSJourneyShip[]; offset: number; hiddenTime: number }) {
  return (
    <>
      {rows.times.map((time, row) =>
        row === hiddenTime ? null : (
          <time key={time} className={styles.axisTime} style={{ gridRow: offset + row, gridColumn: 2 }}>
            {formatShortTime(time)}
          </time>
        ),
      )}
      {rows.blocks.map(({ step, ship, firstRow, endRow }) => (
        <StepBlock
          key={`${ship}-${step.kind}-${step.start_time}`}
          step={step}
          ship={ships[ship]}
          index={ship}
          gridRow={`${offset + firstRow} / ${offset + endRow}`}
        />
      ))}
      {ships.map((ship, index) =>
        rows.blocks.some((block) => block.ship === index) ? null : (
          <div key={ship.mmsi} className={styles.noTrack} style={{ gridRow: offset, gridColumn: SHIP_COLUMNS[index] }}>
            No movement recorded
          </div>
        ),
      )}
    </>
  );
}

/** Both voyages side by side on one time axis, joined where the ships met. */
export function STSSharedTimeline({ journey }: { journey: STSJourney }) {
  const { meeting, ships } = journey;
  const before = buildTimelineRows(ships.map((s) => s.steps_before), [meeting.start_time]);
  const after = buildTimelineRows(ships.map((s) => s.steps_after), [meeting.end_time]);
  const firstRow = 1 + HEADER_ROWS;
  // The meeting row takes the place of the last "before" time and the first "after" time.
  const meetingRow = firstRow + Math.max(before.times.length - 1, 1);
  return (
    <section className={styles.timeline} aria-label="Shared timeline">
      <div className={styles.axisLine} style={{ gridRow: `1 / ${meetingRow + 1 + after.times.length}` }} />
      {ships.map((ship, index) => (
        <div key={ship.mmsi} className={`${styles.shipHeader} ${index === 0 ? styles.shipHeaderLeft : ""}`} style={{ gridColumn: SHIP_COLUMNS[index], color: SHIP_COLORS[index] }}>
          {shipName(ship)}
          {ship.sanctioned && <span className={styles.sanctioned}> ⛔ sanctioned</span>}
          <div className={styles.muted}>
            {[ship.flag, ship.dwt != null && `${Math.round(ship.dwt / 1000)}k DWT`].filter(Boolean).join(" · ") || ship.mmsi}
          </div>
        </div>
      ))}
      <Section rows={before} ships={ships} offset={firstRow} hiddenTime={before.times.length - 1} />
      <div className={styles.meetingBar} style={{ gridRow: meetingRow, borderColor: STS_COLOR_CONTACT, color: STS_COLOR_CONTACT }}>
        ⇄ Side by side · {formatShortTime(meeting.start_time)} → {meeting.ongoing ? "now" : formatShortTime(meeting.end_time)}
      </div>
      <Section rows={after} ships={ships} offset={meetingRow + 1} hiddenTime={0} />
    </section>
  );
}
