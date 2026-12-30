"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getOilOnWater } from "@/lib/api";
import { formatBarrelsShort } from "@/lib/barrels";
import type { OilOnWaterResponse } from "@/lib/types";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Area = dynamic(() => import("recharts").then((m) => m.Area), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const SERIES_COLOR = "#338ced"; // validated slot 1 on the dark surface

/** Short histories (a few days) get times on the axis, so ticks don't all read the same date. */
function formatTick(t: number, spanMs: number): string {
  const d = new Date(t);
  if (spanMs < 4 * 86_400_000) {
    return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  }
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Small amounts need a decimal, or they would read as 0M. */
const mbblStep = (n: number) => (n < 10e6 ? `${(n / 1e6).toFixed(1)}M` : formatBarrelsShort(n));

export default function OilOnWaterCard() {
  const [data, setData] = useState<OilOnWaterResponse | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    getOilOnWater(30)
      .then(setData)
      .catch(() => setError(true));
  }, []);

  const series = useMemo(
    () =>
      (data?.history ?? []).map((p) => ({
        t: new Date(p.time).getTime(),
        total: p.total_bbl / 1e6,
        band: [p.low_bbl / 1e6, p.high_bbl / 1e6] as [number, number],
      })),
    [data]
  );
  const spanMs = series.length >= 2 ? series[series.length - 1].t - series[0].t : 0;

  if (error) {
    return (
      <div className="panel animate-in" style={{ marginBottom: 24 }}>
        <div className="panel-header">
          <h3>🛢️ Oil on Water</h3>
        </div>
        <div style={{ padding: 24, color: "var(--text-muted)" }}>Estimate unavailable right now.</div>
      </div>
    );
  }
  if (!data) {
    return (
      <div className="panel animate-in" style={{ marginBottom: 24 }}>
        <div className="panel-header">
          <h3>🛢️ Oil on Water</h3>
        </div>
        <div style={{ padding: 24, color: "var(--text-muted)" }}>Loading estimate…</div>
      </div>
    );
  }

  const c = data.current;
  const step = data.counted_once_since;
  const changed = data.calculation_changed_at;
  const liveShare = c.ships_counted > 0 ? Math.round((100 * c.ships_live) / c.ships_counted) : 0;

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="oil-on-water-card">
      <div className="panel-header">
        <h3>🛢️ Oil on Water</h3>
        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
          Own AIS estimate · as of {new Date(data.as_of).toUTCString().slice(5, 22)} UTC
        </span>
      </div>

      <div style={{ padding: "8px 16px 0" }}>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: 12 }}>
          <span data-testid="oil-on-water-total" style={{ fontSize: 36, fontWeight: 700, color: "var(--text-primary)" }}>
            {formatBarrelsShort(c.total_bbl)} bbl
          </span>
          <span style={{ fontSize: 15, color: "var(--text-secondary)" }}>
            range {formatBarrelsShort(c.low_bbl)} – {formatBarrelsShort(c.high_bbl)}
          </span>
        </div>
        <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.5 }}>
          Aboard {c.ships_counted.toLocaleString()} tracked tankers: {c.ships_live.toLocaleString()} heard in the last
          6 h ({liveShare}%), {c.ships_carried.toLocaleString()} carried forward while silent. Not included:{" "}
          {c.ships_expired.toLocaleString()} tankers unheard for 30+ days
          {c.untracked_extrapolated_bbl > 0 && (
            <> (if they look like tracked ships of their size: about {formatBarrelsShort(c.untracked_extrapolated_bbl)} more)</>
          )}
          .
        </p>
        <p style={{ margin: "4px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
          Range = per-ship error (±{formatBarrelsShort(2 * c.random_sigma_bbl)}, mostly cancels) plus systematic error (±
          {formatBarrelsShort(c.systematic_bbl)}: silent ships may have loaded or discharged; laden share assumed for ships without a
          draft).
        </p>
      </div>

      <div style={{ padding: "12px 16px" }}>
        {series.length >= 2 ? (
          <div style={{ width: "100%", height: 220 }}>
            <ResponsiveContainer>
              <ComposedChart data={series} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
                <XAxis
                  dataKey="t"
                  type="number"
                  scale="time"
                  domain={["dataMin", "dataMax"]}
                  tickFormatter={(t: number) => formatTick(t, spanMs)}
                  minTickGap={32}
                  tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                  stroke="rgba(148,163,184,0.3)"
                />
                <YAxis
                  tickFormatter={(v: number) => `${Math.round(v)}M`}
                  tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                  stroke="rgba(148,163,184,0.3)"
                  width={52}
                />
                <RechartsTooltip
                  contentStyle={{ background: "var(--bg-card)", border: "1px solid var(--border)", fontSize: 12 }}
                  labelFormatter={(t) => new Date(Number(t)).toUTCString().slice(5, 22) + " UTC"}
                  formatter={(value, name) =>
                    Array.isArray(value)
                      ? [`${Math.round(Number(value[0]))}M – ${Math.round(Number(value[1]))}M bbl`, "Range"]
                      : [`${Math.round(Number(value))}M bbl`, String(name)]
                  }
                />
                {step && (
                  <ReferenceLine x={new Date(step.time).getTime()} stroke="var(--text-muted)" strokeDasharray="4 4" />
                )}
                {changed && (
                  <ReferenceLine x={new Date(changed).getTime()} stroke="var(--text-secondary)" strokeDasharray="2 3" />
                )}
                <Area
                  dataKey="band"
                  name="Range"
                  stroke="none"
                  fill={SERIES_COLOR}
                  fillOpacity={0.18}
                  isAnimationActive={false}
                />
                <Line
                  dataKey="total"
                  name="Oil on water"
                  stroke={SERIES_COLOR}
                  strokeWidth={2}
                  dot={false}
                  isAnimationActive={false}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        ) : (
          <div style={{ padding: "12px 0", fontSize: 13, color: "var(--text-muted)" }}>
            History builds up with a new estimate every 30 minutes.
          </div>
        )}
        {step && (
          <p data-testid="oil-on-water-step" style={{ margin: "8px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
            Dashed line, {new Date(step.time).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}: from
            here a ship that changed its MMSI counts once. Earlier points counted {step.ships.toLocaleString()} old records too,
            about {mbblStep(step.bbl)} bbl.
          </p>
        )}
        {changed && (
          <p data-testid="oil-on-water-changed" style={{ margin: "8px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
            Dotted line, {new Date(changed).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })}: from here
            we work out the cargo of a loaded ship in a new way, from how deep it sits compared with its own full draft. A
            jump at this line comes from the new calculation, not from the oil market.
          </p>
        )}
      </div>
    </div>
  );
}
