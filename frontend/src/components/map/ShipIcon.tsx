import React, { useEffect, useRef } from "react";
import { drawShip, shipWidth, type ShipDrawing } from "./shipDrawing";

const MARGIN = 4;
const PIXEL_RATIO = 3;

/** One ship as drawn on the map, with its bow to the right. */
export function ShipIcon({ kind, color, length = 26, fill = 1 }: Pick<ShipDrawing, "kind" | "color"> & Partial<Pick<ShipDrawing, "length" | "fill">>) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const width = length + MARGIN * 2;
  const height = Math.ceil(shipWidth(length)) + MARGIN * 2;

  useEffect(() => {
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(PIXEL_RATIO, 0, 0, PIXEL_RATIO, 0, 0);
    ctx.clearRect(0, 0, width, height);
    ctx.translate(width / 2, height / 2);
    ctx.rotate(Math.PI / 2);
    drawShip(ctx, { kind, color, length, fill });
  }, [kind, color, length, fill, width, height]);

  return (
    <canvas
      ref={canvasRef}
      width={width * PIXEL_RATIO}
      height={height * PIXEL_RATIO}
      style={{ width, height, flexShrink: 0 }}
      aria-hidden="true"
    />
  );
}
