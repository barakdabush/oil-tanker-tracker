import { useEffect, useState } from "react";
import type { PortOverview } from "@/lib/types";

const REFRESH_MS = 60 * 1000;

export function usePortOverview(apiBase: string, portId: number | null) {
  const [result, setResult] = useState<{ portId: number; overview: PortOverview | null } | null>(null);

  useEffect(() => {
    if (portId == null) return;
    let cancelled = false;
    const load = async () => {
      let overview: PortOverview | null = null;
      try {
        const res = await fetch(`${apiBase}/api/ports/${portId}/overview`);
        if (res.ok) overview = await res.json();
      } catch {
        // shown as a load failure; the next tick retries
      }
      if (cancelled) return;
      // A failed refresh keeps what is already on screen
      setResult((prev) => ({ portId, overview: overview ?? (prev?.portId === portId ? prev.overview : null) }));
    };
    load();
    const id = setInterval(load, REFRESH_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, [apiBase, portId]);

  const current = result && result.portId === portId ? result : null;
  return { overview: current?.overview ?? null, failed: current != null && current.overview == null };
}
