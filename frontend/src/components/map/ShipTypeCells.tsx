import type { Vessel } from "@/lib/types";
import { DeadweightValue } from "./DeadweightValue";
import { ShipIcon } from "./ShipIcon";
import { fillOf, isGasCarrier, kindOf, sizeOf, typeSourceText } from "./shipTypes";

const note = { color: "var(--text-muted)", fontWeight: 500, fontSize: 11 };

/** The ship's cargo type with its source, and its size. */
export function ShipTypeCells({ vessel }: { vessel: Vessel }) {
  const kind = kindOf(vessel);
  const source = typeSourceText(vessel.tanker_type_source);
  const size = vessel.size_class ? sizeOf(vessel) : null;
  return (
    <>
      <div data-testid="ship-type">
        <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Type</div>
        <div style={{ fontWeight: 600, display: "flex", alignItems: "center", gap: 5 }}>
          <ShipIcon kind={kind.id} color={kind.color} length={24} fill={fillOf(vessel)} />
          {vessel.tanker_type ? kind.label : "Unknown"}
        </div>
        {source && <div style={note}>{source}</div>}
      </div>
      <div data-testid="ship-size">
        <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Size</div>
        <div style={{ fontWeight: 600 }}>
          {size ? (isGasCarrier(vessel) ? `As a ${size.id} tanker` : size.id) : "Unknown"}
          {size && <span style={note}> · {vessel.dwt ? size.tonnes : "from its length"}</span>}
        </div>
      </div>
      <div>
        <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Deadweight</div>
        <div style={{ fontWeight: 600 }}>
          <DeadweightValue dwt={vessel.dwt} source={vessel.dwt_source} />
        </div>
      </div>
    </>
  );
}
