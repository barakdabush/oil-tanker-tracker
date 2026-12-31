"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { getApiUrl } from "@/lib/config";

const LineChart = dynamic(() => import("recharts").then((m) => m.LineChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const Tooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const SERIES_COLOR = "#338ced"; // the app's validated first series slot
const axisTick = { fill: "var(--text-muted)", fontSize: 11 };
const axisStroke = "rgba(148,163,184,0.3)";
const OIL_TYPES = { "BZ=F": "Brent", "CL=F": "WTI" } as const;
type OilSymbol = keyof typeof OIL_TYPES;

interface FuturesContract {
  contract: string;
  label: string;
  months_out: number;
  price_usd: number;
}

interface FuturesCurve {
  symbol: string;
  as_of_date: string;
  structure: string;
  m1_m12_spread_usd: number | null;
  m1_m12_spread_pct: number | null;
  points: FuturesContract[];
}

/** The curve in words, with the trade term explained. Null when there are too few prices for a curve. */
function describeCurve(curve: FuturesCurve): { conclusion: string; term: string } | null {
  const [first, last] = [curve.points[0], curve.points[curve.points.length - 1]];
  const { m1_m12_spread_usd: difference, m1_m12_spread_pct: percent } = curve;
  if (curve.points.length < 2 || difference == null || percent == null) return null;
  if (curve.structure === "Flat") {
    return { conclusion: `Oil for ${last.label} costs about the same as oil for ${first.label}`, term: "The curve is flat." };
  }
  const cheaperLater = difference < 0;
  return {
    conclusion: `Oil for ${last.label} costs $${Math.abs(difference).toFixed(2)} ${cheaperLater ? "less" : "more"} than oil for ${first.label} (${cheaperLater ? "−" : "+"}${Math.abs(percent).toFixed(1)}%)`,
    term: cheaperLater
      ? `Traders call this ${curve.structure.toLowerCase()}: buyers pay extra to have oil soon.`
      : `Traders call this ${curve.structure.toLowerCase()}: oil now is cheaper than oil later, so storing it can pay.`,
  };
}

function CurveChart({ points }: { points: FuturesContract[] }) {
  return (
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={points} margin={{ top: 16, right: 24, left: 0, bottom: 4 }}>
        <CartesianGrid stroke={axisStroke} strokeDasharray="3 3" vertical={false} />
        <XAxis
          type="number"
          dataKey="months_out"
          domain={["dataMin", "dataMax"]}
          ticks={points.map((point) => point.months_out)}
          tickFormatter={(month: number) => points.find((point) => point.months_out === month)?.label ?? ""}
          interval="preserveStartEnd"
          tick={axisTick}
          stroke={axisStroke}
        />
        <YAxis
          domain={[(lowest: number) => Math.floor(lowest - 1), (highest: number) => Math.ceil(highest + 1)]}
          tickFormatter={(price: number) => `$${price}`}
          tick={axisTick}
          stroke={axisStroke}
          width={44}
        />
        <ReferenceLine
          y={points[0].price_usd}
          stroke="var(--text-muted)"
          strokeDasharray="6 4"
          label={{ value: "First delivery", position: "insideTopRight", fill: "var(--text-muted)", fontSize: 11 }}
        />
        <Tooltip
          contentStyle={{ background: "var(--bg-card)", border: "1px solid var(--border)", fontSize: 12 }}
          labelFormatter={(month) => `Delivery ${points.find((point) => point.months_out === month)?.label ?? ""}`}
          formatter={(price) => [`$${Number(price).toFixed(2)} a barrel`, "Price"]}
        />
        <Line
          dataKey="price_usd"
          stroke={SERIES_COLOR}
          strokeWidth={2}
          dot={{ r: 4, fill: SERIES_COLOR, stroke: "var(--bg-card)", strokeWidth: 2 }}
          activeDot={{ r: 6 }}
          isAnimationActive={false}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}

/** What buyers pay today for oil that is delivered later. These are market prices, not our forecast. */
export default function FuturesCurveCard() {
  const [symbol, setSymbol] = useState<OilSymbol>("BZ=F");
  const [curve, setCurve] = useState<FuturesCurve | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setCurve(null);
    setFailed(false);
    fetch(`${getApiUrl()}/api/forecast/futures-curve?symbol=${encodeURIComponent(symbol)}`, { signal: controller.signal })
      .then((response) => (response.ok ? response.json() : Promise.reject(new Error(String(response.status)))))
      .then((loaded: FuturesCurve) => setCurve(loaded))
      .catch(() => {
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [symbol]);

  const description = curve && describeCurve(curve);

  return (
    <div className="panel animate-in" data-testid="futures-curve" style={{ marginBottom: 24 }}>
      <div className="panel-header" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 10 }}>
        <div>
          <h3 style={{ margin: 0 }}>🛢️ {OIL_TYPES[symbol]} futures curve</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
            What buyers pay today for oil that is delivered later. Market prices, not our forecast.
          </span>
        </div>
        <div style={{ display: "flex", border: "1px solid var(--border)", borderRadius: 8, overflow: "hidden" }}>
          {(Object.keys(OIL_TYPES) as OilSymbol[]).map((option) => (
            <button
              key={option}
              type="button"
              aria-pressed={symbol === option}
              onClick={() => setSymbol(option)}
              style={{
                padding: "6px 12px",
                border: "none",
                cursor: "pointer",
                fontSize: 12,
                fontWeight: 600,
                background: symbol === option ? "rgba(6, 182, 212, 0.2)" : "transparent",
                color: symbol === option ? "var(--accent-cyan)" : "var(--text-muted)",
              }}
            >
              {OIL_TYPES[option]}
            </button>
          ))}
        </div>
      </div>
      <div style={{ padding: "12px 16px 14px" }}>
        {curve && description ? (
          <>
            <div style={{ fontSize: 15, fontWeight: 600, color: "var(--text-primary)" }}>{description.conclusion}</div>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>{description.term}</div>
            <div style={{ height: 200, marginTop: 8 }}>
              <CurveChart points={curve.points} />
            </div>
            <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
              Across: month of delivery. Up: dollars a barrel. Source: Yahoo Finance, loaded {curve.as_of_date} UTC.
            </div>
          </>
        ) : (
          <div style={{ fontSize: 13, color: "var(--text-muted)" }}>
            {failed || curve ? "The futures prices are not available right now." : "Loading the futures prices…"}
          </div>
        )}
      </div>
    </div>
  );
}
