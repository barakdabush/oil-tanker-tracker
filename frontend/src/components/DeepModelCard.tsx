"use client";

import React, { useState } from "react";
import type { DeepModelForecast } from "@/lib/types";

interface DeepModelCardProps {
  deepModel?: DeepModelForecast | null;
  compact?: boolean;
}

const HORIZON_ORDER = ["1d", "3d", "5d", "7d", "10d"];

export default function DeepModelCard({ deepModel, compact = false }: DeepModelCardProps) {
  const [selected, setSelected] = useState<string>("5d");

  if (!deepModel || !deepModel.horizons) return null;

  const available = HORIZON_ORDER.filter((k) => Boolean(deepModel.horizons[k]));
  const activeKey = deepModel.horizons[selected] ? selected : available[0];
  const h = activeKey ? deepModel.horizons[activeKey] : null;
  if (!h) return null;

  const dirColor =
    h.direction === "bullish"
      ? "#34d399"
      : h.direction === "bearish"
        ? "#f87171"
        : "#94a3b8";

  const convBg =
    h.conviction === "High"
      ? "rgba(56, 189, 248, 0.16)"
      : h.conviction === "Medium"
        ? "rgba(250, 204, 21, 0.12)"
        : "rgba(148, 163, 184, 0.12)";
  const convColor =
    h.conviction === "High"
      ? "#38bdf8"
      : h.conviction === "Medium"
        ? "#facc15"
        : "#94a3b8";

  // Position helpers along [band90_low_usd, band90_high_usd]
  const lo90 = h.band90_low_usd;
  const hi90 = h.band90_high_usd;
  const span = Math.max(hi90 - lo90, 0.01);
  const pctPos = (v: number) => Math.max(0, Math.min(100, ((v - lo90) / span) * 100));
  const b70Left = pctPos(h.band70_low_usd);
  const b70Width = Math.max(2, pctPos(h.band70_high_usd) - b70Left);
  const spotPos = pctPos(deepModel.current_price_usd);
  const targetPos = pctPos(h.predicted_price_usd);

  return (
    <div
      data-testid="deep-model-card"
      style={{
        marginTop: compact ? 10 : 14,
        padding: compact ? "12px 14px" : "14px 16px",
        borderRadius: 12,
        background: "linear-gradient(135deg, rgba(15, 23, 42, 0.85), rgba(30, 41, 59, 0.65))",
        border: "1px solid rgba(56, 189, 248, 0.24)",
      }}
    >
      {/* Header row */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 8,
          marginBottom: 10,
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <span
            style={{
              fontSize: 11,
              fontWeight: 700,
              textTransform: "uppercase",
              letterSpacing: "0.05em",
              color: "#38bdf8",
            }}
          >
            Deep Ensemble ({deepModel.model_name})
          </span>
          <span
            style={{
              fontSize: 10,
              fontWeight: 600,
              padding: "2px 7px",
              borderRadius: 999,
              background: convBg,
              color: convColor,
              border: `1px solid ${convColor}44`,
            }}
          >
            {h.conviction} Conviction
          </span>
          <span style={{ fontSize: 10.5, color: "var(--text-muted)" }}>
            {deepModel.n_models} models · as of {deepModel.as_of_date}
          </span>
        </div>

        {/* Horizon tabs */}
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
                  padding: "3px 8px",
                  borderRadius: 6,
                  cursor: "pointer",
                  border: active
                    ? "1px solid rgba(56, 189, 248, 0.6)"
                    : "1px solid rgba(148, 163, 184, 0.2)",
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

      {/* Main metrics grid */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fit, minmax(190px, 1fr))",
          gap: 12,
          alignItems: "center",
        }}
      >
        {/* Spot -> Target */}
        <div>
          <div style={{ fontSize: 10.5, color: "var(--text-muted)", marginBottom: 2 }}>
            {deepModel.symbol} {h.horizon} Median Target
          </div>
          <div style={{ display: "flex", alignItems: "baseline", gap: 6, flexWrap: "wrap" }}>
            <span style={{ fontSize: 13.5, color: "var(--text-secondary)", fontWeight: 600 }}>
              ${deepModel.current_price_usd.toFixed(2)}
            </span>
            <span style={{ fontSize: 12, color: "var(--text-muted)" }}>→</span>
            <span style={{ fontSize: 20, fontWeight: 800, color: "#f8fafc" }}>
              ${h.predicted_price_usd.toFixed(2)}
            </span>
            <span style={{ fontSize: 12.5, fontWeight: 700, color: dirColor }}>
              ({h.predicted_return_pct >= 0 ? "+" : ""}
              {h.predicted_return_pct.toFixed(2)}%)
            </span>
          </div>
          <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 3 }}>
            Expected {h.horizon} vol: <strong style={{ color: "#e2e8f0" }}>±{h.expected_vol_pct.toFixed(1)}%</strong>
          </div>
        </div>

        {/* 70% & 90% Price Band Bar */}
        <div>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              fontSize: 10.5,
              color: "var(--text-muted)",
              marginBottom: 4,
            }}
          >
            <span>
              70% band: <strong style={{ color: "#e2e8f0" }}>${h.band70_low_usd.toFixed(2)} – ${h.band70_high_usd.toFixed(2)}</strong>
            </span>
            <span>
              90%: ${lo90.toFixed(1)}–${hi90.toFixed(1)}
            </span>
          </div>
          <div
            style={{
              position: "relative",
              height: 12,
              borderRadius: 6,
              background: "rgba(148, 163, 184, 0.18)",
              overflow: "hidden",
            }}
          >
            {/* 70% inner band */}
            <div
              style={{
                position: "absolute",
                top: 0,
                bottom: 0,
                left: `${b70Left}%`,
                width: `${b70Width}%`,
                background: "rgba(56, 189, 248, 0.35)",
                borderRadius: 4,
              }}
            />
            {/* Current spot line */}
            <div
              title={`Spot $${deepModel.current_price_usd.toFixed(2)}`}
              style={{
                position: "absolute",
                top: 0,
                bottom: 0,
                left: `${spotPos}%`,
                width: 2,
                background: "#94a3b8",
              }}
            />
            {/* Target dot */}
            <div
              title={`Median $${h.predicted_price_usd.toFixed(2)}`}
              style={{
                position: "absolute",
                top: 1,
                left: `calc(${targetPos}% - 5px)`,
                width: 10,
                height: 10,
                borderRadius: "50%",
                background: dirColor,
                border: "1.5px solid #0f172a",
              }}
            />
          </div>
        </div>

        {/* Triple-barrier probabilities */}
        <div>
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              fontSize: 10.5,
              color: "var(--text-muted)",
              marginBottom: 4,
            }}
          >
            <span style={{ color: "#34d399" }}>Up {h.prob_up_pct.toFixed(0)}%</span>
            <span>Range {h.prob_range_pct.toFixed(0)}%</span>
            <span style={{ color: "#f87171" }}>Down {h.prob_down_pct.toFixed(0)}%</span>
          </div>
          <div
            style={{
              display: "flex",
              height: 8,
              borderRadius: 6,
              overflow: "hidden",
              background: "rgba(148, 163, 184, 0.15)",
            }}
          >
            <div style={{ width: `${h.prob_up_pct}%`, background: "#34d399" }} />
            <div style={{ width: `${h.prob_range_pct}%`, background: "#64748b" }} />
            <div style={{ width: `${h.prob_down_pct}%`, background: "#f87171" }} />
          </div>
          <div style={{ fontSize: 10, color: "var(--text-muted)", marginTop: 4 }}>
            Shadow mode · 11y OOS: 9/11 yrs vs HAR (p=0.007)
          </div>
        </div>
      </div>
    </div>
  );
}
