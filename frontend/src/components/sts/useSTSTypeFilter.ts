import { useCallback, useEffect, useState } from "react";
import type { STSEvent, STSType } from "@/lib/types";
import { STS_TYPES, typeOf } from "./stsTypes";

// Hidden types are stored, so a type added later is shown until someone hides it
const STORAGE_KEY = "sts-hidden-types";
const HIDDEN_BY_DEFAULT: STSType[] = ["fuel_supply", "gas"];

function readHidden(): STSType[] {
  try {
    const saved: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "null");
    if (Array.isArray(saved)) return STS_TYPES.map((type) => type.id).filter((id) => saved.includes(id));
  } catch {
    // Storage blocked or damaged: use the default
  }
  return HIDDEN_BY_DEFAULT;
}

export interface STSTypeFilter {
  hidden: STSType[];
  toggle: (type: STSType) => void;
  isShown: (event: STSEvent) => boolean;
}

/** Which STS types to show, remembered in this browser and shared by the map and the alerts. */
export function useSTSTypeFilter(): STSTypeFilter {
  const [hidden, setHidden] = useState(HIDDEN_BY_DEFAULT);

  // After the first render, because the server has no saved choice to render
  useEffect(() => setHidden(readHidden()), []);

  const toggle = useCallback(
    (type: STSType) => {
      const next = hidden.includes(type) ? hidden.filter((id) => id !== type) : [...hidden, type];
      setHidden(next);
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      } catch {
        // Storage blocked: the choice lasts until the page closes
      }
    },
    [hidden],
  );
  const isShown = useCallback((event: STSEvent) => !hidden.includes(typeOf(event)), [hidden]);
  return { hidden, toggle, isShown };
}
