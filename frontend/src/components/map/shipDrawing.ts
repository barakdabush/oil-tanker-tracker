/* Draws tankers seen from above, bow up. Used by the map (through cached sprites) and the legend. */
import type { ShipKind } from "./shipTypes";

const INK = "#0b1220";
const CARGO_WHITE = "#f8fafc";
const SANCTION_EDGE = { certain: "#ef4444", possible: "#fbbf24" } as const;
export const DETAILS_MIN_LENGTH = 18;

export interface ShipDrawing {
  kind: ShipKind;
  color: string;
  /** Length in px. */
  length: number;
  /** Cargo fill 0..1 from the stern; null = unknown. */
  fill: number | null;
  sanction?: keyof typeof SANCTION_EDGE | null;
  /** White outline, for the selected ship and an STS pair. */
  highlighted?: boolean;
}

export const shipWidth = (length: number) => length * (length < DETAILS_MIN_LENGTH ? 0.42 : 0.34);

function traceHull(ctx: CanvasRenderingContext2D, kind: ShipKind, L: number, w: number) {
  const bow = -L / 2;
  const stern = L / 2;
  ctx.beginPath();
  if (kind === "crude") {
    ctx.moveTo(-w, stern);
    ctx.lineTo(-w, bow + w);
    ctx.bezierCurveTo(-w, bow - w * 0.33, w, bow - w * 0.33, w, bow + w);
    ctx.lineTo(w, stern);
  } else if (kind === "special") {
    const corner = w * 0.45;
    ctx.moveTo(-w, stern);
    ctx.lineTo(-w, bow + corner);
    ctx.quadraticCurveTo(-w, bow, -w + corner, bow);
    ctx.lineTo(w - corner, bow);
    ctx.quadraticCurveTo(w, bow, w, bow + corner);
    ctx.lineTo(w, stern);
  } else {
    const shoulder = bow + L * 0.3;
    ctx.moveTo(-w * 0.75, stern);
    ctx.lineTo(-w, stern - w * 0.4);
    ctx.lineTo(-w, shoulder);
    ctx.quadraticCurveTo(-w * 0.85, bow + L * 0.12, 0, bow);
    ctx.quadraticCurveTo(w * 0.85, bow + L * 0.12, w, shoulder);
    ctx.lineTo(w, stern - w * 0.4);
    ctx.lineTo(w * 0.75, stern);
  }
  ctx.closePath();
}

/** An oil drop in the middle of the deck, its point towards the bow. */
function traceOilDrop(ctx: CanvasRenderingContext2D, L: number, w: number) {
  const radius = w * 0.64;
  const centre = L * 0.07;
  const side = Math.PI * 0.12; // Where the round part passes into the point
  ctx.beginPath();
  ctx.arc(0, centre, radius, -side, Math.PI + side);
  ctx.quadraticCurveTo(-radius * 0.45, centre - radius * 1.2, 0, centre - radius * 2.5);
  ctx.quadraticCurveTo(radius * 0.45, centre - radius * 1.2, radius * Math.cos(side), centre - radius * Math.sin(side));
}

/** Deck sign and bridge: `ink` for the oil drop, pipes and tanks, `tank` for the round gas tanks. */
function drawDeck(ctx: CanvasRenderingContext2D, kind: ShipKind, L: number, w: number, ink: string, tank: string) {
  const top = -L * 0.24;
  const bottom = L * 0.26;
  const deck = bottom - top;
  const line = Math.max(1.2, L * 0.045);
  ctx.fillStyle = ink;
  ctx.strokeStyle = ink;
  ctx.lineWidth = line;
  ctx.fillRect(-w * 0.62, L * 0.33, w * 1.24, L * 0.09);

  if (kind === "crude") {
    traceOilDrop(ctx, L, w);
    ctx.fill();
  } else if (kind === "product") {
    for (let i = 0; i < 3; i++) ctx.fillRect(-w * 0.8, top + deck * (0.06 + i * 0.36), w * 1.6, deck * 0.16);
  } else if (kind === "chemical") {
    const side = Math.min(w * 0.5, deck * 0.16);
    for (let row = 0; row < 4; row++) {
      for (const x of [-w * 0.4, w * 0.4]) {
        ctx.fillRect(x - side / 2, top + deck * (0.125 + row * 0.25) - side / 2, side, side);
      }
    }
  } else if (kind === "lng") {
    ctx.fillStyle = tank;
    for (let i = 0; i < 4; i++) {
      ctx.beginPath();
      ctx.arc(0, top + deck * (0.125 + i * 0.25), Math.min(w * 0.55, deck * 0.108), 0, Math.PI * 2);
      ctx.fill();
    }
  } else if (kind === "lpg") {
    ctx.strokeStyle = tank;
    ctx.lineWidth = w * 0.5;
    ctx.lineCap = "round";
    ctx.beginPath();
    for (const x of [-w * 0.42, w * 0.42]) {
      ctx.moveTo(x, top + w * 0.3);
      ctx.lineTo(x, bottom - w * 0.3);
    }
    ctx.stroke();
    ctx.lineCap = "butt";
  } else if (kind === "special") {
    ctx.lineWidth = line * 1.25;
    ctx.beginPath();
    ctx.arc(0, -L * 0.03, w * 0.56, 0, Math.PI * 2);
    ctx.stroke();
  }
}

/** Draw one ship around (0, 0), bow up. */
export function drawShip(ctx: CanvasRenderingContext2D, ship: ShipDrawing) {
  const { kind, color, length: L, fill } = ship;
  const w = shipWidth(L) / 2;
  const detailed = L >= DETAILS_MIN_LENGTH;
  const edge = ship.sanction ? SANCTION_EDGE[ship.sanction] : null;

  ctx.lineJoin = "round";
  traceHull(ctx, kind, L, w);
  // Rings from the outside in; the dark one keeps a hull apart from its edge and its neighbours
  const inner = ship.highlighted ? 5 : 3;
  const rings: [string, number][] = [];
  if (edge) rings.push([edge, inner + 4]);
  if (ship.highlighted) rings.push(["#ffffff", inner]);
  else rings.push([INK, inner]);
  for (const [ring, width] of rings) {
    ctx.strokeStyle = ring;
    ctx.lineWidth = width;
    ctx.stroke();
  }

  ctx.fillStyle = INK;
  ctx.fill();
  if (fill === null) {
    ctx.save();
    ctx.globalAlpha *= 0.38;
    ctx.fillStyle = color;
    ctx.fill();
    ctx.restore();
  }
  if (detailed) drawDeck(ctx, kind, L, w, color, color);

  if (fill) {
    ctx.save();
    traceHull(ctx, kind, L, w);
    ctx.clip();
    ctx.beginPath();
    ctx.rect(-w, L / 2 - L * fill, w * 2, L * fill);
    ctx.clip();
    ctx.fillStyle = color;
    ctx.fillRect(-w, -L / 2, w * 2, L);
    if (detailed) drawDeck(ctx, kind, L, w, INK, CARGO_WHITE);
    ctx.restore();
    if (detailed && kind === "crude" && fill < 1) {
      // The edge of the cargo would cut the drop into two colours, so it is drawn whole on top
      traceOilDrop(ctx, L, w);
      ctx.fillStyle = INK;
      ctx.fill();
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.stroke();
    }
  }

  traceHull(ctx, kind, L, w);
  ctx.strokeStyle = color;
  ctx.lineWidth = detailed ? 1.5 : 1.3;
  ctx.stroke();
}

/** The simple mark used when zoomed out. */
export function drawDot(ctx: CanvasRenderingContext2D, color: string, radius: number, sanction?: ShipDrawing["sanction"]) {
  ctx.beginPath();
  ctx.arc(0, 0, radius, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
  ctx.lineWidth = sanction ? 1.6 : 1;
  ctx.strokeStyle = sanction ? SANCTION_EDGE[sanction] : INK;
  ctx.stroke();
}

export type ShipBadge = "berth" | "anchor";
export const BADGE_RADIUS = 5;

/** Small sign beside a ship: loading arrows at a berth, an anchor in a queue. */
export function drawBadge(ctx: CanvasRenderingContext2D, badge: ShipBadge) {
  ctx.beginPath();
  if (badge === "berth") ctx.roundRect(-BADGE_RADIUS, -BADGE_RADIUS, BADGE_RADIUS * 2, BADGE_RADIUS * 2, 2.5);
  else ctx.arc(0, 0, BADGE_RADIUS, 0, Math.PI * 2);
  ctx.fillStyle = badge === "berth" ? "#0284c7" : "#b45309";
  ctx.fill();
  ctx.lineWidth = 1;
  ctx.strokeStyle = badge === "berth" ? "#7dd3fc" : "#fcd34d";
  ctx.stroke();

  ctx.save();
  ctx.scale(0.48, 0.48);
  ctx.translate(-8, -8);
  ctx.strokeStyle = "#ffffff";
  ctx.lineWidth = 2;
  ctx.lineCap = "round";
  ctx.lineJoin = "round";
  ctx.stroke(
    new Path2D(
      badge === "berth"
        ? "M5 10V3M5 3L2.5 5.5M5 3L7.5 5.5M11 3v7M11 10l-2.5-2.5M11 10l2.5-2.5M2 13.5h12"
        : "M9.4 3.2a1.4 1.4 0 1 1-2.8 0a1.4 1.4 0 1 1 2.8 0M8 4.6V13.5M5.2 6.8h5.6M3.2 9.5c0 2.6 2.1 4 4.8 4s4.8-1.4 4.8-4",
    ),
  );
  ctx.restore();
}
