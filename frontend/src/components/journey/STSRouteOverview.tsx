import type { JourneyEndpoint, JourneyLoad, STSJourney, STSJourneyShip } from "@/lib/types";
import { STS_COLOR_A, STS_COLOR_B, STS_COLOR_CONTACT } from "../map/utils";
import { ENDPOINT_LABELS, flowTitle, formatBarrels, formatHours, formatShortTime, hoursBetween } from "./journeyFormat";
import styles from "./stsJourney.module.css";

export const SHIP_COLORS = [STS_COLOR_A, STS_COLOR_B];

export const shipName = (ship: STSJourneyShip) => ship.name || `MMSI ${ship.mmsi}`;

function Endpoint({ endpoint, ship, index, end }: { endpoint: JourneyEndpoint | null; ship: STSJourneyShip; index: number; end: "source" | "destination" }) {
  const isEta = endpoint?.basis === "declared";
  return (
    <div
      data-testid={`sts-${end}-${index === 0 ? "a" : "b"}`}
      className={styles.endpoint}
      style={{ gridArea: `${end}${index}`, borderColor: SHIP_COLORS[index], borderStyle: isEta ? "dashed" : "solid" }}
    >
      <div className={styles.shipLabel} style={{ color: SHIP_COLORS[index] }}>{shipName(ship)}</div>
      <div className={styles.muted}>{endpoint ? ENDPOINT_LABELS[endpoint.basis] : end === "source" ? "Source" : "Destination"}</div>
      <div className={styles.place}>{endpoint?.place ?? "Unknown"}</div>
      {endpoint?.time && <div className={styles.muted}>{isEta && "ETA "}{formatShortTime(endpoint.time)}</div>}
      {endpoint?.remaining_nm != null && <div className={styles.muted}>{Math.round(endpoint.remaining_nm).toLocaleString()} nm to go</div>}
    </div>
  );
}

/** Two lines joining at the transfer (or leaving it). Thick = loaded, thin = empty, dotted = unknown. */
function Braid({ loads, planned, leaving }: { loads: JourneyLoad[]; planned: boolean[]; leaving?: boolean }) {
  const area = leaving ? "braidOut" : "braidIn";
  return (
    <svg className={styles.braid} style={{ gridArea: area }} viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
      {loads.map((load, index) => {
        const outer = index === 0 ? 25 : 75;
        const inner = index === 0 ? 46 : 54;
        const [from, to] = leaving ? [inner, outer] : [outer, inner];
        return (
          <path
            key={index}
            d={`M0 ${from} C50 ${from} 50 ${to} 100 ${to}`}
            fill="none"
            stroke={SHIP_COLORS[index]}
            strokeWidth={load === "loaded" ? 8 : 2}
            strokeDasharray={load === "unknown" ? "2 5" : planned[index] ? "10 6" : undefined}
            vectorEffect="non-scaling-stroke"
          />
        );
      })}
    </svg>
  );
}

function HullLevel({ fill, draft, color, when }: { fill: number | null; draft: number | null; color: string; when: string }) {
  return (
    <div className={styles.hull}>
      <div className={styles.hullTank} style={{ borderColor: color, borderStyle: fill == null ? "dashed" : "solid" }}>
        {fill != null && <div style={{ height: `${Math.round(fill * 100)}%`, background: color }} />}
      </div>
      <span>{draft != null ? `${draft} m` : "?"}</span>
      <span className={styles.muted}>{when}</span>
    </div>
  );
}

function ShipCargo({ ship, index }: { ship: STSJourneyShip; index: number }) {
  const color = SHIP_COLORS[index];
  const { barrels_before: before, barrels_after: after } = ship;
  return (
    <div data-testid={`sts-cargo-${index === 0 ? "a" : "b"}`} className={styles.shipCargo}>
      <div className={styles.shipLabel} style={{ color }}>{shipName(ship)}</div>
      <div className={styles.hulls}>
        <HullLevel fill={ship.fill_before} draft={ship.draft_before} color={color} when="before" />
        <HullLevel fill={ship.fill_after} draft={ship.draft_after} color={color} when="after" />
      </div>
      {ship.draft_static && <div className={styles.muted}>draft never updated</div>}
      {(before != null || after != null) && (
        <div className={styles.muted}>
          {before != null ? formatBarrels(before) : "?"} → {after != null ? formatBarrels(after) : "?"}
        </div>
      )}
    </div>
  );
}

function Transfer({ journey }: { journey: STSJourney }) {
  const { meeting, ships } = journey;
  const giver = ships.findIndex((ship) => ship.role === "giver");
  return (
    <div data-testid="sts-transfer" className={styles.transfer} style={{ borderColor: STS_COLOR_CONTACT }}>
      <div className={styles.transferTitle} style={{ color: STS_COLOR_CONTACT }}>
        ⚓ {meeting.place ?? "Ship-to-ship meeting"}
      </div>
      <div className={styles.muted}>
        {formatShortTime(meeting.start_time)} → {meeting.ongoing ? "now" : formatShortTime(meeting.end_time)} UTC ·{" "}
        {formatHours(hoursBetween(meeting.start_time, meeting.end_time))} side by side
      </div>
      <div className={styles.transferCargo}>
        <ShipCargo ship={ships[0]} index={0} />
        <div className={styles.flow}>
          <div className={styles.flowArrow} style={{ color: giver >= 0 ? SHIP_COLORS[giver] : "var(--text-muted)" }}>
            {giver === 0 ? "━━▶" : giver === 1 ? "◀━━" : "╌╌╌"}
          </div>
          {meeting.estimated_volume_barrels != null && <b>≈ {formatBarrels(meeting.estimated_volume_barrels)}</b>}
          <div>{flowTitle(meeting.flow)}</div>
          {meeting.confidence != null && <div className={styles.muted}>Meeting itself: {Math.round(meeting.confidence * 100)}% sure</div>}
        </div>
        <ShipCargo ship={ships[1]} index={1} />
      </div>
      <ul data-testid="sts-reasons" className={styles.reasons} aria-label="Why we think so">
        {meeting.flow.reasons.map((reason) => <li key={reason}>{reason}</li>)}
      </ul>
    </div>
  );
}

/** Source → transfer → destination of both ships at a glance. */
export function STSRouteOverview({ journey }: { journey: STSJourney }) {
  const { ships } = journey;
  return (
    <section className={styles.overview} aria-label="Source to destination">
      {ships.map((ship, index) => (
        <Endpoint key={`source-${ship.mmsi}`} endpoint={ship.source} ship={ship} index={index} end="source" />
      ))}
      <Braid loads={ships.map((s) => s.load_before)} planned={[false, false]} />
      <Transfer journey={journey} />
      <Braid loads={ships.map((s) => s.load_after)} planned={ships.map((s) => s.destination?.basis === "declared")} leaving />
      {ships.map((ship, index) => (
        <Endpoint key={`destination-${ship.mmsi}`} endpoint={ship.destination} ship={ship} index={index} end="destination" />
      ))}
    </section>
  );
}
