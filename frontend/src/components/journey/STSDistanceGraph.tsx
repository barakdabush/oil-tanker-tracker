import { Line, LineChart, ReferenceArea, ReferenceDot, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { STSJourney, STSJourneyShip } from "@/lib/types";
import { STS_COLOR_CONTACT } from "../map/utils";
import { placeAt, toDistanceRows, toStopDots, type DistanceRow } from "./distanceRows";
import { formatShortTime, SHIP_COLORS } from "./journeyFormat";
import { ShipTag } from "./ShipTag";
import styles from "./stsJourney.module.css";

// The first line is wider, so both stay visible when they lie on each other
const LINE_WIDTHS = [5, 2];
// Ships moving around one anchorage must not look as if they crossed an ocean
const MIN_SCALE_NM = 100;
const DAY_MS = 24 * 3_600_000;

/** The hour is added on short graphs, where the same day would repeat. */
const formatTick = (time: number, spanMs: number) =>
  new Date(time).toLocaleString("en-GB", {
    day: "numeric", month: "short", timeZone: "UTC",
    ...(spanMs < 5 * DAY_MS && { hour: "2-digit", minute: "2-digit" }),
  });

const formatDistance = (nm: number) => (nm < 1 ? "Side by side" : `${Math.round(nm).toLocaleString()} nm apart`);

function Route({ ship, index }: { ship: STSJourneyShip; index: number }) {
  return (
    <div data-testid={`sts-route-${index === 0 ? "a" : "b"}`} className={styles.route}>
      <ShipTag ship={ship} index={index} />
      <span>{ship.source?.place ?? "Unknown"} → {ship.destination?.place ?? "Unknown"}</span>
    </div>
  );
}

function HoverCard({ row, journey }: { row: DistanceRow; journey: STSJourney }) {
  const { meeting, ships } = journey;
  const together = row.time >= Date.parse(meeting.start_time) && row.time <= Date.parse(meeting.end_time);
  return (
    <div className={styles.hoverCard}>
      <b>{together ? "Side by side" : formatDistance(row.distance)}</b>
      {row.aGuess != null && <span className={styles.muted}> (no signal, guess)</span>}
      <div className={styles.muted}>{formatShortTime(row.time)} UTC</div>
      {!together && ships.map((ship, index) => (
        <div key={ship.mmsi}><ShipTag ship={ship} index={index} /> {placeAt(ship, row.time) ?? "sailing"}</div>
      ))}
    </div>
  );
}

/** Label above the transfer, kept inside the graph when the transfer is at its edge. */
function transferLabel(share: number) {
  const anchor = share > 0.9 ? "end" : share < 0.1 ? "start" : "middle";
  return function TransferLabel({ viewBox }: { viewBox?: { x?: number; width?: number } }) {
    const { x = 0, width = 0 } = viewBox ?? {};
    const at = anchor === "end" ? x + width : anchor === "start" ? x : x + width / 2;
    return <text x={at} y={12} textAnchor={anchor} fontSize={11} fill="var(--text-primary)">Transfer</text>;
  };
}

/** Two lines over time. The gap between them is how far apart the ships were. */
export function STSDistanceGraph({ journey }: { journey: STSJourney }) {
  const { meeting, ships } = journey;
  const rows = toDistanceRows(journey);
  if (rows.length === 0) {
    return (
      <section className={styles.graph}>
        {ships.map((ship, index) => <Route key={ship.mmsi} ship={ship} index={index} />)}
        <div className={styles.muted}>No graph: the two ships were never tracked at the same time.</div>
      </section>
    );
  }
  const farthest = Math.max(...rows.map((row) => row.distance));
  const top = (Math.max(farthest, MIN_SCALE_NM) / 2) * 1.1;
  const [first, last] = [rows[0].time, rows[rows.length - 1].time];
  const inRange = (time: string) => Math.min(last, Math.max(first, Date.parse(time)));
  const [start, end] = [inRange(meeting.start_time), inRange(meeting.end_time)];
  return (
    <section className={styles.graph} aria-label="Distance between the ships">
      <Route ship={ships[0]} index={0} />
      <div data-testid="sts-distance-graph" className={styles.plot}>
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={rows} margin={{ top: 18, right: 10, bottom: 0, left: 10 }}>
            <XAxis dataKey="time" type="number" domain={[first, last]} tickFormatter={(time) => formatTick(time, last - first)} minTickGap={30} tick={{ fontSize: 11, fill: "var(--text-secondary)" }} tickLine={false} axisLine={{ stroke: "var(--border)" }} />
            <YAxis hide domain={[-top, top]} />
            <ReferenceArea x1={start} x2={end} fill={STS_COLOR_CONTACT} fillOpacity={0.18} stroke={STS_COLOR_CONTACT} strokeOpacity={0.5} label={transferLabel(((start + end) / 2 - first) / (last - first))} />
            {(["a", "b"] as const).flatMap((key, index) => [
              <Line key={key} dataKey={key} stroke={SHIP_COLORS[index]} strokeWidth={LINE_WIDTHS[index]} dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />,
              <Line key={`${key}Guess`} dataKey={`${key}Guess`} stroke={SHIP_COLORS[index]} strokeWidth={2} strokeDasharray="3 5" dot={false} activeDot={false} isAnimationActive={false} />,
            ])}
            {toStopDots(ships, rows).map((dot) => (
              <ReferenceDot key={`${dot.ship}-${dot.time}-${dot.place}`} x={dot.time} y={dot.y} r={5} fill={SHIP_COLORS[dot.ship]} stroke="var(--bg-card)" strokeWidth={2} />
            ))}
            <Tooltip content={({ active, payload }) => (active && payload?.length ? <HoverCard row={payload[0].payload as DistanceRow} journey={journey} /> : null)} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <Route ship={ships[1]} index={1} />
      <div className={`${styles.muted} ${styles.caption}`}>
        Gap between the lines = distance between the ships (farthest: {Math.round(farthest).toLocaleString()} nm).
        Dots are stops, dashed = no signal. Covers only the time both ships were tracked.
      </div>
    </section>
  );
}
