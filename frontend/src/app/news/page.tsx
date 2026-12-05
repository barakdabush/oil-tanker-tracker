"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import ForecastReplayChart from "@/components/ForecastReplayChart";
import CalcInfoBadge from "@/components/CalcInfoBadge";
import { getApiUrl } from "@/lib/config";
import type {
  AIMarketBriefingResponse,
  BottomLineForecastResponse,
  EventPriceReaction,
  HorizonStatCell,
  ImpactMatrixResponse,
  NewsEventResponse,
  NewsSummaryResponse,
} from "@/lib/types";

const HORIZON_LABELS: Record<string, string> = {
  pre_24h: "-24h",
  pre_4h: "-4h",
  "1h": "+1h",
  "4h": "+4h",
  "24h": "+24h",
  "3d": "+3d",
  "7d": "+7d",
  "14d": "+14d",
};

const CHOKEPOINT_FILTERS = [
  "All Chokepoints",
  "Strait of Hormuz",
  "Bab el-Mandeb",
  "Suez Canal",
  "Strait of Malacca",
  "Turkish Straits",
  "Cape of Good Hope",
  "Panama Canal",
  "Danish Straits",
];

function fmtPct(val: number | null | undefined, fromLogRet = false): string {
  if (val === null || val === undefined) return "—";
  const pct = fromLogRet ? val * 100 : val;
  return `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`;
}

function normalizedPressureScore(summary: NewsSummaryResponse | null): number {
  if (!summary) return 0;
  if (typeof summary.net_pressure_score === "number") {
    return Math.max(-100, Math.min(100, Math.round(summary.net_pressure_score)));
  }
  return Math.max(-100, Math.min(100, Math.round(Math.tanh((summary.net_pressure_24h ?? 0) / 4.0) * 100)));
}

function cellBgForZ(cell: HorizonStatCell | undefined): string {
  if (!cell || cell.sample_count === 0 || cell.mean_z === null) {
    return "rgba(30, 41, 59, 0.45)";
  }
  const intensity = Math.min(0.65, Math.max(0.12, Math.abs(cell.mean_z) * 0.35));
  if (cell.mean_z > 0.05) {
    return `rgba(16, 185, 129, ${intensity.toFixed(2)})`;
  }
  if (cell.mean_z < -0.05) {
    return `rgba(239, 68, 68, ${intensity.toFixed(2)})`;
  }
  return "rgba(100, 116, 139, 0.2)";
}

function directionBadge(dir: number): { label: string; color: string; bg: string } {
  if (dir >= 0.25) {
    return { label: "▲ Bullish", color: "#34d399", bg: "rgba(16, 185, 129, 0.16)" };
  }
  if (dir <= -0.25) {
    return { label: "▼ Bearish", color: "#f87171", bg: "rgba(239, 68, 68, 0.16)" };
  }
  return { label: "● Neutral", color: "#94a3b8", bg: "rgba(148, 163, 184, 0.14)" };
}

function impactTier(rank: number): { label: string; color: string; bg: string; border: string } {
  if (rank >= 70) {
    return {
      label: "Critical",
      color: "#f87171",
      bg: "rgba(239, 68, 68, 0.14)",
      border: "rgba(239, 68, 68, 0.35)",
    };
  }
  if (rank >= 55) {
    return {
      label: "High",
      color: "#fbbf24",
      bg: "rgba(245, 158, 11, 0.14)",
      border: "rgba(245, 158, 11, 0.35)",
    };
  }
  if (rank >= 40) {
    return {
      label: "Medium",
      color: "#38bdf8",
      bg: "rgba(56, 189, 248, 0.12)",
      border: "rgba(56, 189, 248, 0.28)",
    };
  }
  return {
    label: "Low",
    color: "#94a3b8",
    bg: "rgba(148, 163, 184, 0.12)",
    border: "rgba(148, 163, 184, 0.24)",
  };
}

function timeAgoShort(iso: string): string {
  const diffMs = Date.now() - new Date(iso).getTime();
  const mins = Math.max(0, Math.floor(diffMs / 60000));
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  return `${days}d ago`;
}

function fmtTargetDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

interface ActionableStance {
  badge: string;
  color: string;
  bg: string;
  border: string;
  reason: string;
}

function computeActionableStance(
  forecast: BottomLineForecastResponse | null,
  summary: NewsSummaryResponse | null,
  pressureScore: number
): ActionableStance {
  const primaryH = forecast
    ? forecast.horizons[forecast.primary_horizon] ??
      forecast.horizons["5d"] ??
      Object.values(forecast.horizons)[0]
    : null;
  const h3d = forecast?.horizons["3d"] ?? primaryH;
  const volAlert = primaryH?.volatility_alert ?? null;
  const spikeRadar = h3d?.spike_radar ?? primaryH?.spike_radar ?? null;

  const isHighVol =
    volAlert?.alert_state === "High Volatility Alert" || (volAlert?.live_prob_pct ?? 0) >= 65;
  const isSpikeElevated =
    spikeRadar?.alert_state === "Spike Risk Elevated" || (spikeRadar?.live_spike_prob_pct ?? 0) >= 60;

  const dir = primaryH?.direction ?? (pressureScore >= 20 ? "bullish" : pressureScore <= -20 ? "bearish" : "neutral");

  if (dir === "bullish") {
    return {
      badge: isHighVol ? "▲ BUY BIAS · HIGH VOL" : "▲ BUY BIAS",
      color: "#34d399",
      bg: "rgba(16, 185, 129, 0.16)",
      border: "rgba(16, 185, 129, 0.4)",
      reason:
        forecast?.headline_summary ||
        "Supply-risk headlines and physical signals lean upward — watch position sizing if volatility is high.",
    };
  }
  if (dir === "bearish") {
    return {
      badge: isHighVol ? "▼ SELL BIAS · HIGH VOL" : "▼ SELL BIAS",
      color: "#f87171",
      bg: "rgba(239, 68, 68, 0.16)",
      border: "rgba(239, 68, 68, 0.4)",
      reason:
        forecast?.headline_summary ||
        "Easing supply risk and softer macro signals point downward.",
    };
  }
  if (isHighVol || isSpikeElevated) {
    const swingPct = volAlert?.threshold_pct ? `±${volAlert.threshold_pct}%` : "large";
    const spikeProb = spikeRadar?.live_spike_prob_pct != null ? `${Math.round(spikeRadar.live_spike_prob_pct)}%` : null;
    return {
      badge: "⚡ HOLD & HEDGE",
      color: "#fbbf24",
      bg: "rgba(245, 158, 11, 0.16)",
      border: "rgba(245, 158, 11, 0.4)",
      reason:
        `Mixed directional signals, but elevated risk of a ${swingPct} swing` +
        (spikeProb && isSpikeElevated ? ` and a ${spikeProb} chance of an upside supply spike.` : "."),
    };
  }
  return {
    badge: "● HOLD / WAIT",
    color: "#cbd5e1",
    bg: "rgba(148, 163, 184, 0.16)",
    border: "rgba(148, 163, 184, 0.35)",
    reason:
      forecast?.headline_summary ||
      (summary?.pressure_label
        ? `Signals are balanced (${summary.pressure_label}) — wait for a clearer catalyst.`
        : "No strong directional edge right now — wait for a clearer catalyst."),
  };
}

function ReactionStrip({ impact, label }: { impact: EventPriceReaction | null; label: string }) {
  const horizons: { key: keyof EventPriceReaction; tag: string }[] = [
    { key: "ret_pre_24h", tag: "-24h" },
    { key: "ret_1h", tag: "+1h" },
    { key: "ret_4h", tag: "+4h" },
    { key: "ret_24h", tag: "+24h" },
    { key: "ret_3d", tag: "+3d" },
    { key: "ret_7d", tag: "+7d" },
    { key: "ret_14d", tag: "+14d" },
  ];

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
      <span
        style={{
          fontSize: 11,
          fontWeight: 600,
          color: "var(--text-muted)",
          minWidth: 42,
        }}
      >
        {label}
      </span>
      {horizons.map(({ key, tag }) => {
        const raw = impact ? (impact[key] as number | null) : null;
        const pct = raw !== null && raw !== undefined ? (Math.exp(raw) - 1) * 100 : null;
        const color =
          pct === null
            ? "var(--text-muted)"
            : pct > 0.15
              ? "#34d399"
              : pct < -0.15
                ? "#f87171"
                : "#cbd5e1";
        return (
          <div
            key={tag}
            style={{
              padding: "3px 7px",
              borderRadius: 6,
              background: "rgba(15, 23, 42, 0.7)",
              border: "1px solid var(--border)",
              fontSize: 11,
              display: "flex",
              gap: 4,
              alignItems: "center",
            }}
          >
            <span style={{ color: "var(--text-muted)" }}>{tag}</span>
            <span style={{ color, fontWeight: 600 }}>
              {pct === null ? "…" : `${pct >= 0 ? "+" : ""}${pct.toFixed(2)}%`}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export default function NewsIntelligencePage() {
  const [summary, setSummary] = useState<NewsSummaryResponse | null>(null);
  const [forecast, setForecast] = useState<BottomLineForecastResponse | null>(null);
  const [matrix, setMatrix] = useState<ImpactMatrixResponse | null>(null);
  const [events, setEvents] = useState<NewsEventResponse[]>([]);
  const [briefing, setBriefing] = useState<AIMarketBriefingResponse | null>(null);
  const [symbol, setSymbol] = useState<"BZ=F" | "CL=F">("BZ=F");
  const [days, setDays] = useState<7 | 14 | 30 | 90>(14);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [chokepointFilter, setChokepointFilter] = useState<string>("All Chokepoints");
  const [sortBy, setSortBy] = useState<"rank" | "recent" | "learned">("rank");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [showAllBrief, setShowAllBrief] = useState<boolean>(false);
  const [showPlaybook, setShowPlaybook] = useState<boolean>(false);
  const [showAdminMenu, setShowAdminMenu] = useState<boolean>(false);
  const [loading, setLoading] = useState<boolean>(true);
  const [forecastLoading, setForecastLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [recomputing, setRecomputing] = useState<boolean>(false);

  const loadData = useCallback(async () => {
    const API = getApiUrl();
    try {
      const evParams = new URLSearchParams({
        days: String(days),
        sort_by: sortBy,
        symbol,
        include_predictions: "true",
        limit: "60",
      });
      if (categoryFilter !== "all") evParams.set("event_type", categoryFilter);
      if (chokepointFilter !== "All Chokepoints") evParams.set("chokepoint", chokepointFilter);

      const [sumRes, matRes, evRes, briefRes] = await Promise.allSettled([
        fetch(`${API}/api/news/summary`),
        fetch(`${API}/api/news/impact-matrix?symbol=${encodeURIComponent(symbol)}`),
        fetch(`${API}/api/news/events?${evParams.toString()}`),
        fetch(`${API}/api/agent-intel/briefings/latest`),
      ]);

      if (sumRes.status === "fulfilled" && sumRes.value.ok) {
        setSummary(await sumRes.value.json());
      }
      if (matRes.status === "fulfilled" && matRes.value.ok) {
        setMatrix(await matRes.value.json());
      }
      if (evRes.status === "fulfilled" && evRes.value.ok) {
        setEvents(await evRes.value.json());
      }
      if (briefRes.status === "fulfilled" && briefRes.value.ok) {
        setBriefing(await briefRes.value.json());
      }
    } catch (err) {
      console.error("Failed to load News Intelligence data:", err);
    } finally {
      setLoading(false);
    }
  }, [symbol, days, categoryFilter, chokepointFilter, sortBy]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  // Load bottom-line ML forecast independently so it never blocks fast news/summary rendering
  useEffect(() => {
    const controller = new AbortController();
    const API = getApiUrl();
    setForecastLoading(true);
    fetch(`${API}/api/forecast/bottom-line?symbol=${encodeURIComponent(symbol)}`, {
      cache: "no-store",
      signal: controller.signal,
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data: BottomLineForecastResponse | null) => {
        if (!controller.signal.aborted && data) {
          setForecast(data);
        }
      })
      .catch((err) => {
        if ((err as Error)?.name !== "AbortError") {
          console.error("Failed to load bottom-line forecast:", err);
        }
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setForecastLoading(false);
        }
      });
    return () => controller.abort();
  }, [symbol]);

  const handleRefresh = async () => {
    const API = getApiUrl();
    setRefreshing(true);
    try {
      await fetch(`${API}/api/news/refresh?timespan=7d`, { method: "POST" });
      await loadData();
    } catch (err) {
      console.error("News refresh failed:", err);
    } finally {
      setRefreshing(false);
    }
  };

  const handleRecompute = async () => {
    const API = getApiUrl();
    setRecomputing(true);
    setShowAdminMenu(false);
    try {
      await fetch(`${API}/api/news/recompute?recalculate_snapshots=true`, { method: "POST" });
      await loadData();
    } catch (err) {
      console.error("News full recompute failed:", err);
    } finally {
      setRecomputing(false);
    }
  };

  const categoryOptions = useMemo(() => {
    if (!matrix) return [];
    return matrix.rows.map((r) => ({ code: r.event_type, label: r.event_type_label }));
  }, [matrix]);

  const pressureScore = normalizedPressureScore(summary);
  const stance = useMemo(
    () => computeActionableStance(forecast, summary, pressureScore),
    [forecast, summary, pressureScore]
  );

  const primaryH = forecast
    ? forecast.horizons[forecast.primary_horizon] ??
      forecast.horizons["5d"] ??
      Object.values(forecast.horizons)[0]
    : null;
  const h3d = forecast?.horizons["3d"] ?? primaryH;
  const volAlert = primaryH?.volatility_alert ?? null;
  const spikeRadar = h3d?.spike_radar ?? primaryH?.spike_radar ?? null;
  const symbolShort = symbol === "BZ=F" ? "Brent" : "WTI";

  const visibleKeyPoints = briefing
    ? showAllBrief
      ? briefing.key_points
      : briefing.key_points.slice(0, 3)
    : [];
  const visibleWatchItems = briefing
    ? showAllBrief
      ? briefing.watch_items
      : briefing.watch_items.slice(0, 3)
    : [];
  const hiddenBriefCount = briefing
    ? Math.max(0, briefing.key_points.length - 3) + Math.max(0, briefing.watch_items.length - 3)
    : 0;

  const trackRecord = useMemo(() => {
    let graded = 0;
    let hits = 0;
    let errSum = 0;
    for (const ev of events) {
      const pred = ev.prediction;
      if (!pred) continue;
      const peakHp = pred.horizons[pred.peak_horizon];
      if (peakHp && peakHp.actual_return_pct != null && peakHp.abs_error_pct != null) {
        graded += 1;
        errSum += peakHp.abs_error_pct;
        if (peakHp.direction_correct) hits += 1;
      }
    }
    if (graded === 0) return null;
    return {
      graded,
      hitRatePct: Math.round((hits / graded) * 100),
      avgErrPct: (errSum / graded).toFixed(2),
    };
  }, [events]);

  return (
    <div style={{ padding: "20px 22px", overflowY: "auto", height: "100%", maxWidth: 1200, margin: "0 auto" }}>
      {/* Compact Header */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          flexWrap: "wrap",
          gap: 12,
          marginBottom: 18,
        }}
      >
        <div>
          <h1 style={{ fontSize: 22, fontWeight: 700, marginBottom: 2 }}>
            📰 News &amp; Oil Outlook
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
            Real-time oil headlines paired with tanker signals &amp; historical price reactions.
          </p>
        </div>

        <div style={{ display: "flex", gap: 8, alignItems: "center", position: "relative" }}>
          <div
            style={{
              display: "flex",
              background: "var(--bg-card)",
              border: "1px solid var(--border)",
              borderRadius: 8,
              overflow: "hidden",
            }}
          >
            {(["BZ=F", "CL=F"] as const).map((sym) => (
              <button
                key={sym}
                type="button"
                onClick={() => setSymbol(sym)}
                style={{
                  padding: "7px 13px",
                  border: "none",
                  cursor: "pointer",
                  fontSize: 12,
                  fontWeight: 600,
                  background: symbol === sym ? "var(--accent-cyan)" : "transparent",
                  color: symbol === sym ? "#0a0e17" : "var(--text-secondary)",
                }}
              >
                {sym === "BZ=F" ? "Brent" : "WTI"}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={handleRefresh}
            disabled={refreshing || recomputing}
            title="Fetch latest news feeds"
            style={{
              padding: "7px 12px",
              borderRadius: 8,
              border: "1px solid var(--border)",
              background: "var(--bg-card)",
              color: "var(--text-primary)",
              fontSize: 12,
              fontWeight: 600,
              cursor: refreshing ? "wait" : "pointer",
            }}
          >
            {refreshing ? "Refreshing…" : "↻ Refresh"}
          </button>

          <button
            type="button"
            onClick={() => setShowAdminMenu((v) => !v)}
            title="Pipeline tools"
            aria-label="Pipeline tools"
            style={{
              padding: "7px 10px",
              borderRadius: 8,
              border: "1px solid var(--border)",
              background: "var(--bg-card)",
              color: "var(--text-muted)",
              fontSize: 13,
              fontWeight: 700,
              cursor: "pointer",
            }}
          >
            ⋯
          </button>

          {showAdminMenu && (
            <div
              style={{
                position: "absolute",
                top: "100%",
                right: 0,
                marginTop: 6,
                zIndex: 20,
                background: "#0f172a",
                border: "1px solid var(--border)",
                borderRadius: 10,
                padding: 8,
                minWidth: 190,
                boxShadow: "0 12px 28px rgba(0,0,0,0.45)",
              }}
            >
              <button
                type="button"
                onClick={handleRecompute}
                disabled={recomputing || refreshing}
                style={{
                  width: "100%",
                  textAlign: "left",
                  padding: "8px 10px",
                  borderRadius: 6,
                  border: "none",
                  background: "transparent",
                  color: "var(--text-primary)",
                  fontSize: 12,
                  cursor: recomputing ? "wait" : "pointer",
                }}
              >
                {recomputing ? "⚙️ Recomputing…" : "⚙️ Recompute Full Pipeline"}
              </button>
              <div style={{ fontSize: 10, color: "var(--text-muted)", padding: "4px 10px" }}>
                Engine: {summary?.llm_enabled ? `Hybrid + ${summary.llm_provider}` : "Local Rules"}
              </div>
            </div>
          )}
        </div>
      </div>

      {/* 1. HERO: Bottom-Line Verdict + 3 Clear Gauges with Explicit Units & Ranges */}
      <div
        data-testid="news-bottom-line-card"
        style={{
          background:
            "linear-gradient(135deg, rgba(15, 23, 42, 0.96) 0%, rgba(17, 24, 39, 0.94) 60%, rgba(30, 41, 59, 0.88) 100%)",
          border: `1px solid ${stance.border}`,
          borderRadius: 14,
          padding: "18px 20px",
          marginBottom: 18,
          boxShadow: "0 10px 28px rgba(0, 0, 0, 0.25)",
        }}
      >
        {/* Verdict & Price Row */}
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-start",
            flexWrap: "wrap",
            gap: 14,
            marginBottom: 14,
          }}
        >
          <div style={{ flex: "1 1 280px" }}>
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap", marginBottom: 8 }}>
              <span
                style={{
                  fontSize: 11,
                  fontWeight: 700,
                  letterSpacing: 0.7,
                  textTransform: "uppercase",
                  color: "var(--text-muted)",
                }}
              >
                Bottom Line ({symbolShort})
              </span>
              <CalcInfoBadge
                size="md"
                title={`Bottom Line Verdict & ${primaryH?.horizon ?? "5d"} Target (${symbolShort})`}
                subtitle="How live physical, news, and market signals are combined into the stance badge and target price."
                rawData={[
                  "48h News Analogs (35% weight): recent high-impact news matched against historical oil price reactions.",
                  "Chokepoint & Tanker Flows (30% weight): Strait of Hormuz, Bab el-Mandeb, and Cape of Good Hope AIS transits + IMF PortWatch daily volumes + Straits.live risk index.",
                  "Dark Fleet & Supply Chain (20% weight): AIS gaps, STS transfers, idle tankers (>48h), and floating storage counts.",
                  "Market Momentum & Macro (15% weight): trailing 3d/7d futures momentum, crack spreads, and trailing 20-day realized daily volatility.",
                ]}
                steps={[
                  {
                    heading: "1. Four-Pillar Composite Score (-100 to +100)",
                    body: "Each pillar z-scores its live raw metrics against trailing baselines, maps them to [-100, +100], and combines them with fixed transparent weights.",
                    formula: "Composite = 0.35 × News + 0.30 × Chokepoints + 0.20 × DarkFleet + 0.15 × Macro/Momentum",
                  },
                  {
                    heading: "2. Expected % Return, Target Price & 1σ Likely Range",
                    body: "The composite score scales with trailing 20d volatility and horizon √days to produce the expected return and target price. The likely range is ±1σ around the target.",
                    formula: "Target = Spot × (1 + expected_return%) | Likely Range = Target ± (1σ_daily × √horizon_days)",
                  },
                  {
                    heading: "3. Actionable Stance Badge",
                    body: "Bullish / Bearish direction sets BUY BIAS or SELL BIAS (appending HIGH VOL when swing risk ≥ 65%). If direction is neutral but Big Swing Risk ≥ 65% or Upside Spike Risk ≥ 60%, stance upgrades to HOLD & HEDGE; otherwise HOLD / WAIT.",
                  },
                ]}
                liveNote={
                  forecast && primaryH
                    ? `Spot $${forecast.current_price_usd?.toFixed(2) ?? "—"} → ${primaryH.horizon} target $${primaryH.predicted_price_usd?.toFixed(2) ?? "—"} (${primaryH.predicted_return_pct >= 0 ? "+" : ""}${primaryH.predicted_return_pct.toFixed(2)}%), direction=${primaryH.direction}, confidence=${Math.round(primaryH.confidence_pct)}%, analog memory=${forecast.analog_memory_size} events.`
                    : null
                }
              />
              <span
                style={{
                  padding: "4px 12px",
                  borderRadius: 999,
                  background: stance.bg,
                  color: stance.color,
                  border: `1px solid ${stance.border}`,
                  fontSize: 13,
                  fontWeight: 800,
                  letterSpacing: 0.3,
                }}
              >
                {stance.badge}
              </span>
            </div>
            <p style={{ fontSize: 13.5, color: "var(--text-primary)", lineHeight: 1.5, margin: 0 }}>
              {stance.reason}
            </p>
          </div>

          {/* Spot -> 5d Target Price Box */}
          {forecast && primaryH && (
            <div
              style={{
                padding: "10px 14px",
                borderRadius: 10,
                background: "rgba(2, 6, 23, 0.55)",
                border: "1px solid rgba(148, 163, 184, 0.16)",
                minWidth: 195,
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 4 }}>
                <span style={{ fontSize: 10.5, color: "var(--text-muted)", textTransform: "uppercase", fontWeight: 600 }}>
                  {symbolShort} {primaryH.horizon} Outlook
                </span>
                <Link href="/market" style={{ fontSize: 11, color: "#38bdf8", textDecoration: "none", fontWeight: 600 }}>
                  Full Model →
                </Link>
              </div>
              <div style={{ display: "flex", alignItems: "baseline", gap: 6, flexWrap: "wrap" }}>
                <span style={{ fontSize: 14, color: "var(--text-secondary)", fontWeight: 600 }}>
                  {forecast.current_price_usd != null ? `$${forecast.current_price_usd.toFixed(2)}` : "—"}
                </span>
                <span style={{ color: "var(--text-muted)", fontSize: 12 }}>→</span>
                <span style={{ fontSize: 19, fontWeight: 800, color: "#f8fafc" }}>
                  {primaryH.predicted_price_usd != null ? `$${primaryH.predicted_price_usd.toFixed(2)}` : "—"}
                </span>
                <span
                  style={{
                    fontSize: 12,
                    fontWeight: 700,
                    color:
                      primaryH.predicted_return_pct > 0.2
                        ? "#34d399"
                        : primaryH.predicted_return_pct < -0.2
                          ? "#f87171"
                          : "#94a3b8",
                  }}
                >
                  ({primaryH.predicted_return_pct >= 0 ? "+" : ""}
                  {primaryH.predicted_return_pct.toFixed(1)}%)
                </span>
              </div>
              {primaryH.price_low_usd != null && primaryH.price_high_usd != null && (
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 2 }}>
                  Likely range: ${primaryH.price_low_usd.toFixed(0)}–${primaryH.price_high_usd.toFixed(0)}
                </div>
              )}
            </div>
          )}
        </div>

        {/* 3 Clear Gauges with Explicit Scales */}
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))",
            gap: 10,
          }}
        >
          {/* Gauge 1: 24h News Pressure (-100 to +100) */}
          <div
            style={{
              padding: "11px 13px",
              borderRadius: 10,
              background: "rgba(2, 6, 23, 0.5)",
              border: "1px solid rgba(148, 163, 184, 0.14)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, fontWeight: 700, color: "var(--text-secondary)" }}>
                24h News Pressure
                <CalcInfoBadge
                  title="24h News Pressure (-100 to +100)"
                  subtitle="Measures net bullish vs. bearish headline weight over the last 24 hours."
                  rawData={[
                    "All deduplicated canonical news_events published in the last 24 hours.",
                    "Each event's effective_direction (-1.0 bearish to +1.0 bullish, from domain rules + optional LLM).",
                    "Each event's prior_rank_score (0–100 importance weight based on severity, source tier, corroboration, chokepoint criticality, and novelty).",
                  ]}
                  steps={[
                    {
                      heading: "1. Importance-Weighted Sum",
                      body: "High-impact stories count more than low-impact chatter. Bullish supply-risk headlines add positive pressure; bearish/easing headlines subtract.",
                      formula: "raw_pressure = Σ (effective_direction × prior_rank_score / 100)",
                    },
                    {
                      heading: "2. Smooth Normalization to [-100, +100]",
                      body: "A hyperbolic tangent maps the unbounded sum onto a readable -100 to +100 gauge so extreme news days saturate cleanly instead of blowing up the scale.",
                      formula: "score = round(tanh(raw_pressure / 4.0) × 100)",
                    },
                    {
                      heading: "3. Regime Label",
                      body: "raw_pressure ≥ +0.4 → Bullish Supply Risk; ≤ -0.4 → Bearish / Easing; in between → Balanced / Neutral.",
                    },
                  ]}
                  liveNote={
                    summary
                      ? `${summary.events_24h} events (${summary.high_impact_events_24h} high-impact) → raw sum = ${summary.net_pressure_24h >= 0 ? "+" : ""}${summary.net_pressure_24h.toFixed(2)} → normalized score = ${pressureScore > 0 ? `+${pressureScore}` : pressureScore}/100 (${summary.pressure_label}).`
                      : null
                  }
                />
              </span>
              <span
                style={{
                  fontSize: 14,
                  fontWeight: 800,
                  color: pressureScore >= 10 ? "#34d399" : pressureScore <= -10 ? "#f87171" : "#cbd5e1",
                }}
              >
                {pressureScore > 0 ? `+${pressureScore}` : pressureScore}{" "}
                <span style={{ fontSize: 10.5, fontWeight: 500, color: "var(--text-muted)" }}>/ 100</span>
              </span>
            </div>
            {/* Diverging -100..+100 Bar */}
            <div
              style={{
                position: "relative",
                height: 6,
                borderRadius: 999,
                background: "rgba(148, 163, 184, 0.18)",
                overflow: "hidden",
                marginBottom: 6,
              }}
            >
              <div
                style={{
                  position: "absolute",
                  left: "50%",
                  top: 0,
                  bottom: 0,
                  width: 1,
                  background: "rgba(255,255,255,0.3)",
                }}
              />
              <div
                style={{
                  position: "absolute",
                  top: 0,
                  bottom: 0,
                  left: pressureScore >= 0 ? "50%" : `${50 - Math.abs(pressureScore) / 2}%`,
                  width: `${Math.abs(pressureScore) / 2}%`,
                  background: pressureScore >= 0 ? "#34d399" : "#f87171",
                  borderRadius: 999,
                }}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)" }}>
              <span>{summary?.pressure_label ?? "Loading…"}</span>
              <span>
                {summary?.events_24h ?? 0} news · {summary?.high_impact_events_24h ?? 0} high
              </span>
            </div>
          </div>

          {/* Gauge 2: Big Swing Risk (0–100%) */}
          <div
            style={{
              padding: "11px 13px",
              borderRadius: 10,
              background: "rgba(2, 6, 23, 0.5)",
              border: "1px solid rgba(148, 163, 184, 0.14)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, fontWeight: 700, color: "var(--text-secondary)" }}>
                Big Swing Risk ({primaryH?.horizon ?? "5d"})
                <CalcInfoBadge
                  title={`Big Swing Risk — HAR-OVX-ML Volatility (${primaryH?.horizon ?? "5d"})`}
                  subtitle="Probability of a large price move in EITHER direction (up or down)."
                  rawData={[
                    "CBOE Crude Oil Volatility Index (^OVX) implied volatility.",
                    "Multi-horizon realized volatility (1-day, 5-day, and 20-day) computed from daily Brent/WTI futures closes.",
                    "Volatility shock ratio (short-term realized vol vs. 20d baseline) & oil_market_snapshots regime features.",
                  ]}
                  steps={[
                    {
                      heading: "1. Walk-Forward HAR-OVX-ML Ensemble",
                      body: "A leak-free expanding-window Logistic Regression + Gradient Boosted Trees ensemble is trained strictly on past dates to predict whether |future return| exceeds the swing threshold.",
                      formula: `P(|return_${primaryH?.horizon ?? "5d"}| ≥ ${volAlert?.threshold_pct ?? "threshold"}%) → 0–100%`,
                    },
                    {
                      heading: "2. Alert States & Model Quality",
                      body: "Probabilities ≥ 75% trigger High Volatility Alert; ≤ 25% signal Calm Regime. Accuracy & ROC-AUC are measured strictly out-of-sample on non-overlapping future windows.",
                    },
                  ]}
                  liveNote={
                    volAlert
                      ? `Live probability ${volAlert.live_prob_pct != null ? `${Math.round(volAlert.live_prob_pct)}%` : "—"} (${volAlert.alert_state}) for ≥ ±${volAlert.threshold_pct ?? "—"}% swing.${volAlert.explanation ? ` ${volAlert.explanation}` : ""}`
                      : null
                  }
                />
              </span>
              <span
                style={{
                  fontSize: 14,
                  fontWeight: 800,
                  color:
                    volAlert?.alert_state === "High Volatility Alert"
                      ? "#fbbf24"
                      : volAlert?.alert_state === "Calm Regime"
                        ? "#34d399"
                        : "#38bdf8",
                }}
              >
                {volAlert?.live_prob_pct != null ? `${Math.round(volAlert.live_prob_pct)}%` : "—"}
              </span>
            </div>
            <div
              style={{
                height: 6,
                borderRadius: 999,
                background: "rgba(148, 163, 184, 0.18)",
                overflow: "hidden",
                marginBottom: 6,
              }}
            >
              <div
                style={{
                  width: `${Math.min(100, Math.max(0, volAlert?.live_prob_pct ?? 0))}%`,
                  height: "100%",
                  background:
                    volAlert?.alert_state === "High Volatility Alert"
                      ? "#fbbf24"
                      : volAlert?.alert_state === "Calm Regime"
                        ? "#34d399"
                        : "#38bdf8",
                  borderRadius: 999,
                }}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)" }}>
              <span>{volAlert?.alert_state ?? (forecastLoading ? "Computing ML…" : "Unavailable")}</span>
              <span>{volAlert?.threshold_pct != null ? `±${volAlert.threshold_pct}% move` : "0–100% chance"}</span>
            </div>
            {volAlert && (volAlert.tier1_accuracy_pct != null || volAlert.indep_accuracy_pct != null || volAlert.roc_auc != null) && (
              <div
                title={volAlert.explanation || "Out-of-sample walk-forward model performance"}
                style={{
                  marginTop: 5,
                  paddingTop: 5,
                  borderTop: "1px solid rgba(148, 163, 184, 0.12)",
                  fontSize: 10.5,
                  color: "var(--text-secondary)",
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 6,
                  flexWrap: "wrap",
                }}
              >
                <span>
                  Model quality:{" "}
                  <strong style={{ color: "#34d399" }}>
                    {volAlert.tier1_accuracy_pct != null
                      ? `${Math.round(volAlert.tier1_accuracy_pct)}% acc`
                      : volAlert.indep_accuracy_pct != null
                        ? `${Math.round(volAlert.indep_accuracy_pct)}% acc`
                        : "—"}
                  </strong>
                  {volAlert.roc_auc != null ? ` · AUC ${volAlert.roc_auc.toFixed(2)}` : ""}
                </span>
                {volAlert.trained_at && (
                  <span style={{ color: "var(--text-muted)" }}>
                    Trained {timeAgoShort(volAlert.trained_at)}
                  </span>
                )}
              </div>
            )}
          </div>

          {/* Gauge 3: Upside Spike Risk (0–100%) */}
          <div
            style={{
              padding: "11px 13px",
              borderRadius: 10,
              background: "rgba(2, 6, 23, 0.5)",
              border: "1px solid rgba(148, 163, 184, 0.14)",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", marginBottom: 6 }}>
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 11.5, fontWeight: 700, color: "var(--text-secondary)" }}>
                Upside Spike Risk ({h3d?.horizon ?? "3d"})
                <CalcInfoBadge
                  title={`Upside Spike Risk — Supply-Shock Radar (${h3d?.horizon ?? "3d"})`}
                  subtitle="Asymmetric probability of a sudden upward price jump driven by physical supply stress."
                  rawData={[
                    "Strait of Hormuz tanker transit anomalies (AIS + IMF PortWatch daily counts).",
                    "Disruption & chokepoint news volume and severity scores.",
                    "Refined product crack spreads (diesel/gasoline vs. crude), tanker equities (FRO, STNG), and futures backwardation.",
                  ]}
                  steps={[
                    {
                      heading: "1. Walk-Forward Supply-Shock Classifier",
                      body: "A non-linear interaction model trained strictly on historical dates estimates the probability that oil jumps upward by at least the spike threshold.",
                      formula: `P(return_${h3d?.horizon ?? "3d"} ≥ +${spikeRadar?.threshold_pct ?? "threshold"}%) → 0–100%`,
                    },
                    {
                      heading: "2. Lift vs. Base Rate",
                      body: "Model quality shows how many times more likely an upside spike is when the radar fires compared to an average day (e.g., 1.8× lift), plus out-of-sample alert precision.",
                    },
                  ]}
                  liveNote={
                    spikeRadar
                      ? `Live spike probability ${spikeRadar.live_spike_prob_pct != null ? `${Math.round(spikeRadar.live_spike_prob_pct)}%` : "—"} (${spikeRadar.alert_state}) for ≥ +${spikeRadar.threshold_pct ?? "—"}% jump.${spikeRadar.explanation ? ` ${spikeRadar.explanation}` : ""}`
                      : null
                  }
                />
              </span>
              <span
                style={{
                  fontSize: 14,
                  fontWeight: 800,
                  color: spikeRadar?.alert_state === "Spike Risk Elevated" ? "#f87171" : "#cbd5e1",
                }}
              >
                {spikeRadar?.live_spike_prob_pct != null ? `${Math.round(spikeRadar.live_spike_prob_pct)}%` : "—"}
              </span>
            </div>
            <div
              style={{
                height: 6,
                borderRadius: 999,
                background: "rgba(148, 163, 184, 0.18)",
                overflow: "hidden",
                marginBottom: 6,
              }}
            >
              <div
                style={{
                  width: `${Math.min(100, Math.max(0, spikeRadar?.live_spike_prob_pct ?? 0))}%`,
                  height: "100%",
                  background: spikeRadar?.alert_state === "Spike Risk Elevated" ? "#f87171" : "#64748b",
                  borderRadius: 999,
                }}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, color: "var(--text-muted)" }}>
              <span>{spikeRadar?.alert_state ?? (forecastLoading ? "Computing ML…" : "Unavailable")}</span>
              <span>{spikeRadar?.threshold_pct != null ? `+${spikeRadar.threshold_pct}% jump` : "0–100% chance"}</span>
            </div>
            {spikeRadar && (spikeRadar.lift_x != null || spikeRadar.alert_precision_pct != null || spikeRadar.roc_auc != null) && (
              <div
                title={spikeRadar.explanation || "Out-of-sample supply-shock spike detector performance"}
                style={{
                  marginTop: 5,
                  paddingTop: 5,
                  borderTop: "1px solid rgba(148, 163, 184, 0.12)",
                  fontSize: 10.5,
                  color: "var(--text-secondary)",
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 6,
                  flexWrap: "wrap",
                }}
              >
                <span>
                  Model quality:{" "}
                  <strong style={{ color: spikeRadar.lift_x != null && spikeRadar.lift_x < 1.05 ? "#fbbf24" : "#38bdf8" }}>
                    {spikeRadar.lift_x != null
                      ? `${spikeRadar.lift_x.toFixed(2)}× lift${spikeRadar.lift_x < 1.05 ? " (weak signal)" : ""}`
                      : spikeRadar.roc_auc != null
                        ? `AUC ${spikeRadar.roc_auc.toFixed(2)}`
                        : "—"}
                  </strong>
                  {spikeRadar.alert_precision_pct != null ? ` · ${Math.round(spikeRadar.alert_precision_pct)}% prec` : ""}
                </span>
                {spikeRadar.trained_at && (
                  <span style={{ color: "var(--text-muted)" }}>
                    Trained {timeAgoShort(spikeRadar.trained_at)}
                  </span>
                )}
              </div>
            )}
          </div>
        </div>

        <div
          style={{
            marginTop: 10,
            fontSize: 10.5,
            color: "var(--text-muted)",
            display: "flex",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: 8,
          }}
        >
          <span>Scales: News Pressure (-100 Bearish to +100 Bullish) · Swing &amp; Spike Risk (0–100% probability).</span>
          <span>Signal summary for research &amp; learning — not financial advice.</span>
        </div>
      </div>

      {/* 1.5 INTERACTIVE PRICE vs. FORECAST TIME-MACHINE & PER-FEATURE SANDBOX */}
      <ForecastReplayChart symbol={symbol} />

      {/* 2. SHORT AI MARKET BRIEF ("What This Means Today") */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid rgba(56, 189, 248, 0.24)",
          borderRadius: 12,
          padding: "16px 18px",
          marginBottom: 20,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 8,
            marginBottom: briefing ? 10 : 4,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <h2 style={{ fontSize: 15, fontWeight: 700, margin: 0 }}>🤖 AI Market Brief — What This Means</h2>
            <CalcInfoBadge
              title="AI Market Brief"
              subtitle="Twice-daily analyst synthesis of news, tanker flows, and market prices."
              rawData={[
                "Last 14 days of ranked news_events and their category impact scores.",
                "Live chokepoint transit counts, dark-fleet / AIS anomaly alerts, and PortWatch tanker volumes.",
                "Latest Brent (BZ=F) and WTI (CL=F) spot prices + Bottom-Line forecast outputs.",
              ]}
              steps={[
                {
                  heading: "1. Context Snapshot Assembly",
                  body: "The backend packages the 14-day structured data snapshot (headlines, physical tanker metrics, and price moves) into a single prompt context.",
                },
                {
                  heading: "2. Scheduled LLM Synthesis (07:00 & 19:00 UTC)",
                  body: "An AI analyst model summarizes the dominant narrative into an executive summary, directional bias (bullish / bearish / neutral / mixed), confidence %, key takeaways, and invalidation watch items.",
                },
              ]}
              liveNote={
                briefing
                  ? `Generated by ${briefing.model_used || "AI analyst"} over a ${briefing.window_days}d window (${briefing.market_bias}${briefing.confidence != null ? `, ${Math.round(briefing.confidence * 100)}% confidence` : ""}).`
                  : null
              }
            />
            {briefing && (
              <span
                style={{
                  padding: "2px 8px",
                  borderRadius: 999,
                  fontSize: 10.5,
                  fontWeight: 700,
                  textTransform: "uppercase",
                  background:
                    briefing.market_bias === "bullish"
                      ? "rgba(16, 185, 129, 0.16)"
                      : briefing.market_bias === "bearish"
                        ? "rgba(239, 68, 68, 0.16)"
                        : "rgba(148, 163, 184, 0.16)",
                  color:
                    briefing.market_bias === "bullish"
                      ? "#34d399"
                      : briefing.market_bias === "bearish"
                        ? "#f87171"
                        : "#cbd5e1",
                }}
              >
                {briefing.market_bias}
                {briefing.confidence !== null ? ` · ${Math.round(briefing.confidence * 100)}%` : ""}
              </span>
            )}
          </div>
          {briefing && (
            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
              Updated {timeAgoShort(briefing.created_at)}
              {forecast?.current_price_usd != null &&
              Date.now() - new Date(briefing.created_at).getTime() > 4 * 3600_000
                ? ` · Live ${symbolShort} $${forecast.current_price_usd.toFixed(2)}`
                : ""}
            </span>
          )}
        </div>

        {briefing ? (
          <div>
            <p style={{ fontSize: 13.5, lineHeight: 1.55, color: "var(--text-primary)", marginBottom: 12 }}>
              {briefing.executive_summary}
            </p>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))",
                gap: 14,
              }}
            >
              {visibleKeyPoints.length > 0 && (
                <div>
                  <div
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      color: "var(--accent-cyan)",
                      textTransform: "uppercase",
                      marginBottom: 6,
                    }}
                  >
                    Key Takeaways
                  </div>
                  <ul
                    style={{
                      paddingLeft: 16,
                      margin: 0,
                      fontSize: 12.5,
                      lineHeight: 1.45,
                      color: "var(--text-secondary)",
                      display: "flex",
                      flexDirection: "column",
                      gap: 6,
                    }}
                  >
                    {visibleKeyPoints.map((pt, idx) => (
                      <li key={idx}>{pt}</li>
                    ))}
                  </ul>
                </div>
              )}
              {visibleWatchItems.length > 0 && (
                <div>
                  <div
                    style={{
                      fontSize: 11,
                      fontWeight: 700,
                      color: "#fbbf24",
                      textTransform: "uppercase",
                      marginBottom: 6,
                    }}
                  >
                    What Would Change This View
                  </div>
                  <ul
                    style={{
                      paddingLeft: 16,
                      margin: 0,
                      fontSize: 12.5,
                      lineHeight: 1.45,
                      color: "var(--text-secondary)",
                      display: "flex",
                      flexDirection: "column",
                      gap: 6,
                    }}
                  >
                    {visibleWatchItems.map((w, idx) => (
                      <li key={idx}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {hiddenBriefCount > 0 && (
              <button
                type="button"
                onClick={() => setShowAllBrief((v) => !v)}
                style={{
                  marginTop: 10,
                  background: "transparent",
                  border: "none",
                  color: "#38bdf8",
                  fontSize: 12,
                  fontWeight: 600,
                  cursor: "pointer",
                  padding: 0,
                }}
              >
                {showAllBrief ? "Show less ▲" : `Show ${hiddenBriefCount} more details ▼`}
              </button>
            )}
          </div>
        ) : (
          <p style={{ fontSize: 12, color: "var(--text-secondary)", margin: 0 }}>
            No AI briefing published yet. Briefings are generated twice daily (07:00 &amp; 19:00 UTC).
          </p>
        )}
      </div>

      {/* 3. MARKET-MOVING NEWS FEED (Primary Learning Surface) */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--border)",
          borderRadius: 12,
          padding: "16px 18px",
          marginBottom: 20,
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            flexWrap: "wrap",
            gap: 10,
            marginBottom: 14,
          }}
        >
          <div>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
              <h2 style={{ fontSize: 16, fontWeight: 700, margin: 0 }}>
                🔥 Top Market-Moving News ({events.length})
              </h2>
              <CalcInfoBadge
                size="md"
                title={`How News Scores, Predictions & Accuracy Are Calculated (${symbolShort})`}
                subtitle="Raw inputs and exact math behind the 0–100 Impact Score, per-news price forecast, and Right/Missed grading."
                rawData={[
                  "Raw articles ingested from RSS / Google News / GDELT, deduplicated and clustered into canonical news_events.",
                  "Market-aligned timestamp (weekend headlines shift to Sunday 22:00 UTC market open) paired with 1h/daily Brent (BZ=F) & WTI (CL=F) futures bars.",
                  "Historical analog memory: prior non-commentary news_events at least 7 days older whose +4h/+24h/+3d/+7d price outcomes already matured before this event (strict anti-leakage).",
                  "Walk-forward category priors (news_impact_priors) used for Empirical Bayes shrinkage when analogs are sparse.",
                ]}
                steps={[
                  {
                    heading: "1. Impact Score (0–100)",
                    body: "Measures headline importance at publication time from domain severity (35 pts), source credibility tier (20 pts), distinct-source corroboration (20 pts), chokepoint criticality (15 pts), and novelty (10 pts), scaled by a recycled-story novelty multiplier.",
                    formula: "Rank = (35·sev + 20·tier + 20·log(1+src)/log(9) + 15·cp + 10·nov) × (0.55 + 0.45·nov)",
                  },
                  {
                    heading: "2. Similarity Matching (Top 12 Past Analogs)",
                    body: "Compares this headline to older matured events using text similarity (TF-IDF unigrams+bigrams cosine, or dense embeddings when available) plus chokepoint Jaccard, entity Jaccard, category match, and direction alignment. Opposite-polarity matches are penalized by ×0.45.",
                    formula: "sim = 0.50·Text + 0.15·Chokepoints + 0.15·Entities + 0.10·Category + 0.10·Direction",
                  },
                  {
                    heading: "3. Expected % Move (sim² Weighted + Empirical Bayes Shrinkage)",
                    body: "Up to 12 analogs above threshold are weighted by sim² so closer matches dominate, then shrunk toward the category historical prior so thin samples don't overfit. Peak horizon maximizes |expected%| × confidence.",
                    formula: "w = Σsim / (Σsim + 2.0) | Expected% = w · mean_sim²(analogs) + (1 − w) · category_prior%",
                  },
                  {
                    heading: "4. Right vs. Missed Grading & Track Record",
                    body: "Once target_at = market_aligned_at + horizon passes, we compare predicted % against actual futures return. If |predicted| ≥ 0.25%, Right = same sign (+/+ or −/−). If |predicted| < 0.25% (Neutral), Right = |actual| < 0.75%. The Past Accuracy badge summarizes graded peak-horizon calls in this view.",
                  },
                ]}
                liveNote={
                  trackRecord
                    ? `Current view (${days}d): ${trackRecord.graded} graded peak-horizon calls · ${trackRecord.hitRatePct}% right · avg ${trackRecord.avgErrPct}% absolute error.`
                    : null
                }
              />
              {trackRecord && (
                <span
                  style={{
                    fontSize: 11,
                    fontWeight: 700,
                    padding: "2px 8px",
                    borderRadius: 999,
                    background: "rgba(56, 189, 248, 0.12)",
                    color: "#7dd3fc",
                    border: "1px solid rgba(56, 189, 248, 0.28)",
                  }}
                >
                  Past {days}d Accuracy: {trackRecord.hitRatePct}% right · avg {trackRecord.avgErrPct}% off (n={trackRecord.graded})
                </span>
              )}
            </div>
            <p style={{ fontSize: 12, color: "var(--text-muted)", margin: "2px 0 0" }}>
              Impact scored 0–100 · Live forecasts show exact target dates; past horizons grade themselves against real prices.
            </p>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <select
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              style={{
                background: "var(--bg-secondary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "6px 10px",
                fontSize: 12,
              }}
            >
              <option value="all">All Categories</option>
              {categoryOptions.map((c) => (
                <option key={c.code} value={c.code}>
                  {c.label}
                </option>
              ))}
            </select>

            <select
              value={chokepointFilter}
              onChange={(e) => setChokepointFilter(e.target.value)}
              style={{
                background: "var(--bg-secondary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "6px 10px",
                fontSize: 12,
              }}
            >
              {CHOKEPOINT_FILTERS.map((cp) => (
                <option key={cp} value={cp}>
                  {cp}
                </option>
              ))}
            </select>

            <select
              value={days}
              onChange={(e) => setDays(Number(e.target.value) as 7 | 14 | 30 | 90)}
              style={{
                background: "var(--bg-secondary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "6px 10px",
                fontSize: 12,
              }}
            >
              <option value={7}>Last 7d</option>
              <option value={14}>Last 14d</option>
              <option value={30}>Last 30d</option>
              <option value={90}>Last 90d</option>
            </select>

            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as "rank" | "recent" | "learned")}
              style={{
                background: "var(--bg-secondary)",
                color: "var(--text-primary)",
                border: "1px solid var(--border)",
                borderRadius: 8,
                padding: "6px 10px",
                fontSize: 12,
              }}
            >
              <option value="rank">Sort: Highest Impact</option>
              <option value="learned">Sort: Biggest Price Move</option>
              <option value="recent">Sort: Most Recent</option>
            </select>
          </div>
        </div>

        {loading ? (
          <div style={{ padding: 28, textAlign: "center", color: "var(--text-muted)" }}>
            Loading market-moving news…
          </div>
        ) : events.length === 0 ? (
          <div style={{ padding: 28, textAlign: "center", color: "var(--text-muted)" }}>
            No matching news events yet. Click <strong>↻ Refresh</strong> above to pull the latest headlines.
          </div>
        ) : (
          <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
            {events.map((ev) => {
              const dir = directionBadge(ev.effective_direction);
              const tier = impactTier(ev.prior_rank_score);
              const isOpen = expandedId === ev.id;
              const activeImpact = symbol === "BZ=F" ? ev.brent_impact : ev.wti_impact;
              return (
                <div
                  key={ev.id}
                  style={{
                    background: "var(--bg-secondary)",
                    border: "1px solid var(--border)",
                    borderRadius: 10,
                    padding: "13px 15px",
                  }}
                >
                  {/* Top Tag Row */}
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      alignItems: "center",
                      gap: 8,
                      flexWrap: "wrap",
                      marginBottom: 7,
                    }}
                  >
                    <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
                      <span
                        title="Event importance score from 0 to 100"
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          background: tier.bg,
                          color: tier.color,
                          border: `1px solid ${tier.border}`,
                          fontSize: 11,
                          fontWeight: 700,
                        }}
                      >
                        {tier.label} · {Math.round(ev.prior_rank_score)}/100
                      </span>
                      <span
                        title="Headline wording tone — historical analog price reaction is shown in the forecast strip below"
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          background: dir.bg,
                          color: dir.color,
                          fontSize: 11,
                          fontWeight: 700,
                        }}
                      >
                        Tone: {dir.label}
                      </span>
                      <span
                        style={{
                          padding: "2px 8px",
                          borderRadius: 999,
                          background: "rgba(59, 130, 246, 0.14)",
                          color: "#93c5fd",
                          fontSize: 11,
                          fontWeight: 600,
                        }}
                      >
                        {ev.event_type_label}
                      </span>
                      {ev.chokepoints.map((cp) => (
                        <span
                          key={cp}
                          style={{
                            padding: "2px 8px",
                            borderRadius: 999,
                            background: "rgba(245, 158, 11, 0.14)",
                            color: "#fbbf24",
                            fontSize: 11,
                          }}
                        >
                          ⚓ {cp}
                        </span>
                      ))}
                    </div>

                    <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                      {timeAgoShort(ev.first_seen_at)} · {ev.distinct_sources} source{ev.distinct_sources === 1 ? "" : "s"}
                    </span>
                  </div>

                  {/* Headline */}
                  <div
                    onClick={() => setExpandedId(isOpen ? null : ev.id)}
                    style={{
                      fontSize: 15,
                      fontWeight: 600,
                      color: "var(--text-primary)",
                      cursor: "pointer",
                      lineHeight: 1.4,
                      marginBottom: ev.prediction ? 9 : 4,
                    }}
                  >
                    {ev.headline}
                  </div>

                  {/* Predicted Oil Impact Strip (Live Forecast vs. Retroactive Check) */}
                  {ev.prediction ? (() => {
                    const pred = ev.prediction;
                    const displayHorizonKey = pred.active_horizon || pred.peak_horizon;
                    const activeHp = pred.horizons[displayHorizonKey] ?? pred.horizons[pred.peak_horizon];
                    const hasActual = activeHp && activeHp.actual_return_pct != null;
                    const isLiveBanner = pred.is_live !== false && !hasActual;
                    const targetLabel = fmtTargetDateTime(activeHp?.target_at);
                    const predRet = activeHp ? activeHp.expected_return_pct : pred.expected_return_pct;
                    const predHorizon = activeHp ? activeHp.horizon : pred.peak_horizon;
                    const predDir =
                      predRet >= 0.25 ? "bullish" : predRet <= -0.25 ? "bearish" : "neutral";
                    return (
                      <div
                        data-testid="event-prediction-banner"
                        style={{
                          padding: "8px 11px",
                          borderRadius: 8,
                          background: hasActual
                            ? activeHp.direction_correct
                              ? "rgba(16, 185, 129, 0.09)"
                              : "rgba(239, 68, 68, 0.09)"
                            : predDir === "bullish"
                              ? "rgba(16, 185, 129, 0.09)"
                              : predDir === "bearish"
                                ? "rgba(239, 68, 68, 0.09)"
                                : "rgba(100, 116, 139, 0.11)",
                          border: hasActual
                            ? activeHp.direction_correct
                              ? "1px solid rgba(16, 185, 129, 0.28)"
                              : "1px solid rgba(239, 68, 68, 0.28)"
                            : predDir === "bullish"
                              ? "1px solid rgba(16, 185, 129, 0.25)"
                              : predDir === "bearish"
                                ? "1px solid rgba(239, 68, 68, 0.25)"
                                : "1px solid rgba(148, 163, 184, 0.2)",
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                          gap: 10,
                          flexWrap: "wrap",
                        }}
                      >
                        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", fontSize: 12.5 }}>
                          {hasActual ? (
                            <span
                              style={{
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "2px 7px",
                                borderRadius: 999,
                                background: activeHp.direction_correct
                                  ? "rgba(16, 185, 129, 0.18)"
                                  : "rgba(239, 68, 68, 0.18)",
                                color: activeHp.direction_correct ? "#34d399" : "#f87171",
                              }}
                            >
                              {activeHp.direction_correct ? "✅ Right" : "❌ Missed"}
                            </span>
                          ) : (
                            <span
                              style={{
                                fontSize: 11,
                                fontWeight: 700,
                                padding: "2px 7px",
                                borderRadius: 999,
                                background: "rgba(56, 189, 248, 0.14)",
                                color: "#38bdf8",
                              }}
                            >
                              {isLiveBanner ? "⏳ Live" : "⏱ Checked"}
                            </span>
                          )}

                          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>Past analogs:</span>
                          <strong
                            style={{
                              color:
                                predDir === "bullish"
                                  ? "#34d399"
                                  : predDir === "bearish"
                                    ? "#f87171"
                                    : "#cbd5e1",
                            }}
                          >
                            {symbolShort}{" "}
                            {predRet >= 0 ? "+" : ""}
                            {predRet.toFixed(2)}% ({predHorizon})
                          </strong>

                          {hasActual && activeHp.actual_return_pct != null && (
                            <span style={{ fontSize: 12, color: "var(--text-primary)", fontWeight: 600 }}>
                              → Actual {activeHp.actual_return_pct >= 0 ? "+" : ""}
                              {activeHp.actual_return_pct.toFixed(2)}%
                              {activeHp.abs_error_pct != null ? (
                                <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                                  {" "}({activeHp.abs_error_pct.toFixed(2)}% diff)
                                </span>
                              ) : null}
                            </span>
                          )}

                          {targetLabel && (
                            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                              · {hasActual || activeHp?.is_matured ? targetLabel : `by ${targetLabel}`}
                            </span>
                          )}

                          <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                            · {activeHp?.analog_count ?? pred.analog_count} analogs
                          </span>

                          <CalcInfoBadge
                            title={`How This Event's ${predHorizon} Forecast Was Calculated`}
                            subtitle={ev.headline}
                            rawData={[
                              `Event category: ${ev.event_type_label} | Rule/effective direction: ${ev.effective_direction >= 0 ? "+" : ""}${ev.effective_direction.toFixed(2)} | Severity: ${ev.effective_severity.toFixed(2)}.`,
                              `Anchor price (t0): ${pred.price_t0 != null ? `$${pred.price_t0.toFixed(2)}` : "unavailable"} at ${fmtTargetDateTime(pred.anchored_at) || "market open"}.`,
                              `Matched ${activeHp?.analog_count ?? pred.analog_count} matured past analogs (≥7d older) via ${pred.similarity_mode === "dense_embedding" ? "Dense Semantic Embeddings + Metadata" : "TF-IDF + Metadata"} (avg match ${Math.round(pred.avg_similarity * 100)}%).`,
                            ]}
                            steps={[
                              {
                                heading: "1. Analog Return Aggregation & Shrinkage",
                                body: `Matched past events are weighted by sim² and blended with the ${ev.event_type_label} historical prior using Empirical Bayes weight Σsim / (Σsim + 2.0).`,
                                formula: `Predicted (${predHorizon}) = ${predRet >= 0 ? "+" : ""}${predRet.toFixed(2)}% | Range: ${activeHp ? `${activeHp.range_low_pct >= 0 ? "+" : ""}${activeHp.range_low_pct.toFixed(2)}% to ${activeHp.range_high_pct >= 0 ? "+" : ""}${activeHp.range_high_pct.toFixed(2)}%` : "—"}`,
                              },
                              {
                                heading: "2. Confidence & Directional Agreement",
                                body: "Confidence combines total analog similarity mass (45%), directional agreement across analogs (35%), and average similarity (20%), capped between 18% and 92%.",
                                formula: `Confidence = ${Math.round(activeHp?.confidence_pct ?? pred.confidence_pct)}%${activeHp?.directional_agreement_pct != null ? ` | Analog agreement = ${Math.round(activeHp.directional_agreement_pct)}%` : ""}`,
                              },
                              {
                                heading: "3. Grading Rule (Right vs. Missed)",
                                body:
                                  Math.abs(predRet) < 0.25
                                    ? "Because |predicted| < 0.25% (Neutral call), this forecast is graded Right if |actual return| < 0.75%."
                                    : "Because |predicted| ≥ 0.25%, this forecast is graded Right if the actual futures return moves in the same direction (same sign).",
                              },
                            ]}
                            liveNote={
                              hasActual && activeHp?.actual_return_pct != null
                                ? `Actual ${symbolShort} move at +${predHorizon}: ${activeHp.actual_return_pct >= 0 ? "+" : ""}${activeHp.actual_return_pct.toFixed(2)}% (${activeHp.abs_error_pct?.toFixed(2) ?? "—"}% abs error) → ${activeHp.direction_correct ? "✅ Right" : "❌ Missed"}.`
                                : `Live forecast awaiting +${predHorizon} maturity (${targetLabel || "pending"}).`
                            }
                          />
                        </div>

                        <button
                          type="button"
                          onClick={() => setExpandedId(isOpen ? null : ev.id)}
                          style={{
                            fontSize: 11.5,
                            color: "#38bdf8",
                            background: "transparent",
                            border: "none",
                            cursor: "pointer",
                            padding: "2px 4px",
                            fontWeight: 600,
                          }}
                        >
                          {isOpen ? "Hide details ▲" : "View analogs ▼"}
                        </button>
                      </div>
                    );
                  })() : (
                    <button
                      type="button"
                      onClick={() => setExpandedId(isOpen ? null : ev.id)}
                      style={{
                        fontSize: 11.5,
                        color: "#38bdf8",
                        background: "transparent",
                        border: "none",
                        cursor: "pointer",
                        padding: 0,
                        fontWeight: 600,
                      }}
                    >
                      {isOpen ? "Hide details ▲" : "View price reaction & sources ▼"}
                    </button>
                  )}

                  {/* Expandable Learning Drawer: Predicted vs Actual Scorecard + Past Analogs + Sources */}
                  {isOpen && (
                    <div
                      style={{
                        marginTop: 12,
                        paddingTop: 12,
                        borderTop: "1px solid var(--border)",
                        fontSize: 12,
                        color: "var(--text-secondary)",
                        display: "flex",
                        flexDirection: "column",
                        gap: 12,
                      }}
                    >
                      {ev.prediction?.narrative && (
                        <div style={{ fontSize: 12.5, color: "var(--text-primary)", lineHeight: 1.45 }}>
                          <strong>Why:</strong> {ev.prediction.narrative}
                          {ev.prediction.anchored_at && (
                            <span style={{ fontSize: 11, color: "var(--text-muted)", marginLeft: 6 }}>
                              (Anchored {fmtTargetDateTime(ev.prediction.anchored_at)}
                              {ev.prediction.price_t0 != null ? ` at $${ev.prediction.price_t0.toFixed(2)}` : ""})
                            </span>
                          )}
                        </div>
                      )}

                      {/* 4-Horizon Predicted vs. Actual Scorecard */}
                      {ev.prediction && Object.keys(ev.prediction.horizons).length > 0 && (
                        <div>
                          <div
                            style={{
                              fontSize: 11,
                              fontWeight: 700,
                              marginBottom: 6,
                              color: "#fbbf24",
                              textTransform: "uppercase",
                              letterSpacing: 0.4,
                            }}
                          >
                            🎯 Predicted vs. Actual Scorecard ({symbolShort})
                          </div>
                          <div style={{ overflowX: "auto" }}>
                            <table
                              style={{
                                width: "100%",
                                borderCollapse: "collapse",
                                fontSize: 11,
                                background: "rgba(15, 23, 42, 0.65)",
                                borderRadius: 6,
                              }}
                            >
                              <thead>
                                <tr style={{ borderBottom: "1px solid var(--border)", color: "var(--text-muted)" }}>
                                  <th style={{ textAlign: "left", padding: "6px 8px" }}>Window</th>
                                  <th style={{ textAlign: "left", padding: "6px 8px" }}>Target Date</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>Predicted</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>Actual</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>Distance</th>
                                  <th style={{ textAlign: "center", padding: "6px 8px" }}>Result</th>
                                </tr>
                              </thead>
                              <tbody>
                                {(["4h", "24h", "3d", "7d"] as const).map((hKey) => {
                                  const hp = ev.prediction?.horizons[hKey];
                                  if (!hp) return null;
                                  const hasAct = hp.actual_return_pct != null;
                                  return (
                                    <tr key={hKey} style={{ borderBottom: "1px solid rgba(148, 163, 184, 0.1)" }}>
                                      <td style={{ padding: "6px 8px", fontWeight: 700, color: "var(--text-primary)" }}>
                                        +{hKey}
                                      </td>
                                      <td style={{ padding: "6px 8px", color: "var(--text-secondary)" }}>
                                        {fmtTargetDateTime(hp.target_at) || "—"}
                                      </td>
                                      <td
                                        style={{
                                          padding: "6px 8px",
                                          textAlign: "right",
                                          fontWeight: 600,
                                          color:
                                            hp.expected_return_pct > 0.1
                                              ? "#34d399"
                                              : hp.expected_return_pct < -0.1
                                                ? "#f87171"
                                                : "#cbd5e1",
                                        }}
                                      >
                                        {hp.expected_return_pct >= 0 ? "+" : ""}
                                        {hp.expected_return_pct.toFixed(2)}%
                                        {hp.predicted_price_usd != null ? (
                                          <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                                            {" "}(${hp.predicted_price_usd.toFixed(2)})
                                          </span>
                                        ) : null}
                                      </td>
                                      <td
                                        style={{
                                          padding: "6px 8px",
                                          textAlign: "right",
                                          fontWeight: 600,
                                          color: !hasAct
                                            ? "var(--text-muted)"
                                            : (hp.actual_return_pct ?? 0) > 0.1
                                              ? "#34d399"
                                              : (hp.actual_return_pct ?? 0) < -0.1
                                                ? "#f87171"
                                                : "#cbd5e1",
                                        }}
                                      >
                                        {hasAct && hp.actual_return_pct != null ? (
                                          <>
                                            {hp.actual_return_pct >= 0 ? "+" : ""}
                                            {hp.actual_return_pct.toFixed(2)}%
                                            {hp.actual_price_usd != null ? (
                                              <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>
                                                {" "}(${hp.actual_price_usd.toFixed(2)})
                                              </span>
                                            ) : null}
                                          </>
                                        ) : hp.is_matured ? (
                                          "No price"
                                        ) : (
                                          "⏳ Pending"
                                        )}
                                      </td>
                                      <td style={{ padding: "6px 8px", textAlign: "right", color: "var(--text-secondary)" }}>
                                        {hp.abs_error_pct != null ? `${hp.abs_error_pct.toFixed(2)}%` : "—"}
                                      </td>
                                      <td style={{ padding: "6px 8px", textAlign: "center", fontWeight: 700 }}>
                                        {hasAct ? (
                                          hp.direction_correct ? (
                                            <span style={{ color: "#34d399" }}>✅ Right</span>
                                          ) : (
                                            <span style={{ color: "#f87171" }}>❌ Missed</span>
                                          )
                                        ) : hp.is_matured ? (
                                          <span style={{ color: "var(--text-muted)" }}>—</span>
                                        ) : (
                                          <span style={{ color: "#38bdf8" }}>⏳ Live</span>
                                        )}
                                      </td>
                                    </tr>
                                  );
                                })}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}

                      {ev.prediction && ev.prediction.analogs.length > 0 && (
                        <div>
                          <div
                            style={{
                              fontSize: 11,
                              fontWeight: 700,
                              marginBottom: 6,
                              color: "#38bdf8",
                              textTransform: "uppercase",
                              letterSpacing: 0.4,
                            }}
                          >
                            🧠 Similar Past Events &amp; Actual {symbolShort} Moves
                          </div>
                          <div style={{ overflowX: "auto" }}>
                            <table
                              style={{
                                width: "100%",
                                borderCollapse: "collapse",
                                fontSize: 11,
                                background: "rgba(15, 23, 42, 0.65)",
                                borderRadius: 6,
                              }}
                            >
                              <thead>
                                <tr style={{ borderBottom: "1px solid var(--border)", color: "var(--text-muted)" }}>
                                  <th style={{ textAlign: "left", padding: "6px 8px" }}>Match</th>
                                  <th style={{ textAlign: "left", padding: "6px 8px" }}>Past Event</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>+4h</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>+24h</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>+3d</th>
                                  <th style={{ textAlign: "right", padding: "6px 8px" }}>+7d</th>
                                </tr>
                              </thead>
                              <tbody>
                                {ev.prediction.analogs.map((an) => (
                                  <tr
                                    key={an.event_id}
                                    style={{ borderBottom: "1px solid rgba(148, 163, 184, 0.1)" }}
                                  >
                                    <td style={{ padding: "6px 8px", fontWeight: 700, color: "#38bdf8" }}>
                                      {Math.round(an.similarity * 100)}%
                                    </td>
                                    <td style={{ padding: "6px 8px", color: "var(--text-primary)" }}>
                                      <div>{an.headline}</div>
                                      <div style={{ fontSize: 10, color: "var(--text-muted)" }}>
                                        {new Date(an.first_seen_at).toLocaleDateString()} · {an.event_type_label}
                                      </div>
                                    </td>
                                    {[an.ret_4h_pct, an.ret_24h_pct, an.ret_3d_pct, an.ret_7d_pct].map(
                                      (val, i) => (
                                        <td
                                          key={i}
                                          style={{
                                            padding: "6px 8px",
                                            textAlign: "right",
                                            fontWeight: 600,
                                            color:
                                              val === null
                                                ? "var(--text-muted)"
                                                : val > 0.1
                                                  ? "#34d399"
                                                  : val < -0.1
                                                    ? "#f87171"
                                                    : "#cbd5e1",
                                          }}
                                        >
                                          {val === null ? "—" : `${val >= 0 ? "+" : ""}${val.toFixed(2)}%`}
                                        </td>
                                      )
                                    )}
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      )}

                      <div>
                        <div style={{ fontSize: 11, fontWeight: 600, marginBottom: 6, color: "var(--text-muted)" }}>
                          Actual {symbolShort} Price Reaction Around This Event:
                        </div>
                        <ReactionStrip impact={activeImpact} label={`${symbolShort}:`} />
                      </div>

                      {ev.llm_rationale && (
                        <p style={{ margin: 0, color: "#ddd6fe" }}>
                          <strong>Analyst Note:</strong> {ev.llm_rationale}
                          {ev.llm_estimated_mbpd ? ` (~${ev.llm_estimated_mbpd} mb/d at risk)` : ""}
                        </p>
                      )}

                      {ev.articles.length > 0 && (
                        <div>
                          <div style={{ fontSize: 11, fontWeight: 600, marginBottom: 4, color: "var(--text-muted)" }}>
                            Sources:
                          </div>
                          <ul style={{ paddingLeft: 16, margin: 0, display: "flex", flexDirection: "column", gap: 4 }}>
                            {ev.articles.map((a) => (
                              <li key={a.id}>
                                <a
                                  href={a.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  style={{ color: "#38bdf8", textDecoration: "none" }}
                                >
                                  [{a.source}] {a.title}
                                </a>
                              </li>
                            ))}
                          </ul>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* 4. COLLAPSIBLE HISTORICAL PLAYBOOK (Learned Price-Impact Matrix) */}
      <div
        style={{
          background: "var(--bg-card)",
          border: "1px solid var(--border)",
          borderRadius: 12,
          padding: "14px 18px",
        }}
      >
        <div
          style={{
            width: "100%",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            gap: 12,
          }}
        >
          <div style={{ flex: 1, minWidth: 0 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap", fontSize: 15, fontWeight: 700 }}>
              <button
                type="button"
                onClick={() => setShowPlaybook((v) => !v)}
                aria-expanded={showPlaybook}
                style={{
                  background: "transparent",
                  border: "none",
                  cursor: "pointer",
                  textAlign: "left",
                  padding: 0,
                  color: "var(--text-primary)",
                  fontSize: "inherit",
                  fontWeight: "inherit",
                }}
              >
                📊 Historical Playbook — Which News Categories Move {symbolShort} Most?
              </button>
              <CalcInfoBadge
                size="md"
                title={`Historical Playbook — Learned Price-Impact Matrix (${symbolShort})`}
                subtitle="How each category × time-window cell, peak window, and persistence label is calculated."
                rawData={[
                  "All historical canonical news_events grouped by event_type category.",
                  "Hourly & daily Brent (BZ=F) / WTI (CL=F) futures bars aligned to each event's market_aligned_at (t0) across -24h, -4h, +1h, +4h, +24h, +3d, +7d, and +14d.",
                  "Trailing 20-day realized daily volatility (vol_20d) at t0 for z-score normalization.",
                ]}
                steps={[
                  {
                    heading: "1. Per-Event Return & Volatility-Normalized Z-Score",
                    body: "For each horizon h, we measure the log-return from t0 and divide by expected volatility √(h/24) × vol_20d so calm and volatile regimes are comparable.",
                    formula: "ret_h = ln(P_{t0+h} / P_{t0}) | z_h = ret_h / (vol_20d × √(h / 24))",
                  },
                  {
                    heading: "2. Empirical Bayes Shrunk Weight & Peak Window",
                    body: "Each cell reports average % return, directional win rate (fraction of directional events matching expected sign), and sample count n. Peak Window picks the post-event horizon with the largest |shrunk_weight| so tiny samples don't dominate.",
                    formula: "shrunk_weight = (n / (n + 15)) × mean_z",
                  },
                  {
                    heading: "3. Pattern (Persistence Label)",
                    body: "Compares the +7d z-score to the +4h (or +24h) baseline: ratio ≥ 1.15 → Compounds, ≥ 0.45 → Persists, otherwise Mean-reverts (or Learning if n < 3).",
                  },
                ]}
                liveNote={
                  matrix?.as_of_date
                    ? `Latest walk-forward snapshot: ${matrix.as_of_date} across ${matrix.rows.length} event categories.`
                    : null
                }
              />
            </div>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 2 }}>
              {summary?.strongest_learned_driver?.peak_horizon
                ? `Strongest historical mover: ${summary.strongest_learned_driver.event_type_label} (${fmtPct(summary.strongest_learned_driver.peak_mean_ret_pct)} typical peak at ${HORIZON_LABELS[summary.strongest_learned_driver.peak_horizon] ?? summary.strongest_learned_driver.peak_horizon})`
                : "See average oil price moves from -24h to +14d after each type of headline."}
            </div>
          </div>
          <button
            type="button"
            onClick={() => setShowPlaybook((v) => !v)}
            aria-expanded={showPlaybook}
            style={{
              fontSize: 12,
              fontWeight: 600,
              color: "#38bdf8",
              flexShrink: 0,
              padding: "5px 10px",
              borderRadius: 8,
              background: "rgba(56, 189, 248, 0.1)",
              border: "1px solid rgba(56, 189, 248, 0.25)",
              cursor: "pointer",
            }}
          >
            {showPlaybook ? "Hide ▲" : "Explore ▼"}
          </button>
        </div>

        {showPlaybook && (
          <div style={{ marginTop: 14, paddingTop: 12, borderTop: "1px solid var(--border)" }}>
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                flexWrap: "wrap",
                gap: 8,
                marginBottom: 10,
                fontSize: 12,
                color: "var(--text-secondary)",
              }}
            >
              <span>
                Each cell shows average <strong>{symbolShort} % return</strong> and historical directional win rate. Click any row to filter the news feed above.
              </span>
              {matrix?.as_of_date && (
                <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
                  Data as of {matrix.as_of_date}
                </span>
              )}
            </div>

            <div style={{ overflowX: "auto" }}>
              <table style={{ width: "100%", borderCollapse: "separate", borderSpacing: "4px 4px", fontSize: 12 }}>
                <thead>
                  <tr style={{ color: "var(--text-muted)", textAlign: "left" }}>
                    <th style={{ padding: "6px 8px" }}>Event Category</th>
                    <th style={{ padding: "6px 8px", textAlign: "center" }}>Peak Window</th>
                    <th style={{ padding: "6px 8px", textAlign: "center" }}>Pattern</th>
                    {(matrix?.horizon_order ?? ["pre_24h", "pre_4h", "1h", "4h", "24h", "3d", "7d", "14d"]).map((h) => (
                      <th key={h} style={{ padding: "6px 8px", textAlign: "center", minWidth: 70 }}>
                        {HORIZON_LABELS[h] ?? h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {(matrix?.rows ?? []).map((row) => {
                    const isSelected = categoryFilter === row.event_type;
                    return (
                      <tr
                        key={row.event_type}
                        onClick={() => setCategoryFilter(isSelected ? "all" : row.event_type)}
                        style={{
                          cursor: "pointer",
                          background: isSelected ? "rgba(6, 182, 212, 0.12)" : "transparent",
                        }}
                      >
                        <td style={{ padding: "8px 10px", fontWeight: 600 }}>
                          <div>{row.event_type_label}</div>
                          <div style={{ fontSize: 10, color: "var(--text-muted)" }}>
                            {row.total_events} event{row.total_events === 1 ? "" : "s"}
                          </div>
                        </td>
                        <td style={{ padding: "8px 8px", textAlign: "center" }}>
                          {row.peak_horizon ? (
                            <span
                              style={{
                                padding: "3px 8px",
                                borderRadius: 999,
                                background: "rgba(6, 182, 212, 0.18)",
                                color: "#22d3ee",
                                fontWeight: 700,
                                fontSize: 11,
                              }}
                            >
                              {HORIZON_LABELS[row.peak_horizon] ?? row.peak_horizon}
                            </span>
                          ) : (
                            <span style={{ color: "var(--text-muted)" }}>—</span>
                          )}
                        </td>
                        <td style={{ padding: "8px 8px", textAlign: "center", fontSize: 11, color: "var(--text-secondary)" }}>
                          {row.persistence_label}
                        </td>
                        {(matrix?.horizon_order ?? []).map((h) => {
                          const cell = row.horizons[h];
                          const isPeak = row.peak_horizon === h;
                          return (
                            <td
                              key={h}
                              title={
                                cell && cell.sample_count > 0
                                  ? `n=${cell.sample_count}, avg=${fmtPct(cell.mean_ret_pct)}, win rate=${cell.hit_rate_pct ?? "—"}%`
                                  : "No matured observations yet"
                              }
                              style={{
                                padding: "7px 6px",
                                textAlign: "center",
                                borderRadius: 6,
                                background: cellBgForZ(cell),
                                border: isPeak ? "1px solid #22d3ee" : "1px solid rgba(255,255,255,0.04)",
                              }}
                            >
                              {cell && cell.sample_count > 0 ? (
                                <>
                                  <div style={{ fontWeight: 700, color: "#f8fafc" }}>
                                    {fmtPct(cell.mean_ret_pct)}
                                  </div>
                                  <div style={{ fontSize: 10, color: "rgba(241,245,249,0.75)" }}>
                                    {cell.hit_rate_pct !== null ? `${Math.round(cell.hit_rate_pct)}%` : "—"} · n={cell.sample_count}
                                  </div>
                                </>
                              ) : (
                                <span style={{ color: "var(--text-muted)", fontSize: 11 }}>—</span>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
