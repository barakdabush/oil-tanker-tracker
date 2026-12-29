/** One part of the oil on water. Null means unknown, which is not zero. */
export default function OilAtSeaTile({ title, color, mbbl, ships, shipsText }: {
  title: string;
  color: string;
  mbbl: number | null | undefined;
  ships: number | null | undefined;
  shipsText: string;
}) {
  const isKnown = mbbl != null && ships != null;
  return (
    <div
      data-testid="oil-at-sea-tile"
      style={{ padding: "14px 16px", borderRadius: 10, background: "rgba(15, 23, 42, 0.45)", border: "1px solid var(--border)" }}
    >
      <div style={{ fontSize: 11, fontWeight: 700, textTransform: "uppercase", color: "var(--text-muted)" }}>{title}</div>
      <div style={{ fontSize: 22, fontWeight: 800, marginTop: 4, color: isKnown ? color : "var(--text-muted)", fontVariantNumeric: "tabular-nums" }}>
        {isKnown ? (
          <>
            {mbbl.toFixed(1)} <span style={{ fontSize: 12, fontWeight: 600, color: "var(--text-muted)" }}>M bbl</span>
          </>
        ) : (
          "Unknown"
        )}
      </div>
      <div style={{ fontSize: 11.5, marginTop: 4, color: "var(--text-muted)" }}>
        {isKnown && <strong>{ships.toLocaleString()} </strong>}
        {shipsText}
      </div>
    </div>
  );
}
