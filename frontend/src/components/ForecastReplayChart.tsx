"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { getApiUrl } from "@/lib/config";
import type { ForecastReplayResponse, ReplayFeatureSeries } from "@/lib/types";

interface ForecastReplayChartProps {
  symbol: "BZ=F" | "CL=F";
}

const FEATURE_META: Record<string, { color: string; shortLabel: string; icon: string }> = {
  deep_ensemble: { color: "#38bdf8", shortLabel: "Deep Ensemble", icon: "★" },
  combined: { color: "#94a3b8", shortLabel: "4-Pillar Legacy", icon: "✦" },
  news_analogs: { color: "#60a5fa", shortLabel: "News", icon: "📰" },
  chokepoint_flow: { color: "#fbbf24", shortLabel: "Chokepoints", icon: "⚓" },
  dark_fleet_supply: { color: "#c084fc", shortLabel: "Dark Fleet", icon: "⚫" },
  market_macro: { color: "#34d399", shortLabel: "Macro", icon: "📊" },
};

function shortDateLabel(iso: string): string {
  const parts = iso.split("-");
  if (parts.length !== 3) return iso;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const m = Number(parts[1]) - 1;
  const d = Number(parts[2]);
  return `${months[m] ?? parts[1]} ${d}`;
}

function dateToDayNum(iso: string): number {
  return Math.floor(new Date(`${iso}T00:00:00Z`).getTime() / 86400000);
}

function shiftDateIso(iso: string, deltaDays: number): string {
  const dt = new Date(`${iso}T00:00:00Z`);
  dt.setUTCDate(dt.getUTCDate() + deltaDays);
  return dt.toISOString().slice(0, 10);
}

export default function ForecastReplayChart({ symbol }: ForecastReplayChartProps) {
  const [replay, setReplay] = useState<ForecastReplayResponse | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [activeKeys, setActiveKeys] = useState<string[]>(["deep_ensemble"]);
  const [hoveredDate, setHoveredDate] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const loadReplay = useCallback(async (sym: "BZ=F" | "CL=F", asOf: string | null, signal?: AbortSignal) => {
    const API = getApiUrl();
    setLoading(true);
    setError(null);
    try {
      const qs = new URLSearchParams({ symbol: sym, window_days: "30" });
      if (asOf) qs.set("as_of_date", asOf);
      const res = await fetch(`${API}/api/forecast/replay?${qs.toString()}`, {
        cache: "no-store",
        signal,
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const json: ForecastReplayResponse = await res.json();
      if (!signal?.aborted) {
        setReplay(json);
      }
    } catch (err) {
      if ((err as Error)?.name === "AbortError") return;
      setError("Forecast chart unavailable");
    } finally {
      if (!signal?.aborted) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    loadReplay(symbol, selectedDate, controller.signal);
    return () => controller.abort();
  }, [symbol, selectedDate, loadReplay]);

  const toggleFeature = (key: string) => {
    setActiveKeys((prev) => {
      if (prev.includes(key)) {
        return prev.length === 1 ? prev : prev.filter((k) => k !== key);
      }
      return [...prev, key];
    });
  };

  const allFeatureKeys = useMemo(
    () => (replay?.features ?? []).filter((f) => f.has_data !== false).map((f) => f.key),
    [replay]
  );

  const allSelected = allFeatureKeys.length > 0 && allFeatureKeys.every((k) => activeKeys.includes(k));

  const activeFeatures: ReplayFeatureSeries[] = useMemo(() => {
    if (!replay) return [];
    const matched = replay.features.filter((f) => activeKeys.includes(f.key) && f.has_data !== false);
    if (matched.length > 0) return matched;
    const fallback = replay.features.find((f) => f.has_data !== false);
    return fallback ? [fallback] : [];
  }, [replay, activeKeys]);

  // Show shaded 70% probability cone around Deep Ensemble (if active) or Combined
  const coneFeature: ReplayFeatureSeries | null = useMemo(() => {
    if (activeFeatures.length === 0) return null;
    return (
      activeFeatures.find((f) => f.key === "deep_ensemble") ??
      activeFeatures.find((f) => f.key === "combined") ??
      activeFeatures[0]
    );
  }, [activeFeatures]);

  // Compute SVG geometry
  const chart = useMemo(() => {
    if (!replay || replay.actual_prices.length === 0) return null;

    const width = 760;
    const height = 250;
    const padL = 52;
    const padR = 38;
    const padT = 18;
    const padB = 34;

    const allDates: string[] = [
      ...replay.actual_prices.map((p) => p.date),
      replay.anchor_date,
      ...activeFeatures.flatMap((f) => f.points.map((pt) => pt.target_date)),
    ];
    const dayNums = allDates.map(dateToDayNum);
    const minDay = Math.min(...dayNums);
    const maxDay = Math.max(...dayNums);
    const daySpan = Math.max(1, maxDay - minDay);

    const conePrices: number[] = coneFeature
      ? coneFeature.points.flatMap((pt) =>
          pt.band_low_usd != null && pt.band_high_usd != null
            ? [pt.band_low_usd, pt.band_high_usd]
            : []
        )
      : [];

    const allPrices: number[] = [
      ...replay.actual_prices.map((p) => p.price_usd),
      replay.anchor_price_usd,
      ...activeFeatures.flatMap((f) => f.points.map((pt) => pt.predicted_price_usd)),
      ...conePrices,
    ];
    const rawMinP = Math.min(...allPrices);
    const rawMaxP = Math.max(...allPrices);
    const padP = Math.max(0.8, (rawMaxP - rawMinP) * 0.12);
    const minP = rawMinP - padP;
    const maxP = rawMaxP + padP;
    const priceSpan = Math.max(0.1, maxP - minP);

    const xOf = (iso: string) => padL + ((dateToDayNum(iso) - minDay) / daySpan) * (width - padL - padR);
    const yOf = (px: number) => padT + ((maxP - px) / priceSpan) * (height - padT - padB);

    const actualPath = replay.actual_prices
      .map((p, idx) => `${idx === 0 ? "M" : "L"} ${xOf(p.date).toFixed(1)} ${yOf(p.price_usd).toFixed(1)}`)
      .join(" ");

    let conePath: string | null = null;
    if (coneFeature && coneFeature.points.every((pt) => pt.band_low_usd != null && pt.band_high_usd != null)) {
      const upper = [
        `${xOf(replay.anchor_date).toFixed(1)},${yOf(replay.anchor_price_usd).toFixed(1)}`,
        ...coneFeature.points.map((pt) => `${xOf(pt.target_date).toFixed(1)},${yOf(pt.band_high_usd as number).toFixed(1)}`),
      ];
      const lower = [...coneFeature.points]
        .reverse()
        .map((pt) => `${xOf(pt.target_date).toFixed(1)},${yOf(pt.band_low_usd as number).toFixed(1)}`);
      conePath = `M ${upper.join(" L ")} L ${lower.join(" L ")} Z`;
    }

    const yTicks = [0, 0.25, 0.5, 0.75, 1].map((t) => {
      const val = minP + t * priceSpan;
      return { val, y: yOf(val) };
    });

    // Pick ~5-6 evenly spaced X-axis labels without crowding the trailing tick
    const uniqueSortedDays = Array.from(new Set(allDates)).sort();
    const step = Math.max(1, Math.floor(uniqueSortedDays.length / 5));
    const xTicks: string[] = [];
    for (let i = 0; i < uniqueSortedDays.length; i += step) {
      xTicks.push(uniqueSortedDays[i]);
    }
    const lastD = uniqueSortedDays[uniqueSortedDays.length - 1];
    if (lastD && !xTicks.includes(lastD)) {
      const prevD = xTicks[xTicks.length - 1];
      if (prevD && dateToDayNum(lastD) - dateToDayNum(prevD) < daySpan * 0.12) {
        xTicks[xTicks.length - 1] = lastD;
      } else {
        xTicks.push(lastD);
      }
    }

    return {
      width,
      height,
      padL,
      padR,
      padT,
      padB,
      xOf,
      yOf,
      actualPath,
      conePath,
      yTicks,
      xTicks,
    };
  }, [replay, activeFeatures, coneFeature]);

  const rankedActiveMatured = useMemo(() => {
    if (!replay) return [];
    return activeFeatures
      .filter((f) => f.matured_horizons > 0 && f.avg_abs_error_pct !== null)
      .slice()
      .sort((a, b) => (a.avg_abs_error_pct ?? 999) - (b.avg_abs_error_pct ?? 999));
  }, [replay, activeFeatures]);

  const quickPresets = useMemo(() => {
    if (!replay) return [];
    const latest = replay.latest_actual_date;
    return [
      { label: "Latest", value: null as string | null },
      { label: "7d ago", value: shiftDateIso(latest, -7) },
      { label: "14d ago", value: shiftDateIso(latest, -14) },
      { label: "21d ago", value: shiftDateIso(latest, -21) },
    ];
  }, [replay]);

  if (error) return null;

  return (
    <div
      data-testid="forecast-replay-chart"
      style={{
        background: "var(--bg-card)",
        border: "1px solid var(--border)",
        borderRadius: 12,
        padding: "16px 18px",
        marginBottom: 20,
      }}
    >
      {/* Header + Time-Machine Controls */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-start",
          flexWrap: "wrap",
          gap: 10,
          marginBottom: 12,
        }}
      >
        <div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h2 style={{ fontSize: 15, fontWeight: 700, margin: 0 }}>
              📈 Price vs. Forecast Time-Machine ({symbol === "BZ=F" ? "Brent" : "WTI"})
            </h2>
            {replay && (
              <span
                style={{
                  fontSize: 10.5,
                  fontWeight: 700,
                  padding: "2px 8px",
                  borderRadius: 999,
                  background: replay.is_live ? "rgba(56, 189, 248, 0.14)" : "rgba(245, 158, 11, 0.16)",
                  color: replay.is_live ? "#38bdf8" : "#fbbf24",
                  border: replay.is_live
                    ? "1px solid rgba(56, 189, 248, 0.3)"
                    : "1px solid rgba(245, 158, 11, 0.35)",
                }}
              >
                {replay.is_live
                  ? `Live · from ${shortDateLabel(replay.anchor_date)}`
                  : `Replay · from ${shortDateLabel(replay.anchor_date)}`}
              </span>
            )}
          </div>
          <p style={{ fontSize: 11.5, color: "var(--text-muted)", margin: "3px 0 0" }}>
            Solid line = real price · Dashed = +3d/+5d/+7d forecast · Shaded cone = expected ±1σ swing range.
          </p>
        </div>

        {/* Time-Machine Presets + Date Picker */}
        {replay && (
          <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
            {quickPresets.map((p) => {
              const isActive =
                (p.value === null && selectedDate === null) ||
                (p.value !== null && selectedDate === p.value);
              return (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => setSelectedDate(p.value)}
                  style={{
                    padding: "4px 9px",
                    borderRadius: 7,
                    border: isActive ? "1px solid #38bdf8" : "1px solid var(--border)",
                    background: isActive ? "rgba(56, 189, 248, 0.16)" : "var(--bg-secondary)",
                    color: isActive ? "#e0f2fe" : "var(--text-secondary)",
                    fontSize: 11,
                    fontWeight: 600,
                    cursor: "pointer",
                  }}
                >
                  {p.label}
                </button>
              );
            })}
            <select
              aria-label="Replay forecast from date"
              value={replay.anchor_date}
              onChange={(e) => {
                const v = e.target.value;
                setSelectedDate(v === replay.latest_actual_date ? null : v);
              }}
              style={{
                background: "var(--bg-secondary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border)",
                borderRadius: 7,
                padding: "4px 8px",
                fontSize: 11,
              }}
            >
              {[...replay.selectable_dates].reverse().map((d) => (
                <option key={d} value={d}>
                  {d === replay.latest_actual_date ? `Latest (${shortDateLabel(d)})` : shortDateLabel(d)}
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {/* Feature Toggle Pills */}
      {replay && replay.features.length > 0 && (
        <div
          style={{
            display: "flex",
            gap: 6,
            flexWrap: "wrap",
            alignItems: "center",
            marginBottom: 12,
          }}
        >
          {replay.features.map((f) => {
            const meta = FEATURE_META[f.key] ?? { color: "#94a3b8", shortLabel: f.label, icon: "•" };
            const hasData = f.has_data !== false;
            const enabled = hasData && activeKeys.includes(f.key);
            return (
              <button
                key={f.key}
                type="button"
                disabled={!hasData}
                title={f.data_note || `${f.label} (score ${f.score})`}
                onClick={() => hasData && toggleFeature(f.key)}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 6,
                  padding: "4px 10px",
                  borderRadius: 999,
                  border: enabled ? `1px solid ${meta.color}` : "1px solid var(--border)",
                  background: enabled ? `${meta.color}22` : "rgba(15, 23, 42, 0.55)",
                  color: enabled ? "#f8fafc" : "var(--text-muted)",
                  opacity: hasData ? 1 : 0.45,
                  fontSize: 11.5,
                  fontWeight: 600,
                  cursor: hasData ? "pointer" : "not-allowed",
                }}
              >
                <span
                  style={{
                    width: 12,
                    height: 0,
                    borderTop: `2px dashed ${meta.color}`,
                    display: "inline-block",
                    opacity: enabled ? 1 : 0.35,
                  }}
                />
                <span>
                  {meta.icon} {meta.shortLabel}
                </span>
                <span style={{ fontSize: 10, opacity: 0.8 }}>
                  {hasData ? `(${f.score > 0 ? `+${Math.round(f.score)}` : Math.round(f.score)})` : "(no data)"}
                </span>
              </button>
            );
          })}

          <button
            type="button"
            onClick={() => setActiveKeys(allSelected ? ["combined"] : allFeatureKeys)}
            style={{
              padding: "4px 10px",
              borderRadius: 999,
              border: "1px solid rgba(56, 189, 248, 0.3)",
              background: "transparent",
              color: "#38bdf8",
              fontSize: 11,
              fontWeight: 600,
              cursor: "pointer",
              marginLeft: "auto",
            }}
          >
            {allSelected ? "Only Combined" : `Compare All (${allFeatureKeys.length})`}
          </button>
        </div>
      )}

      {/* Realized Error & Accuracy Strip for Selected Replay Date */}
      {coneFeature && coneFeature.matured_horizons > 0 && (
        <div
          data-testid="replay-accuracy-strip"
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
            padding: "7px 11px",
            marginBottom: 10,
            borderRadius: 8,
            background: "rgba(2, 6, 23, 0.55)",
            border: "1px solid rgba(148, 163, 184, 0.16)",
            fontSize: 11,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
            <span style={{ color: "#e2e8f0", fontWeight: 700 }}>
              {FEATURE_META[coneFeature.key]?.shortLabel ?? coneFeature.label} Accuracy:
            </span>
            {coneFeature.avg_abs_error_pct != null && (
              <span
                style={{
                  color:
                    coneFeature.avg_abs_error_pct <= 2.5
                      ? "#34d399"
                      : coneFeature.avg_abs_error_pct <= 4.5
                        ? "#facc15"
                        : "#f87171",
                  fontWeight: 700,
                }}
              >
                Avg Error (MAE): ±{coneFeature.avg_abs_error_pct.toFixed(2)}%
                {coneFeature.avg_abs_error_usd != null ? ` (±$${coneFeature.avg_abs_error_usd.toFixed(2)})` : ""}
              </span>
            )}
            <span style={{ color: "var(--text-secondary)" }}>
              In 70% Cone:{" "}
              <strong style={{ color: "#38bdf8" }}>
                {
                  coneFeature.points.filter(
                    (p) =>
                      p.actual_price_usd != null &&
                      p.band_low_usd != null &&
                      p.band_high_usd != null &&
                      p.actual_price_usd >= p.band_low_usd &&
                      p.actual_price_usd <= p.band_high_usd
                  ).length
                }
                /{coneFeature.matured_horizons}
              </strong>
            </span>
            <span style={{ color: "var(--text-secondary)" }}>
              Dir Hit:{" "}
              <strong style={{ color: coneFeature.direction_hits >= Math.ceil(coneFeature.matured_horizons / 2) ? "#34d399" : "#f87171" }}>
                {coneFeature.direction_hits}/{coneFeature.matured_horizons}
              </strong>
            </span>
          </div>
          {coneFeature.is_winner && (
            <span style={{ fontSize: 10, fontWeight: 700, color: "#34d399" }}>★ Closest Model</span>
          )}
        </div>
      )}

      {/* Interactive SVG Chart */}
      {loading && !replay ? (
        <div style={{ padding: 40, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
          Loading price &amp; forecast chart…
        </div>
      ) : chart && replay ? (
        <div style={{ position: "relative", width: "100%", overflowX: "auto" }}>
          <svg
            viewBox={`0 0 ${chart.width} ${chart.height}`}
            style={{ width: "100%", height: "auto", minWidth: 320, display: "block" }}
          >
            {/* Horizontal grid lines + Y-axis labels */}
            {chart.yTicks.map((t, i) => (
              <g key={i}>
                <line
                  x1={chart.padL}
                  x2={chart.width - chart.padR}
                  y1={t.y}
                  y2={t.y}
                  stroke="rgba(148, 163, 184, 0.12)"
                  strokeWidth={1}
                />
                <text
                  x={chart.padL - 8}
                  y={t.y + 4}
                  textAnchor="end"
                  fill="#94a3b8"
                  fontSize={10.5}
                >
                  ${t.val.toFixed(1)}
                </text>
              </g>
            ))}

            {/* X-axis labels */}
            {chart.xTicks.map((d) => (
              <text
                key={d}
                x={chart.xOf(d)}
                y={chart.height - 10}
                textAnchor="middle"
                fill="#94a3b8"
                fontSize={10.5}
              >
                {shortDateLabel(d)}
              </text>
            ))}

            {/* Anchor vertical dashed marker */}
            <line
              x1={chart.xOf(replay.anchor_date)}
              x2={chart.xOf(replay.anchor_date)}
              y1={chart.padT}
              y2={chart.height - chart.padB}
              stroke="rgba(251, 191, 36, 0.55)"
              strokeWidth={1.25}
              strokeDasharray="4 4"
            />

            {/* Shaded +-1 sigma volatility cone around primary active forecast */}
            {chart.conePath && coneFeature && (
              <path
                d={chart.conePath}
                fill={FEATURE_META[coneFeature.key]?.color ?? "#38bdf8"}
                fillOpacity={0.13}
                stroke={FEATURE_META[coneFeature.key]?.color ?? "#38bdf8"}
                strokeOpacity={0.28}
                strokeWidth={1}
                strokeDasharray="3 3"
              />
            )}

            {/* Solid actual price line */}
            <path
              d={chart.actualPath}
              fill="none"
              stroke="#e2e8f0"
              strokeWidth={2.2}
              strokeLinejoin="round"
              strokeLinecap="round"
            />

            {/* Dashed forecast curves for each enabled feature */}
            {activeFeatures.map((feat) => {
              const meta = FEATURE_META[feat.key] ?? { color: "#38bdf8" };
              const pts = [
                { date: replay.anchor_date, price: replay.anchor_price_usd, horizon: "t0" },
                ...feat.points.map((p) => ({
                  date: p.target_date,
                  price: p.predicted_price_usd,
                  horizon: p.horizon,
                })),
              ];
              const dPath = pts
                .map((p, idx) => `${idx === 0 ? "M" : "L"} ${chart.xOf(p.date).toFixed(1)} ${chart.yOf(p.price).toFixed(1)}`)
                .join(" ");
              return (
                <g key={feat.key}>
                  <path
                    d={dPath}
                    fill="none"
                    stroke={meta.color}
                    strokeWidth={feat.key === "combined" ? 2.6 : 2}
                    strokeDasharray="6 4"
                    strokeLinejoin="round"
                  />
                  {feat.points.map((pt, ptIdx) => (
                    <g key={`${feat.key}-${pt.horizon}`}>
                      <circle
                        cx={chart.xOf(pt.target_date)}
                        cy={chart.yOf(pt.predicted_price_usd)}
                        r={feat.key === "combined" ? 4.5 : 3.5}
                        fill="#0f172a"
                        stroke={meta.color}
                        strokeWidth={2}
                      />
                      {activeFeatures.length === 1 && (
                        <text
                          x={chart.xOf(pt.target_date)}
                          y={chart.yOf(pt.predicted_price_usd) + (ptIdx % 2 === 1 ? 16 : -10)}
                          textAnchor="middle"
                          fill={meta.color}
                          fontSize={10}
                          fontWeight={700}
                        >
                          {pt.horizon}: ${pt.predicted_price_usd.toFixed(1)}
                        </text>
                      )}
                    </g>
                  ))}
                </g>
              );
            })}

            {/* Clickable actual price dots (for Time-Machine selection) */}
            {replay.actual_prices.map((pt) => {
              const isAnchor = pt.date === replay.anchor_date;
              const isHover = pt.date === hoveredDate;
              return (
                <g
                  key={pt.date}
                  style={{ cursor: "pointer" }}
                  onMouseEnter={() => setHoveredDate(pt.date)}
                  onMouseLeave={() => setHoveredDate(null)}
                  onClick={() =>
                    setSelectedDate(pt.date === replay.latest_actual_date ? null : pt.date)
                  }
                >
                  <circle
                    cx={chart.xOf(pt.date)}
                    cy={chart.yOf(pt.price_usd)}
                    r={10}
                    fill="transparent"
                  />
                  <circle
                    cx={chart.xOf(pt.date)}
                    cy={chart.yOf(pt.price_usd)}
                    r={isAnchor ? 5.5 : isHover ? 4.5 : 2.6}
                    fill={isAnchor ? "#fbbf24" : "#f8fafc"}
                    stroke={isAnchor ? "#0f172a" : "none"}
                    strokeWidth={isAnchor ? 1.5 : 0}
                  />
                </g>
              );
            })}
          </svg>

          {/* Compact Readout Bar for Hovered Date or Anchor Summary */}
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 8,
              marginTop: 6,
              padding: "7px 10px",
              borderRadius: 8,
              background: "rgba(2, 6, 23, 0.5)",
              border: "1px solid rgba(148, 163, 184, 0.14)",
              fontSize: 11.5,
              color: "var(--text-secondary)",
            }}
          >
            {hoveredDate ? (
              <span>
                <strong>{shortDateLabel(hoveredDate)}</strong>:{" "}
                {(() => {
                  const pt = replay.actual_prices.find((p) => p.date === hoveredDate);
                  return pt ? `Actual $${pt.price_usd.toFixed(2)} — click to replay forecast from this date` : "";
                })()}
              </span>
            ) : (
              <span>
                Anchor <strong>{shortDateLabel(replay.anchor_date)}</strong>: ${replay.anchor_price_usd.toFixed(2)}
                {(() => {
                  const pt5 =
                    activeFeatures[0]?.points.find((p) => p.horizon === "5d") ??
                    activeFeatures[0]?.points[0];
                  return pt5
                    ? ` → ${activeFeatures[0].label} +${pt5.horizon} (${shortDateLabel(pt5.target_date)}): $${pt5.predicted_price_usd.toFixed(2)} (${pt5.predicted_return_pct >= 0 ? "+" : ""}${pt5.predicted_return_pct.toFixed(2)}%)`
                    : "";
                })()}
              </span>
            )}
            {loading && <span style={{ color: "#38bdf8" }}>Updating…</span>}
          </div>
        </div>
      ) : (
        <div style={{ padding: 24, textAlign: "center", color: "var(--text-muted)", fontSize: 12 }}>
          No price history available yet for replay.
        </div>
      )}

      {/* Accuracy Leaderboard (appears automatically when replaying a past date with real outcomes!) */}
      {rankedActiveMatured.length > 0 && replay && (
        <div
          data-testid="replay-accuracy-leaderboard"
          style={{
            marginTop: 12,
            padding: "10px 12px",
            borderRadius: 9,
            background: "rgba(15, 23, 42, 0.65)",
            border: "1px solid rgba(148, 163, 184, 0.16)",
          }}
        >
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: 6,
              marginBottom: 8,
            }}
          >
            <span style={{ fontSize: 11, fontWeight: 700, color: "var(--text-muted)", textTransform: "uppercase" }}>
              Retroactive Accuracy Check (real {symbol === "BZ=F" ? "Brent" : "WTI"} outcome)
            </span>
            {replay.winner_label && replay.winner_key && !activeKeys.includes(replay.winner_key) && (
              <span style={{ fontSize: 11, color: "#34d399", fontWeight: 600 }}>
                🏆 Overall closest of all 5: {replay.winner_label}
              </span>
            )}
          </div>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(185px, 1fr))", gap: 8 }}>
            {rankedActiveMatured.map((f, idx) => {
              const meta = FEATURE_META[f.key] ?? { color: "#94a3b8", shortLabel: f.label, icon: "•" };
              const showOverallWinner = f.is_winner;
              const showSubsetBest = !showOverallWinner && rankedActiveMatured.length > 1 && idx === 0;
              return (
                <div
                  key={f.key}
                  style={{
                    padding: "8px 10px",
                    borderRadius: 8,
                    background: showOverallWinner ? "rgba(16, 185, 129, 0.1)" : "rgba(2, 6, 23, 0.45)",
                    border: showOverallWinner
                      ? "1px solid rgba(16, 185, 129, 0.35)"
                      : "1px solid rgba(148, 163, 184, 0.12)",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 6, marginBottom: 3 }}>
                    <span style={{ fontSize: 12, fontWeight: 700, color: meta.color }}>
                      {meta.icon} {meta.shortLabel}
                    </span>
                    {showOverallWinner ? (
                      <span
                        style={{
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "1px 6px",
                          borderRadius: 999,
                          background: "rgba(16, 185, 129, 0.2)",
                          color: "#34d399",
                        }}
                      >
                        🏆 Best of 5
                      </span>
                    ) : showSubsetBest ? (
                      <span
                        style={{
                          fontSize: 10,
                          fontWeight: 700,
                          padding: "1px 6px",
                          borderRadius: 999,
                          background: "rgba(56, 189, 248, 0.16)",
                          color: "#7dd3fc",
                        }}
                      >
                        Closest shown
                      </span>
                    ) : null}
                  </div>
                  <div style={{ fontSize: 12, color: "var(--text-primary)", fontWeight: 600 }}>
                    Avg error: {f.avg_abs_error_pct?.toFixed(2)}%{" "}
                    <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                      (${f.avg_abs_error_usd?.toFixed(2)})
                    </span>
                  </div>
                  <div style={{ fontSize: 10.5, color: "var(--text-muted)", marginTop: 2 }}>
                    Direction: {f.direction_hits}/{f.matured_horizons} right
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
