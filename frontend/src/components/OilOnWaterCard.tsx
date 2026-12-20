"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getOilOnWater } from "@/lib/api";
import type { OilOnWaterBucket, OilOnWaterResponse } from "@/lib/types";

const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Area = dynamic(() => import("recharts").then((m) => m.Area), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const SERIES_COLOR = "#338ced"; // validated slot 1 on the dark surface

const GROUP_LABELS: Record<string, string> = {
  underway: "Underway (heard live)",
  port_or_anchor: "At port or anchor (heard live)",
  floating_storage: "Floating storage / STS (heard live)",
  out_of_range: "Out of AIS range (carried forward)",
  dark: "Dark (carried forward)",
};
const BASIS_LABELS: Record<string, string> = {
  vessel_history: "Draft vs. the ship's own empty/full drafts",
  class_drafts: "Draft vs. typical drafts for its size",
  full_load: "Known laden, no draft: assumed full",
  ambiguous_draft: "Draft in the ambiguous middle",
  prior: "No draft: laden share of similar ships",
  ballast: "In ballast (counted as empty)",
};

function mbbl(n: number): string {
  if (n >= 1e9) return `${(n / 1e9).toFixed(2)}B`;
  return `${Math.round(n / 1e6).toLocaleString()}M`;
}

function BucketTable({
  title,
  buckets,
  labels,
  total,
}: {
  title: string;
  buckets: Record<string, OilOnWaterBucket>;
  labels: Record<string, string>;
  total: number;
}) {
  const rows = Object.entries(buckets).sort((a, b) => b[1].bbl - a[1].bbl || b[1].ships - a[1].ships);
  return (
    <div style={{ overflowX: "auto" }}>
      <table className="data-table" aria-label={title}>
        <thead>
          <tr>
            <th>{title}</th>
            <th style={{ textAlign: "right" }}>Ships</th>
            <th style={{ textAlign: "right" }}>Barrels</th>
            <th style={{ textAlign: "right" }}>Share</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(([key, b]) => (
            <tr key={key}>
              <td>{labels[key] ?? key.replace(/_/g, " ")}</td>
              <td style={{ textAlign: "right" }}>{b.ships.toLocaleString()}</td>
              <td style={{ textAlign: "right" }}>{mbbl(b.bbl)}</td>
              <td style={{ textAlign: "right" }}>{total > 0 ? `${Math.round((100 * b.bbl) / total)}%` : "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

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
            {mbbl(c.total_bbl)} bbl
          </span>
          <span style={{ fontSize: 15, color: "var(--text-secondary)" }}>
            range {mbbl(c.low_bbl)} – {mbbl(c.high_bbl)}
          </span>
        </div>
        <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.5 }}>
          Aboard {c.ships_counted.toLocaleString()} tracked tankers: {c.ships_live.toLocaleString()} heard in the last
          6 h ({liveShare}%), {c.ships_carried.toLocaleString()} carried forward while silent. Not included:{" "}
          {c.ships_expired.toLocaleString()} tankers unheard for 30+ days
          {c.untracked_extrapolated_bbl > 0 && (
            <> (if they look like tracked ships of their size: about {mbbl(c.untracked_extrapolated_bbl)} more)</>
          )}
          .
        </p>
        <p style={{ margin: "4px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
          Range = per-ship error (±{mbbl(2 * c.random_sigma_bbl)}, mostly cancels) plus systematic error (±
          {mbbl(c.systematic_bbl)}: silent ships may have loaded or discharged; laden share assumed for ships without a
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
                  tickFormatter={(t: number) =>
                    new Date(t).toLocaleDateString(undefined, { month: "short", day: "numeric" })
                  }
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
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(320px, 1fr))",
          gap: 16,
          padding: "0 16px 16px",
        }}
      >
        <BucketTable title="Where the oil is" buckets={c.by_group} labels={GROUP_LABELS} total={c.total_bbl} />
        <BucketTable title="What the estimate rests on" buckets={c.by_basis} labels={BASIS_LABELS} total={c.total_bbl} />
      </div>
    </div>
  );
}
