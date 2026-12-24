import type { STSJourney, STSJourneyShip } from "@/lib/types";

export interface DistanceRow {
  time: number;
  distance: number;
  /** Line heights: half the distance above the middle and half below. Null where the other style is drawn. */
  a: number | null;
  b: number | null;
  aGuess: number | null;
  bGuess: number | null;
}

export interface StopDot {
  time: number;
  y: number;
  ship: number;
  place: string;
}

const ms = (value: string) => new Date(value).getTime();

/** Both ships mirrored around a middle line, so the gap between them is their distance. */
export function toDistanceRows({ separation }: STSJourney): DistanceRow[] {
  return separation.map(({ time, distance_nm: distance, estimated }, i) => {
    const half = distance / 2;
    // The guessed stretch also takes the point before and after it, so the two styles join up
    const besideGuess = estimated || separation[i - 1]?.estimated || separation[i + 1]?.estimated;
    return {
      time: ms(time),
      distance,
      a: estimated ? null : half,
      b: estimated ? null : -half,
      aGuess: besideGuess ? half : null,
      bGuess: besideGuess ? -half : null,
    };
  });
}

/** One dot per stop, on its ship's line. Stops outside the graph's time are left out. */
export function toStopDots(ships: STSJourneyShip[], rows: DistanceRow[]): StopDot[] {
  return ships.flatMap((ship, index) =>
    ship.stops.flatMap((stop) => {
      const middle = (ms(stop.start_time) + ms(stop.end_time)) / 2;
      const row = rows.find((r) => r.time >= middle);
      if (!row || middle < rows[0].time) return [];
      return [{ time: row.time, y: (index === 0 ? 1 : -1) * (row.distance / 2), ship: index, place: stop.place }];
    }),
  );
}

export function placeAt(ship: STSJourneyShip, time: number): string | null {
  return ship.stops.find((stop) => ms(stop.start_time) <= time && time <= ms(stop.end_time))?.place ?? null;
}
