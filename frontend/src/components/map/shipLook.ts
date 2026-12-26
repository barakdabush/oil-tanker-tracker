/* What the live map and the replay share: the look of a ship itself, and its tooltip. */
import type { Vessel } from "@/lib/types";
import type { ShipLook, ShipMarker } from "./ShipMarker";
import { kindOf, sizeOf } from "./shipTypes";

type ShipIdentity = Pick<Vessel, "mmsi" | "name" | "tanker_type" | "size_class" | "is_sanctioned" | "sanction">;

/** Shape, size and sanctions edge: the part of the look that does not change while a ship sails. */
export function hullLook(
  ship: ShipIdentity,
): Pick<ShipLook, "kind" | "length" | "dot" | "rank" | "sanction"> {
  const { length, dot, rank } = sizeOf(ship);
  const sanction = ship.is_sanctioned ? "certain" : ship.sanction ? "possible" : null;
  return { kind: kindOf(ship).id, length, dot, rank, sanction };
}

/** As text nodes, because ship names come from outside. */
function tooltipContent(ship: ShipIdentity, note?: string): HTMLElement {
  const root = document.createElement("div");
  root.style.cssText = "color:#111;font-size:12px;font-family:sans-serif";
  root.append((ship.name || `MMSI ${ship.mmsi}`) + (note ? ` · ${note}` : ""));
  const facts = [ship.tanker_type ? kindOf(ship).label : null, ship.size_class].filter(Boolean).join(" · ");
  if (facts) {
    const line = document.createElement("div");
    line.style.cssText = "color:#475569;font-size:11px";
    line.append(facts);
    root.append(line);
  }
  return root;
}

/** Name, type and size above the ship; built when it opens. */
export function bindShipTooltip(layer: ShipMarker, describe: () => { ship: ShipIdentity; note?: string }) {
  layer.bindTooltip(
    () => {
      const { ship, note } = describe();
      return tooltipContent(ship, note);
    },
    { direction: "top" },
  );
  layer.on("tooltipopen", ({ tooltip }) => {
    tooltip.options.offset = [0, -layer.reach() - 4];
    tooltip.update();
  });
}
