import type { DwtSource } from "@/lib/types";

const SOURCE_LABEL: Record<DwtSource, string> = {
  registry: "ship register",
  us_fleet_list: "US fleet list",
  hormuz_now: "hormuz.now",
  gross_tonnage: "est. from tonnage",
  sister_ships: "est. from same-size ships",
};

/** A ship's deadweight with its source, or "Unknown" when no source gives one. */
export function DeadweightValue({ dwt, source }: { dwt: number | null; source?: DwtSource | null }) {
  if (!dwt || !source) return <span data-testid="deadweight">Unknown</span>;
  const tonnes = dwt >= 10_000 ? `${Math.round(dwt / 1000)}K t` : `${(dwt / 1000).toFixed(1)}K t`;
  return (
    <span data-testid="deadweight">
      {(source === "gross_tonnage" || source === "sister_ships") && "≈ "}
      {tonnes}
      <span style={{ color: "var(--text-muted)", fontWeight: 500, fontSize: 11 }}> · {SOURCE_LABEL[source]}</span>
    </span>
  );
}
