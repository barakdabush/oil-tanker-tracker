import React from "react";
import { ShipIcon } from "./ShipIcon";
import { SHIP_KINDS, SHIP_SIZES, type ShipKind } from "./shipTypes";
import type { ShipColour } from "./useShipColour";

const NEUTRAL = "#cbd5e1";
const FILLS: { label: string; fill: number | null }[] = [
  { label: "Empty", fill: 0 },
  { label: "Half", fill: 0.5 },
  { label: "Full", fill: 1 },
  { label: "Unknown", fill: null },
];

export function ShipColourSwitch({
  colour,
  onChange,
  children,
}: {
  colour: ShipColour;
  onChange: (next: ShipColour) => void;
  children?: React.ReactNode;
}) {
  return (
    <div className="ship-colour-switch" role="group" aria-label="Ship colour">
      <span>Colour</span>
      {(["status", "type"] as const).map((option) => (
        <button
          key={option}
          type="button"
          data-testid={`ship-colour-${option}`}
          aria-pressed={colour === option}
          onClick={() => onChange(option)}
        >
          {option === "status" ? "Status" : "Type"}
        </button>
      ))}
      {children}
    </div>
  );
}

/** What the shape, length and fill of a ship on the map mean. */
export function ShipShapeLegend({
  colour,
  counts,
}: {
  colour: ShipColour;
  counts: Partial<Record<ShipKind, number>>;
}) {
  return (
    <div className="ship-legend" data-testid="ship-shape-legend">
      <div className="ship-legend-title">Shape = cargo type</div>
      <div className="ship-legend-kinds">
        {SHIP_KINDS.map(({ id, label, color }) => (
          <span key={id} className="ship-legend-kind">
            <ShipIcon kind={id} color={colour === "type" ? color : NEUTRAL} />
            <span>{label}</span>
            <span className="ship-legend-count">{counts[id] ?? 0}</span>
          </span>
        ))}
      </div>
      <div className="ship-legend-title">Length = size</div>
      <div className="ship-legend-row">
        {[...SHIP_SIZES].reverse().map(({ id, tonnes, length }) => (
          <span key={id} title={`${id}: ${tonnes}`}>
            <ShipIcon kind="unknown" color={NEUTRAL} length={Math.round(length * 0.62)} />
            {id}
          </span>
        ))}
      </div>
      <div className="ship-legend-title">Fill = cargo on board</div>
      <div className="ship-legend-row">
        {FILLS.map(({ label, fill }) => (
          <span key={label}>
            <ShipIcon kind="product" color={NEUTRAL} fill={fill} />
            {label}
          </span>
        ))}
      </div>
      <div className="ship-legend-edge">
        <i style={{ borderColor: "#ef4444" }} /> Sanctioned
        <i style={{ borderColor: "#fbbf24" }} /> Possibly
      </div>
    </div>
  );
}
