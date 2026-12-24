import type { Vessel } from "@/lib/types";

const formatTonnes = (tonnes: number) =>
  tonnes >= 1000 ? `${Math.round(tonnes / 1000).toLocaleString()}K` : `${Math.round(tonnes)}`;

/** Estimated oil on board: the weight, and a bar showing how full the ship is. */
export function CargoWeightCell({ vessel }: { vessel: Vessel }) {
  const { cargo_tonnes: tonnes, cargo_tonnes_low: low, cargo_tonnes_high: high, cargo_fill: fill } = vessel;
  if (tonnes == null) return null;
  const range = low != null && high != null && tonnes > 0 ? `${formatTonnes(low)}–${formatTonnes(high)} t` : undefined;

  return (
    <div data-testid="cargo-weight" title={range && `Estimate from draft and ship size, likely ${range}`}>
      <div style={{ color: "var(--text-muted)", fontSize: 11 }}>Cargo (est.)</div>
      <div style={{ fontWeight: 600 }}>{tonnes > 0 ? `≈ ${formatTonnes(tonnes)} t` : "Empty"}</div>
      <div style={{ height: 4, marginTop: 3, borderRadius: 2, background: "rgba(148, 163, 184, 0.25)", overflow: "hidden" }}>
        <div
          style={{
            width: `${Math.round((fill ?? 0) * 100)}%`,
            height: "100%",
            background: "#34d399",
            transition: "width 0.3s ease",
          }}
        />
      </div>
    </div>
  );
}
