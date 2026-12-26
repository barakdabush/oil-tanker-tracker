import { useCallback, useMemo, useState } from "react";
import type { SizeClass, Vessel } from "@/lib/types";
import { kindOf, sizeOf, type ShipKind } from "./shipTypes";

export interface ShipFilter {
  hiddenKinds: ReadonlySet<ShipKind>;
  hiddenSizes: ReadonlySet<SizeClass>;
  toggleKind: (kind: ShipKind) => void;
  toggleSize: (size: SizeClass) => void;
  reset: () => void;
  isShown: (ship: Pick<Vessel, "tanker_type" | "size_class">) => boolean;
  isActive: boolean;
}

const NOTHING: ReadonlySet<never> = new Set<never>();

function toggled<T>(set: ReadonlySet<T>, item: T): ReadonlySet<T> {
  const next = new Set(set);
  if (!next.delete(item)) next.add(item);
  return next;
}

/** Ship types and sizes left out of the map. Not remembered, so that no ship is missing by surprise later. */
export function useShipFilter(): ShipFilter {
  const [hiddenKinds, setHiddenKinds] = useState<ReadonlySet<ShipKind>>(NOTHING);
  const [hiddenSizes, setHiddenSizes] = useState<ReadonlySet<SizeClass>>(NOTHING);

  const toggleKind = useCallback((kind: ShipKind) => setHiddenKinds((set) => toggled(set, kind)), []);
  const toggleSize = useCallback((size: SizeClass) => setHiddenSizes((set) => toggled(set, size)), []);
  const reset = useCallback(() => {
    setHiddenKinds(NOTHING);
    setHiddenSizes(NOTHING);
  }, []);
  const isShown = useCallback(
    (ship: Pick<Vessel, "tanker_type" | "size_class">) => !hiddenKinds.has(kindOf(ship).id) && !hiddenSizes.has(sizeOf(ship).id),
    [hiddenKinds, hiddenSizes],
  );
  const isActive = hiddenKinds.size + hiddenSizes.size > 0;
  return useMemo(
    () => ({ hiddenKinds, hiddenSizes, toggleKind, toggleSize, reset, isShown, isActive }),
    [hiddenKinds, hiddenSizes, toggleKind, toggleSize, reset, isShown, isActive],
  );
}
