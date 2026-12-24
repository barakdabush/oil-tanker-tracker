import type { JourneyStep } from "@/lib/types";

/** Times closer than this share one row, so near-simultaneous arrivals line up. */
const SAME_ROW_MS = 30 * 60_000;

export interface TimelineBlock {
  step: JourneyStep;
  ship: number;
  /** Zero-based row where the step starts, and the row where it ends (exclusive). */
  firstRow: number;
  endRow: number;
}

export interface TimelineRows {
  times: number[];
  blocks: TimelineBlock[];
}

/**
 * Put both ships' steps on one list of times. Rows are not to scale: a three-hour stop
 * and a three-week voyage stay equally readable, and steps in the same row overlap in time.
 */
export function buildTimelineRows(stepsPerShip: JourneyStep[][], edges: string[] = []): TimelineRows {
  const ms = (value: string) => new Date(value).getTime();
  const all = [...stepsPerShip.flat().flatMap((s) => [ms(s.start_time), ms(s.end_time)]), ...edges.map(ms)].sort((a, b) => a - b);
  const times: number[] = [];
  for (const time of all) {
    if (times.length === 0 || time - times[times.length - 1] > SAME_ROW_MS) times.push(time);
  }
  const rowOf = (time: number) => {
    let row = 0;
    while (row + 1 < times.length && times[row + 1] <= time) row += 1;
    return row;
  };
  const blocks = stepsPerShip.flatMap((steps, ship) =>
    steps.map((step) => {
      const firstRow = rowOf(ms(step.start_time));
      return { step, ship, firstRow, endRow: Math.max(rowOf(ms(step.end_time)), firstRow + 1) };
    }),
  );
  return { times, blocks };
}
