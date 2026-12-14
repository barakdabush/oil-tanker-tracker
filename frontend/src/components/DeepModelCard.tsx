"use client";

import React, { useEffect, useState } from "react";
import { getApiUrl } from "@/lib/config";
import type { DeepModelForecast } from "@/lib/types";

interface DeepModelCardProps {
  deepModel?: DeepModelForecast | null;
  compact?: boolean;
}

interface FuturesCurvePoint {
  contract: string;
  label: string;
  months_out: number;
  price_usd: number;
}

interface FuturesCurveResponse {
  symbol: string;
  as_of_date: string;
  structure: string;
  m1_price_usd: number | null;
  m6_price_usd: number | null;
  m12_price_usd: number | null;
  m1_m6_spread_usd: number | null;
  m1_m6_spread_pct: number | null;
  m1_m12_spread_usd: number | null;
  m1_m12_spread_pct: number | null;
  points: FuturesCurvePoint[];
}

interface ScorecardHorizon {
  n_scored: number;
  band70_coverage_pct: number;
  band90_coverage_pct: number;
  direction_hit_pct: number | null;
  high_conviction_hit_pct: number | null;
  mae_pct: number;
}

interface ScorecardRow {
  as_of_date: string;
  target_date: string | null;
  horizon: string;
  spot_price_usd: number;
  predicted_price_usd: number;
  predicted_return_pct: number;
  actual_price_usd: number | null;
  actual_return_pct: number | null;
  band70_low_usd: number;
  band70_high_usd: number;
  direction: string;
  conviction: string;
  hit_direction: boolean | null;
  in_band70: boolean | null;
  abs_err_pct: number | null;
}

interface ScorecardResponse {
  symbol: string;
  window_days: number;
  total_scored: number;
  total_pending: number;
  horizons: Record<string, ScorecardHorizon>;
  recent: ScorecardRow[];
}

const HORIZON_ORDER = ["1d", "3d", "5d", "7d", "10d"];

// Verified 11-year purged walk-forward benchmark (2016–2026, 5 energy futures pooled; v3_sota)
const LEADERBOARD_ROWS = [
  { model: "Deep Ensemble (HAR-TFT + HAR-TCN)", crps5d: "0.5052", winsVsHar: "9 / 11", dmP: "0.008", cov70: "69.2%", ic10d: "+0.108", winner: true },
  { model: "HAR Volatility Benchmark", crps5d: "0.5098", winsVsHar: "—", dmP: "—", cov70: "71.5%", ic10d: "-0.060", winner: false },
  { model: "LightGBM (Raw OHLCV)", crps5d: "0.5146", winsVsHar: "3 / 11", dmP: "<0.001", cov70: "65.7%", ic10d: "-0.042", winner: false },
  { model: "Random Walk (Unconditional)", crps5d: "0.5173", winsVsHar: "0 / 11", dmP: "<0.001", cov70: "70.4%", ic10d: "-0.060", winner: false },
  { model: "Amazon Chronos-2 (120M Zero-Shot)", crps5d: "0.5341*", winsVsHar: "0 / 11", dmP: "<0.001", cov70: "67.2%", ic10d: "+0.012", winner: false },
];

export default function DeepModelCard({ deepModel, compact = false }: DeepModelCardProps) {
  const [selected, setSelected] = useState<string>("5d");
  const [curve, setCurve] = useState<FuturesCurveResponse | null>(null);
  const [scorecard, setScorecard] = useState<ScorecardResponse | null>(null);
  const [openDrawer, setOpenDrawer] = useState<"none" | "recent" | "leaderboard">("none");

  const sym = deepModel?.symbol;

  useEffect(() => {
    setCurve(null);
    setScorecard(null);
    if (!sym) return;
    const API = getApiUrl();
    const ctrl = new AbortController();
    fetch(`${API}/api/forecast/futures-curve?symbol=${encodeURIComponent(sym)}`, { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: FuturesCurveResponse | null) => setCurve(d))
      .catch(() => {});
    fetch(`${API}/api/forecast/deep-scorecard?symbol=${encodeURIComponent(sym)}&days=90`, { signal: ctrl.signal })
      .then((r) => (r.ok ? r.json() : null))
      .then((d: ScorecardResponse | null) => setScorecard(d))
      .catch(() => {});
    return () => ctrl.abort();
  }, [sym]);

  if (!deepModel || !deepModel.horizons) return null;

  const available = HORIZON_ORDER.filter((k) => Boolean(deepModel.horizons[k]));
  const activeKey = deepModel.horizons[selected] ? selected : available[0];
  const h = activeKey ? deepModel.horizons[activeKey] : null;
  if (!h) return null;

  const isLowConv = h.conviction === "Low" || h.direction === "neutral";
  const dirColor = isLowConv ? "#94a3b8" : h.direction === "bullish" ? "#34d399" : "#f87171";

  const convStyle =
    h.conviction === "High"
      ? { bg: "rgba(56, 189, 248, 0.16)", color: "#38bdf8", label: "High Conviction" }
      : h.conviction === "Medium"
        ? { bg: "rgba(250, 204, 21, 0.12)", color: "#facc15", label: "Moderate Signal" }
        : { bg: "rgba(148, 163, 184, 0.12)", color: "#94a3b8", label: "Range-Bound" };

  const lo90 = h.band90_low_usd;
  const hi90 = h.band90_high_usd;
  const span = Math.max(hi90 - lo90, 0.01);
  const pctPos = (v: number) => Math.max(0, Math.min(100, ((v - lo90) / span) * 100));
  const b70Left = pctPos(h.band70_low_usd);
  const b70Width = Math.max(2, pctPos(h.band70_high_usd) - b70Left);
  const spotPos = pctPos(deepModel.current_price_usd);
  const targetPos = pctPos(h.predicted_price_usd);

  const curveColor =
    curve && curve.structure.includes("Backwardation")
      ? "#34d399"
      : curve && curve.structure.includes("Contango")
        ? "#f87171"
        : "#94a3b8";

  const scH = scorecard?.horizons?.[activeKey] ?? null;
  const recentForH = (scorecard?.recent ?? []).filter((r) => r.horizon === activeKey).slice(0, 6);
  const keyCurvePts = (curve?.points ?? []).filter((p) => [1, 3, 6, 12].includes(p.months_out));

  return (
    <div
      data-testid="deep-model-card"
      style={{
        marginTop: compact ? 10 : 14,
        padding: compact ? "14px 16px" : "16px 18px",
        borderRadius: 14,
        background: "linear-gradient(145deg, rgba(15, 23, 42, 0.92), rgba(30, 41, 59, 0.7))",
        border: "1px solid rgba(56, 189, 248, 0.25)",
        boxShadow: "0 4px 20px rgba(2, 6, 23, 0.35)",
      }}
    >
      {/* Header */}
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8, marginBottom: 12 }}>
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span style={{ fontSize: 11.5, fontWeight: 700, letterSpacing: "0.04em", textTransform: "uppercase", color: "#38bdf8" }}>
            Deep Ensemble
          </span>
          <span
            style={{
              fontSize: 10.5,
              fontWeight: 600,
              padding: "2px 8px",
              borderRadius: 999,
              background: convStyle.bg,
              color: convStyle.color,
              border: `1px solid ${convStyle.color}44`,
            }}
          >
            {convStyle.label}
          </span>
          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
            Spot <strong style={{ color: "#e2e8f0" }}>${deepModel.current_price_usd.toFixed(2)}</strong> · {deepModel.n_models} models
          </span>
        </div>

        {/* Horizon Tabs */}
        <div style={{ display: "flex", gap: 4 }}>
          {available.map((key) => {
            const active = key === activeKey;
            return (
              <button
                key={key}
                type="button"
                onClick={() => setSelected(key)}
                style={{
                  fontSize: 11,
                  fontWeight: active ? 700 : 500,
                  padding: "3px 9px",
                  borderRadius: 7,
                  cursor: "pointer",
                  border: active ? "1px solid rgba(56, 189, 248, 0.65)" : "1px solid rgba(148, 163, 184, 0.2)",
                  background: active ? "rgba(56, 189, 248, 0.18)" : "rgba(2, 6, 23, 0.45)",
                  color: active ? "#e0f2fe" : "var(--text-muted)",
                }}
              >
                {key}
              </button>
            );
          })}
        </div>
      </div>

      {/* Main 3-Column Summary */}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(200px, 1fr))", gap: 14, alignItems: "center" }}>
        {/* Column 1: Signal (hides noisy directional call on Low Conviction) */}
        <div>
          <div style={{ fontSize: 10.5, color: "var(--text-muted)", marginBottom: 3 }}>
            {h.horizon} Outlook
          </div>
          {isLowConv ? (
            <>
              <div style={{ fontSize: 17, fontWeight: 700, color: "#e2e8f0" }}>
                No Directional Edge
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                Expected swing: <strong style={{ color: "#cbd5e1" }}>±{h.expected_vol_pct.toFixed(1)}%</strong>
              </div>
            </>
          ) : (
            <>
              <div style={{ display: "flex", alignItems: "baseline", gap: 6, flexWrap: "wrap" }}>
                <span style={{ fontSize: 21, fontWeight: 800, color: "#f8fafc" }}>
                  ${h.predicted_price_usd.toFixed(2)}
                </span>
                <span style={{ fontSize: 13, fontWeight: 700, color: dirColor }}>
                  ({h.predicted_return_pct >= 0 ? "+" : ""}
                  {h.predicted_return_pct.toFixed(2)}%)
                </span>
              </div>
              <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                Expected {h.horizon} vol: <strong style={{ color: "#cbd5e1" }}>±{h.expected_vol_pct.toFixed(1)}%</strong>
              </div>
            </>
          )}
        </div>

        {/* Column 2: Calibrated 70% & 90% Price Band */}
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)", marginBottom: 5 }}>
            <span>
              70% range: <strong style={{ color: "#f8fafc" }}>${h.band70_low_usd.toFixed(2)} – ${h.band70_high_usd.toFixed(2)}</strong>
            </span>
            <span style={{ fontSize: 10 }}>90%: ${lo90.toFixed(0)}–${hi90.toFixed(0)}</span>
          </div>
          <div style={{ position: "relative", height: 10, borderRadius: 6, background: "rgba(148, 163, 184, 0.16)", overflow: "hidden" }}>
            <div style={{ position: "absolute", top: 0, bottom: 0, left: `${b70Left}%`, width: `${b70Width}%`, background: "rgba(56, 189, 248, 0.38)", borderRadius: 4 }} />
            <div title={`Spot $${deepModel.current_price_usd.toFixed(2)}`} style={{ position: "absolute", top: 0, bottom: 0, left: `${spotPos}%`, width: 2, background: "#cbd5e1" }} />
            {!isLowConv && (
              <div
                title={`Target $${h.predicted_price_usd.toFixed(2)}`}
                style={{
                  position: "absolute",
                  top: 0,
                  left: `calc(${targetPos}% - 5px)`,
                  width: 10,
                  height: 10,
                  borderRadius: "50%",
                  background: dirColor,
                  border: "1.5px solid #0f172a",
                }}
              />
            )}
          </div>
        </div>

        {/* Column 3: Breakout Probabilities */}
        <div>
          <div style={{ display: "flex", justifyContent: "space-between", fontSize: 10.5, color: "var(--text-muted)", marginBottom: 5 }}>
            <span style={{ color: "#34d399" }}>Up {h.prob_up_pct.toFixed(0)}%</span>
            <span>Range {h.prob_range_pct.toFixed(0)}%</span>
            <span style={{ color: "#f87171" }}>Down {h.prob_down_pct.toFixed(0)}%</span>
          </div>
          <div style={{ display: "flex", height: 8, borderRadius: 6, overflow: "hidden", background: "rgba(148, 163, 184, 0.15)" }}>
            <div style={{ width: `${h.prob_up_pct}%`, background: "#34d399" }} />
            <div style={{ width: `${h.prob_range_pct}%`, background: "#64748b" }} />
            <div style={{ width: `${h.prob_down_pct}%`, background: "#f87171" }} />
          </div>
        </div>
      </div>

      {/* Live Futures Curve Strip (Compact) */}
      {curve && curve.points && curve.points.length >= 2 && (
        <div
          data-testid="futures-curve-strip"
          style={{
            marginTop: 11,
            paddingTop: 9,
            borderTop: "1px solid rgba(148, 163, 184, 0.14)",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
            fontSize: 11,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <span style={{ color: "var(--text-muted)", fontWeight: 600 }}>Physical Curve:</span>
            <span
              style={{
                fontWeight: 700,
                color: curveColor,
                padding: "1px 8px",
                borderRadius: 999,
                background: `${curveColor}1a`,
                border: `1px solid ${curveColor}44`,
                fontSize: 10.5,
              }}
            >
              {curve.structure}
            </span>
            {curve.m1_m12_spread_usd != null && curve.m1_m12_spread_pct != null && (
              <span style={{ color: "#e2e8f0" }}>
                12M Spread:{" "}
                <strong>
                  {curve.m1_m12_spread_usd >= 0 ? "+" : "-"}${Math.abs(curve.m1_m12_spread_usd).toFixed(2)}
                </strong>{" "}
                ({curve.m1_m12_spread_pct >= 0 ? "+" : ""}{curve.m1_m12_spread_pct.toFixed(1)}%)
              </span>
            )}
          </div>
          <div style={{ display: "flex", gap: 10, flexWrap: "wrap", color: "var(--text-muted)", fontSize: 10.5 }}>
            {(keyCurvePts.length >= 2 ? keyCurvePts : curve.points.slice(0, 4)).map((pt) => (
              <span key={pt.contract}>
                {pt.label}: <strong style={{ color: "#cbd5e1" }}>${pt.price_usd.toFixed(2)}</strong>
              </span>
            ))}
          </div>
        </div>
      )}

      {/* Footer: Live Track Record + 11-Year Leaderboard Toggle */}
      <div
        data-testid="deep-scorecard-strip"
        style={{
          marginTop: 9,
          paddingTop: 9,
          borderTop: "1px solid rgba(148, 163, 184, 0.14)",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 8,
          fontSize: 11,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", color: "var(--text-muted)" }}>
          {scH && scH.n_scored >= 5 ? (
            <>
              <span>
                Live {activeKey} 70% Band Hit:{" "}
                <strong style={{ color: "#38bdf8" }}>{scH.band70_coverage_pct.toFixed(0)}%</strong>
              </span>
              {scH.n_scored >= 10 && scH.direction_hit_pct != null && (
                <span>
                  Dir Hit: <strong style={{ color: "#34d399" }}>{scH.direction_hit_pct.toFixed(0)}%</strong>
                </span>
              )}
              <span>MAE {scH.mae_pct.toFixed(1)}% (n={scH.n_scored})</span>
            </>
          ) : (
            <span>
              Live {activeKey} scorecard: collecting samples ({scH?.n_scored ?? 0}/5)
            </span>
          )}
        </div>

        <div style={{ display: "flex", gap: 12 }}>
          {recentForH.length > 0 && (
            <button
              type="button"
              onClick={() => setOpenDrawer(openDrawer === "recent" ? "none" : "recent")}
              style={{ fontSize: 11, color: "#38bdf8", background: "transparent", border: "none", cursor: "pointer", fontWeight: 600 }}
            >
              {openDrawer === "recent" ? "Hide Live Calls ▲" : `Live Calls (${recentForH.length}) ▼`}
            </button>
          )}
          <button
            type="button"
            onClick={() => setOpenDrawer(openDrawer === "leaderboard" ? "none" : "leaderboard")}
            style={{ fontSize: 11, color: "#a78bfa", background: "transparent", border: "none", cursor: "pointer", fontWeight: 600 }}
          >
            {openDrawer === "leaderboard" ? "Hide Leaderboard ▲" : "11y Leaderboard ▼"}
          </button>
        </div>
      </div>

      {/* Drawer 1: Recent Live Calls */}
      {openDrawer === "recent" && recentForH.length > 0 && (
        <div style={{ marginTop: 8, overflowX: "auto" }}>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 10.5 }}>
            <thead>
              <tr style={{ color: "var(--text-muted)", textAlign: "left", borderBottom: "1px solid rgba(148,163,184,0.16)" }}>
                <th style={{ padding: "4px 6px" }}>Date</th>
                <th style={{ padding: "4px 6px" }}>Spot</th>
                <th style={{ padding: "4px 6px" }}>70% Range</th>
                <th style={{ padding: "4px 6px" }}>Actual</th>
                <th style={{ padding: "4px 6px" }}>Outcome</th>
              </tr>
            </thead>
            <tbody>
              {recentForH.map((row) => (
                <tr key={`${row.as_of_date}-${row.horizon}`} style={{ borderBottom: "1px solid rgba(148,163,184,0.08)" }}>
                  <td style={{ padding: "4px 6px", color: "#cbd5e1" }}>{row.as_of_date}</td>
                  <td style={{ padding: "4px 6px", color: "var(--text-muted)" }}>${row.spot_price_usd.toFixed(2)}</td>
                  <td style={{ padding: "4px 6px", color: "#e2e8f0" }}>
                    ${row.band70_low_usd.toFixed(1)} – ${row.band70_high_usd.toFixed(1)}
                  </td>
                  <td style={{ padding: "4px 6px", color: "#f8fafc", fontWeight: 600 }}>
                    {row.actual_price_usd != null ? `$${row.actual_price_usd.toFixed(2)}` : "—"}
                    {row.actual_return_pct != null ? ` (${row.actual_return_pct >= 0 ? "+" : ""}${row.actual_return_pct.toFixed(1)}%)` : ""}
                  </td>
                  <td style={{ padding: "4px 6px" }}>
                    <span style={{ color: row.in_band70 ? "#34d399" : "#f87171", fontWeight: 600 }}>
                      {row.in_band70 ? "✓ Inside 70%" : "Outside"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {/* Drawer 2: Verified 11-Year Out-of-Sample Leaderboard */}
      {openDrawer === "leaderboard" && (
        <div data-testid="deep-leaderboard-table" style={{ marginTop: 8, overflowX: "auto" }}>
          <div style={{ fontSize: 10.5, color: "var(--text-muted)", marginBottom: 6 }}>
            11-year out-of-sample test (2016–2026 across 5 energy futures). Lower forecast error and higher trend score are better.
          </div>
          <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 10.5 }}>
            <thead>
              <tr style={{ color: "var(--text-muted)", textAlign: "left", borderBottom: "1px solid rgba(148,163,184,0.16)" }}>
                <th style={{ padding: "4px 6px" }}>Model</th>
                <th style={{ padding: "4px 6px" }} title="Continuous Ranked Probability Score (CRPS) — lower is better">
                  5d Error ↓
                </th>
                <th style={{ padding: "4px 6px" }} title="Yearly folds beating HAR volatility benchmark">
                  Years Beating Baseline
                </th>
                <th style={{ padding: "4px 6px" }} title="Diebold-Mariano statistical significance p-value">
                  Significance (p)
                </th>
                <th style={{ padding: "4px 6px" }}>70% Band Hit</th>
                <th style={{ padding: "4px 6px" }} title="10-day Spearman Rank Information Coefficient — higher is better">
                  10d Trend Score ↑
                </th>
              </tr>
            </thead>
            <tbody>
              {LEADERBOARD_ROWS.map((r) => (
                <tr
                  key={r.model}
                  style={{
                    borderBottom: "1px solid rgba(148,163,184,0.08)",
                    background: r.winner ? "rgba(56, 189, 248, 0.08)" : "transparent",
                  }}
                >
                  <td style={{ padding: "5px 6px", color: r.winner ? "#38bdf8" : "#cbd5e1", fontWeight: r.winner ? 700 : 400 }}>
                    {r.winner ? "★ " : ""}{r.model}
                  </td>
                  <td style={{ padding: "5px 6px", color: r.winner ? "#f8fafc" : "var(--text-muted)", fontWeight: r.winner ? 700 : 400 }}>{r.crps5d}</td>
                  <td style={{ padding: "5px 6px", color: r.winner ? "#34d399" : "var(--text-muted)" }}>{r.winsVsHar}</td>
                  <td style={{ padding: "5px 6px", color: r.winner ? "#34d399" : "var(--text-muted)" }}>{r.dmP}</td>
                  <td style={{ padding: "5px 6px", color: "#cbd5e1" }}>{r.cov70}</td>
                  <td style={{ padding: "5px 6px", color: r.winner ? "#34d399" : "var(--text-muted)", fontWeight: r.winner ? 700 : 400 }}>{r.ic10d}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 4 }}>
            *Chronos-2 evaluated on stride-10 subsample (n=1,370; HAR=0.5177 on identical dates).
          </div>
        </div>
      )}
    </div>
  );
}
