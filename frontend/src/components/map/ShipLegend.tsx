import React from "react";
import { ShipIcon } from "./ShipIcon";
import { SHIP_KINDS, SHIP_SIZES, type ShipKind } from "./shipTypes";
import type { ShipColour } from "./useShipColour";
import type { ShipFilter } from "./useShipFilter";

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

export function SanctionedOnlySwitch({ filter }: { filter: ShipFilter }) {
  return (
    <div className="ship-colour-switch">
      <button
        type="button"
        data-testid="ship-sanctioned-only"
        aria-pressed={filter.sanctionedOnly}
        title="Show only ships on the US or UK sanctions list"
        onClick={filter.toggleSanctionedOnly}
      >
        Sanctioned only
      </button>
    </div>
  );
}

/** What the shape, length and fill of a ship on the map mean. Types and sizes can be hidden here. */
export function ShipShapeLegend({
  colour,
  counts,
  filter,
  hiddenShips,
  replayMode,
}: {
  colour: ShipColour;
  counts: Partial<Record<ShipKind, number>>;
  filter: ShipFilter;
  hiddenShips: number;
  replayMode: boolean;
}) {
  // The load at a past moment is not known
  const fills = replayMode ? FILLS.filter(({ fill }) => fill === null) : FILLS;
  return (
    <div className="ship-legend" data-testid="ship-shape-legend">
      <div className="ship-legend-title">Shape = cargo type · tap to hide</div>
      <div className="ship-legend-kinds">
        {SHIP_KINDS.map(({ id, label, color }) => (
          <button
            key={id}
            type="button"
            className="ship-legend-kind"
            data-testid={`ship-kind-${id}`}
            aria-pressed={!filter.hiddenKinds.has(id)}
            title={`Show or hide: ${label}`}
            onClick={() => filter.toggleKind(id)}
          >
            <ShipIcon kind={id} color={colour === "type" ? color : NEUTRAL} />
            <span>{label}</span>
            <span className="ship-legend-count">{counts[id] ?? 0}</span>
          </button>
        ))}
      </div>
      <div className="ship-legend-title">Length = size · tap to hide</div>
      <div className="ship-legend-row">
        {[...SHIP_SIZES].reverse().map(({ id, tonnes, length }) => (
          <button
            key={id}
            type="button"
            data-testid={`ship-size-${id}`}
            aria-pressed={!filter.hiddenSizes.has(id)}
            title={`Show or hide ${id}: ${tonnes}`}
            onClick={() => filter.toggleSize(id)}
          >
            <ShipIcon kind="unknown" color={NEUTRAL} length={Math.round(length * 0.62)} />
            {id}
          </button>
        ))}
      </div>
      {filter.isActive && (
        <button type="button" className="ship-legend-reset" data-testid="ship-filter-reset" onClick={filter.reset}>
          {hiddenShips} hidden · Show all
        </button>
      )}
      <div className="ship-legend-title">Fill = cargo on board</div>
      <div className="ship-legend-row">
        {fills.map(({ label, fill }) => (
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
