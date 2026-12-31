import { formatBarrelsShort } from "@/lib/barrels";

export interface OilAtSea {
  /** Null: there is no estimate yet, or it has no split by what the ships do. */
  oil_on_water_as_of: string | null;
  oil_on_water_mbbl: number | null;
  floating_storage_vessels: number | null;
  floating_storage_mbbl: number | null;
  in_transit_laden_vessels: number | null;
  in_transit_laden_mbbl: number | null;
  silent_vessels: number | null;
  silent_mbbl: number | null;
}

const formatMbbl = (mbbl: number) => formatBarrelsShort(mbbl * 1e6);

/** Under the oil at sea tiles: what they are a part of, how old they are, and that the method changed. */
export default function OilAtSeaNote({ oil }: { oil: OilAtSea }) {
  const { oil_on_water_as_of: asOf, oil_on_water_mbbl: total, silent_mbbl: silent, silent_vessels: silentShips } = oil;
  return (
    <p data-testid="oil-at-sea-note" style={{ margin: "-8px 0 18px", fontSize: 11.5, color: "var(--text-muted)", lineHeight: 1.5 }}>
      {asOf == null || total == null ? (
        "Oil on loaded tankers: no estimate yet."
      ) : (
        <>
          Floating storage and sailing tankers are parts of the {formatMbbl(total)} bbl of oil on the tankers we track, as of{" "}
          {new Date(asOf).toUTCString().slice(5, 22)} UTC.{" "}
          {silent != null && silentShips != null
            ? `Another ${formatMbbl(silent)} bbl is on ${silentShips.toLocaleString()} silent tankers: we do not know if they sail.`
            : "This estimate does not say yet how much is in each part."}
        </>
      )}{" "}
      New method since late December 2026: cargo follows how deep a ship sits, as in &quot;Oil on Water&quot; on the Dashboard. So these
      numbers differ from before.
    </p>
  );
}
