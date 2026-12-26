"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getBarrelsMoved } from "@/lib/api";
import type { OilFlowResponse } from "@/lib/types";

const BarChart = dynamic(() => import("recharts").then((m) => m.BarChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const Legend = dynamic(() => import("recharts").then((m) => m.Legend), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

// Same colours as the port volume chart: loaded = blue, discharged = orange.
const LOADED_COLOR = "#338ced";
const DISCHARGED_COLOR = "#e76624";

function mbbl(n: number | null | undefined, digits = 1): string {
  if (n === null || n === undefined) return "–";
  return `${(n / 1e6).toFixed(digits)}M`;
}

function Panel({ children }: { children: React.ReactNode }) {
  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="barrels-moved-card">
      <div className="panel-header">
        <h3>🚢 Barrels Moved per Day</h3>
      </div>
      {children}
    </div>
  );
}

export default function BarrelsMovedCard() {
  const [data, setData] = useState<OilFlowResponse | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    getBarrelsMoved(30)
      .then(setData)
      .catch(() => setError(true));
  }, []);

  const series = useMemo(() => {
    const days = data?.current?.days ?? [];
    const first = days.findIndex((d) => d.ships_observed > 0); // skip days before any stored drafts
    return (first < 0 ? [] : days.slice(first)).map((d) => ({
        date: d.date,
        loads: d.loads_bbl / 1e6,
        discharges: d.discharges_bbl / 1e6,
        nLoads: d.loads,
        nDischarges: d.discharges,
      ships: d.ships_observed,
    }));
  }, [data]);

  if (error) {
    return (
      <Panel>
        <div style={{ padding: 24, color: "var(--text-muted)" }}>Estimate unavailable right now.</div>
      </Panel>
    );
  }
  if (!data) {
    return (
      <Panel>
        <div style={{ padding: 24, color: "var(--text-muted)" }}>Loading estimate…</div>
      </Panel>
    );
  }
  const c = data.current;
  if (!c) {
    return (
      <Panel>
        <div style={{ padding: 24, color: "var(--text-muted)" }}>
          The first estimate is computed a few minutes after the worker starts, then every 6 hours.
        </div>
      </Panel>
    );
  }

  return (
    <Panel>
      <div style={{ padding: "8px 16px 0" }}>
        {c.flow_bbl_d !== null ? (
          <>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "baseline", gap: 12 }}>
              <span data-testid="barrels-moved-total" style={{ fontSize: 36, fontWeight: 700, color: "var(--text-primary)" }}>
                {mbbl(c.flow_bbl_d)} bbl/day
              </span>
              <span style={{ fontSize: 15, color: "var(--text-secondary)" }}>
                range {mbbl(c.flow_low_bbl_d)} – {mbbl(c.flow_high_bbl_d)}
              </span>
            </div>
            <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.5 }}>
              Loaded onto the tankers we track, averaged over {c.window_start} to {c.window_end} ({c.window_days}{" "}
              days). A barrel spends about {c.days_aboard?.toFixed(0)} days aboard, measured on{" "}
              {c.well_observed_ships.toLocaleString()} tankers we hear on most days; {mbbl(c.stock_bbl, 0)} bbl on
              water ÷ {c.days_aboard?.toFixed(0)} days = {mbbl(c.flow_bbl_d)} bbl/day.
              {c.weighting === "by_band" && (
                <>
                  {" "}
                  Crude carriers (Aframax and larger) and product tankers are timed separately and weighted by their
                  share of the oil on water
                  {Object.values(c.bands).some((b) => b?.turnover_source === "pooled") &&
                    " (one size band has too few ships yet and borrows the combined rate)"}
                  .
                </>
              )}
            </p>
          </>
        ) : !c.stock_as_of ? (
          <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.5 }}>
            The global number is withheld: there is no oil-on-water estimate from the last 6 hours to scale it by.
          </p>
        ) : (
          <p style={{ margin: "6px 0 0", fontSize: 13, color: "var(--text-secondary)", lineHeight: 1.5 }}>
            Not enough tankers heard on most days yet to measure how long a barrel stays aboard (
            {c.well_observed_ships} so far). The global number appears once there are enough; worldwide AIS coverage
            adds more every day.
          </p>
        )}
        <p style={{ margin: "4px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
          Measured directly: {mbbl(c.observed_loads_bbl_d)} bbl/day loaded and {mbbl(c.observed_discharges_bbl_d)}{" "}
          discharged ({c.observed_loads.toLocaleString()} loads, {c.observed_discharges.toLocaleString()} discharges
          seen as draft jumps). That is a floor: it counts only ships we heard before and after.
        </p>
        {data.calculation_changed_at && (
          <p data-testid="barrels-moved-changed" style={{ margin: "4px 0 0", fontSize: 12, color: "var(--text-muted)", lineHeight: 1.5 }}>
            Since {new Date(data.calculation_changed_at).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })} we
            work out cargo in a new way, so the numbers on this card differ from the ones shown before. All days in the chart
            use the new way.
          </p>
        )}
      </div>

      <div style={{ padding: "12px 16px 16px" }}>
        <div style={{ width: "100%", height: 240 }}>
          <ResponsiveContainer>
            <BarChart data={series} margin={{ top: 8, right: 16, bottom: 0, left: 0 }} barGap={2}>
              <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
              <XAxis
                dataKey="date"
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                tickFormatter={(d: string) => d.slice(5)}
                minTickGap={16}
                stroke="rgba(148,163,184,0.3)"
              />
              <YAxis
                tickFormatter={(v: number) => `${v.toFixed(0)}M`}
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                stroke="rgba(148,163,184,0.3)"
                width={44}
              />
              <RechartsTooltip
                cursor={{ fill: "rgba(148,163,184,0.08)" }}
                contentStyle={{ background: "var(--bg-card)", border: "1px solid var(--border)", fontSize: 12 }}
                itemStyle={{ color: "var(--text-primary)" }}
                formatter={(value, name, item) => {
                  const p = (item as { payload?: (typeof series)[number] }).payload;
                  const n = name === "Loaded" ? p?.nLoads : p?.nDischarges;
                  return [`${Number(value).toFixed(1)}M bbl (${n ?? 0} ships)`, String(name)];
                }}
                labelFormatter={(d, payload) => {
                  const p = (payload?.[0] as { payload?: (typeof series)[number] } | undefined)?.payload;
                  return `${String(d)} · ${p?.ships ?? 0} tankers with a draft`;
                }}
              />
              <Legend wrapperStyle={{ fontSize: 12, color: "var(--text-secondary)" }} />
              <Bar dataKey="loads" name="Loaded" fill={LOADED_COLOR} radius={[4, 4, 0, 0]} isAnimationActive={false} />
              <Bar
                dataKey="discharges"
                name="Discharged"
                fill={DISCHARGED_COLOR}
                radius={[4, 4, 0, 0]}
                isAnimationActive={false}
              />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>
          Observed draft jumps per day (ships heard within 3 days before the jump). Stored drafts are usable from{" "}
          {c.drafts_reliable_since}; before Dec 20 our AIS covered mainly chokepoints and terminals, so earlier days see
          fewer ships.
        </div>
      </div>
    </Panel>
  );
}
