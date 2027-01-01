import { useCallback, useMemo, useState } from "react";
import type { SizeClass, Vessel } from "@/lib/types";
import { kindOf, sizeOf, type ShipKind } from "./shipTypes";

export interface ShipFilter {
  hiddenKinds: ReadonlySet<ShipKind>;
  hiddenSizes: ReadonlySet<SizeClass>;
  sanctionedOnly: boolean;
  toggleSanctionedOnly: () => void;
  toggleKind: (kind: ShipKind) => void;
  toggleSize: (size: SizeClass) => void;
  reset: () => void;
  isShown: (ship: Pick<Vessel, "tanker_type" | "size_class" | "is_sanctioned">) => boolean;
  isActive: boolean;
}

const NOTHING: ReadonlySet<never> = new Set<never>();

function toggled<T>(set: ReadonlySet<T>, item: T): ReadonlySet<T> {
  const next = new Set(set);
  if (!next.delete(item)) next.add(item);
  return next;
}

/** Ships left out of the map. Not remembered, so that no ship is missing by surprise later. */
export function useShipFilter(): ShipFilter {
  const [hiddenKinds, setHiddenKinds] = useState<ReadonlySet<ShipKind>>(NOTHING);
  const [hiddenSizes, setHiddenSizes] = useState<ReadonlySet<SizeClass>>(NOTHING);

  const [sanctionedOnly, setSanctionedOnly] = useState(false);

  const toggleSanctionedOnly = useCallback(() => setSanctionedOnly((only) => !only), []);
  const toggleKind = useCallback((kind: ShipKind) => setHiddenKinds((set) => toggled(set, kind)), []);
  const toggleSize = useCallback((size: SizeClass) => setHiddenSizes((set) => toggled(set, size)), []);
  const reset = useCallback(() => {
    setHiddenKinds(NOTHING);
    setHiddenSizes(NOTHING);
    setSanctionedOnly(false);
  }, []);
  const isShown = useCallback(
    (ship: Pick<Vessel, "tanker_type" | "size_class" | "is_sanctioned">) =>
      (!sanctionedOnly || Boolean(ship.is_sanctioned)) && !hiddenKinds.has(kindOf(ship).id) && !hiddenSizes.has(sizeOf(ship).id),
    [sanctionedOnly, hiddenKinds, hiddenSizes],
  );
  const isActive = sanctionedOnly || hiddenKinds.size + hiddenSizes.size > 0;
  return useMemo(
    () => ({ hiddenKinds, hiddenSizes, sanctionedOnly, toggleSanctionedOnly, toggleKind, toggleSize, reset, isShown, isActive }),
    [hiddenKinds, hiddenSizes, sanctionedOnly, toggleSanctionedOnly, toggleKind, toggleSize, reset, isShown, isActive],
  );
}
