"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import CalcInfoBadge from "@/components/CalcInfoBadge";
import NewsPressureCard from "@/components/NewsPressureCard";
import SimilarEventsHistory from "@/components/similar-events/SimilarEventsHistory";
import SimilarEventsTable from "@/components/similar-events/SimilarEventsTable";
import AdminKeyPrompt from "@/components/admin/AdminKeyPrompt";
import { useAdminKey } from "@/components/admin/useAdminKey";
import { startAdminJob } from "@/lib/api";
import { groupNearDuplicateStories } from "@/lib/newsGrouping";
import { formatMove, HISTORY_WINDOW, sharedScalePct } from "@/lib/similarEvents";
import { getApiUrl } from "@/lib/config";
import type {
  AIMarketBriefingResponse,
  EventPriceReaction,
  HorizonStatCell,
  ImpactMatrixResponse,
  NewsEventResponse,
  NewsSummaryResponse,
  SimilarPastEvents,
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

function similarEventsInputs(similar: SimilarPastEvents): string[] {
  const history = similar.horizons[HISTORY_WINDOW]?.history;
  const startPrice = similar.price_t0 != null ? `$${similar.price_t0.toFixed(2)}` : "unknown";
  return [
    `Price at the start of this event: ${startPrice}, ${fmtTargetDateTime(similar.anchored_at) || "time unknown"}.`,
    ...(history
      ? [
          `${history.event_count} similar past events with a known price 3 days later. They started on ${history.event_day_count} different days.`,
          `We show figures from ${history.min_event_days} different days on, as headlines of one day saw the same price move.`,
        ]
      : []),
  ];
}

function thisTimeNote(similar: SimilarPastEvents, oilName: string): string | null {
  const actualPct = similar.horizons[HISTORY_WINDOW]?.actual_return_pct;
  return actualPct != null ? `${oilName} moved ${formatMove(actualPct)} in the 3 days after this event.` : null;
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

const NEWS_PREVIEW_CARDS = 10;

export default function NewsIntelligencePage() {
  const [summary, setSummary] = useState<NewsSummaryResponse | null>(null);
  const [matrix, setMatrix] = useState<ImpactMatrixResponse | null>(null);
  const [events, setEvents] = useState<NewsEventResponse[]>([]);
  const [showAllEvents, setShowAllEvents] = useState(false);
  // Undefined: not loaded. Null: no briefing yet
  const [briefing, setBriefing] = useState<AIMarketBriefingResponse | null | undefined>(undefined);
  const [symbol, setSymbol] = useState<"BZ=F" | "CL=F">("BZ=F");
  const [days, setDays] = useState<7 | 14 | 30 | 90>(14);
  const [categoryFilter, setCategoryFilter] = useState<string>("all");
  const [chokepointFilter, setChokepointFilter] = useState<string>("All Chokepoints");
  const [sortBy, setSortBy] = useState<"rank" | "recent" | "learned">("rank");
  const [expandedId, setExpandedId] = useState<number | null>(null);
  const [showAllBrief, setShowAllBrief] = useState<boolean>(false);
  const [showPlaybook, setShowPlaybook] = useState<boolean>(false);
  const [showAdminMenu, setShowAdminMenu] = useState<boolean>(false);
  const admin = useAdminKey();
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [recomputing, setRecomputing] = useState<boolean>(false);

  const loadData = useCallback(async () => {
    const API = getApiUrl();
    try {
      const evParams = new URLSearchParams({
        days: String(days),
        sort_by: sortBy,
        symbol,
        include_similar_events: "true",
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

  const handleRefresh = async () => {
    setRefreshing(true);
    await loadData();
    setRefreshing(false);
  };

  const handleRecompute = () => {
    setShowAdminMenu(false);
    void admin.runWithKey(async (adminKey) => {
      setRecomputing(true);
      try {
        await startAdminJob("/api/news/recompute?recalculate_snapshots=true", adminKey);
        await loadData();
      } finally {
        setRecomputing(false);
      }
    });
  };

  const categoryOptions = useMemo(() => {
    if (!matrix) return [];
    return matrix.rows.map((r) => ({ code: r.event_type, label: r.event_type_label }));
  }, [matrix]);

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

  // Near-duplicate headlines fold into one story card (see lib/newsGrouping.ts)
  const stories = useMemo(() => groupNearDuplicateStories(events), [events]);

  const historyScalePct = useMemo(() => sharedScalePct(events.map((ev) => ev.similar_events)), [events]);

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
            📰 Oil News
          </h1>
          <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
            Oil headlines, and what the oil price did after similar news in the past.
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
            title="Load the latest news"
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

      <AdminKeyPrompt admin={admin} />

      {/* 1. What the headlines say, in one gauge */}
      <NewsPressureCard summary={summary} loading={loading} />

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
            <h2 style={{ fontSize: 15, fontWeight: 700, margin: 0 }}>🤖 AI Market Brief</h2>
            <CalcInfoBadge
              title="AI Market Brief"
              subtitle="A summary by AI, twice a day, of the news, the tankers and the oil price so far."
              rawData={[
                "Last 14 days of ranked news_events and their category impact scores.",
                "Live chokepoint transit counts, dark-fleet / AIS anomaly alerts, and PortWatch tanker volumes.",
                "Latest Brent (BZ=F) and WTI (CL=F) prices, and the chance of a big move from the Market page.",
              ]}
              steps={[
                {
                  heading: "1. Context Snapshot Assembly",
                  body: "The backend packages the 14-day structured data snapshot (headlines, physical tanker metrics, and price moves) into a single prompt context.",
                },
                {
                  heading: "2. Written by AI (about 07:20 and 19:20 UTC)",
                  body: "An AI model writes a summary, the main points and what to watch. It is told to give no price forecast of its own.",
                },
              ]}
              liveNote={
                briefing
                  ? `Generated by ${briefing.model_used || "AI analyst"} from the data of the last ${briefing.window_days} days.`
                  : null
              }
            />
          </div>
          {briefing && (
            <span style={{ fontSize: 11, color: "var(--text-muted)" }}>
              Updated {timeAgoShort(briefing.created_at)}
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
                    What to Watch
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
          <p data-testid="briefing-pending" style={{ fontSize: 13, color: "var(--text-secondary)", margin: 0 }}>
            {loading
              ? "Loading the briefing…"
              : briefing === null
                ? "A new briefing is on its way. We write one twice a day, at about 07:20 and 19:20 UTC."
                : "The briefing could not be loaded right now."}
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
                🔥 Top Market-Moving News ({stories.length})
              </h2>
              <CalcInfoBadge
                size="md"
                title={`News scores and similar past events (${symbolShort})`}
                subtitle="The 0–100 impact score, and what the oil price did after similar past events."
                rawData={[
                  "Raw articles ingested from RSS / Google News / GDELT, deduplicated and clustered into canonical news_events.",
                  "Market-aligned timestamp (weekend headlines shift to Sunday 22:00 UTC market open) paired with 1h/daily Brent (BZ=F) & WTI (CL=F) futures bars.",
                  "Past events: news at least 7 days older than the headline, with a known price 4 hours, 24 hours, 3 days or 7 days later. Opinion pieces are left out.",
                ]}
                steps={[
                  {
                    heading: "1. Impact Score (0–100)",
                    body: "Measures headline importance at publication time from domain severity (35 pts), source credibility tier (20 pts), distinct-source corroboration (20 pts), chokepoint criticality (15 pts), and novelty (10 pts), scaled by a recycled-story novelty multiplier.",
                    formula: "Rank = (35·sev + 20·tier + 20·log(1+src)/log(9) + 15·cp + 10·nov) × (0.55 + 0.45·nov)",
                  },
                  {
                    heading: "2. Similar past events (at most 12)",
                    body: "Compares this headline to older events using text similarity (TF-IDF unigrams+bigrams cosine, or dense embeddings when available) plus chokepoint Jaccard, entity Jaccard, category match, and direction alignment. Opposite-polarity matches are penalized by ×0.45.",
                    formula: "sim = 0.50·Text + 0.15·Chokepoints + 0.15·Entities + 0.10·Category + 0.10·Direction",
                  },
                  {
                    heading: "3. What the oil price did after them",
                    body: "The median is the middle one of the real price moves, and the range runs from the lowest to the highest. Every event counts the same. The bars show 3 days and all use the same scale.",
                  },
                  {
                    heading: "4. This is history, not a forecast",
                    body: "We have not shown that similar past events tell where the price goes next. With too few similar events we show no figure.",
                  },
                ]}
              />
            </div>
            <p style={{ fontSize: 12, color: "var(--text-muted)", margin: "2px 0 0" }}>
              Impact scored 0–100 · Below each headline: what {symbolShort} did after similar past events.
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
            {(showAllEvents ? stories : stories.slice(0, NEWS_PREVIEW_CARDS)).map(({ lead: ev, duplicates }) => {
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
                        title="Headline wording tone — what the price did after similar past events is shown below"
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
                      marginBottom: ev.similar_events ? 9 : 4,
                    }}
                  >
                    {ev.headline}
                  </div>
                  {duplicates.length > 0 && (
                    <div
                      data-testid="story-duplicates"
                      title={duplicates.map((d) => d.headline).join("\n")}
                      style={{ fontSize: 11.5, color: "var(--text-muted)", marginTop: -4, marginBottom: 8 }}
                    >
                      Also reported as: “{duplicates[0].headline}”
                      {duplicates.length > 1 ? ` and ${duplicates.length - 1} more` : ""}
                    </div>
                  )}

                  {/* What the oil price did after similar past events */}
                  {ev.similar_events ? (
                    <div
                      style={{
                        padding: "8px 11px",
                        borderRadius: 8,
                        background: "rgba(100, 116, 139, 0.11)",
                        border: "1px solid rgba(148, 163, 184, 0.2)",
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: 10,
                        flexWrap: "wrap",
                      }}
                    >
                      <div style={{ display: "flex", alignItems: "flex-start", gap: 8, flex: "0 1 320px", minWidth: 0 }}>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <SimilarEventsHistory
                            similar={ev.similar_events}
                            oilName={symbolShort}
                            scalePct={historyScalePct}
                          />
                        </div>
                        <CalcInfoBadge
                          title={`${symbolShort} after similar events`}
                          subtitle={ev.headline}
                          rawData={similarEventsInputs(ev.similar_events)}
                          steps={[
                            {
                              heading: "Median and range",
                              body: "The middle, the lowest and the highest of the real price moves. Every event counts the same.",
                            },
                            {
                              heading: "This is history, not a forecast",
                              body: "We have not shown that similar past events tell where the price goes next.",
                            },
                          ]}
                          liveNote={thisTimeNote(ev.similar_events, symbolShort)}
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
                        {isOpen ? "Hide details ▲" : "View similar events ▼"}
                      </button>
                    </div>
                  ) : (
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

                  {/* Details: similar past events, the move after this event, and sources */}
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
                      {ev.similar_events && <SimilarEventsTable similar={ev.similar_events} oilName={symbolShort} />}

                      {ev.similar_events && ev.similar_events.analogs.length > 0 && (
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
                            🧠 Closest Past Events &amp; Actual {symbolShort} Moves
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
                                {ev.similar_events.analogs.map((an) => (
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
            {stories.length > NEWS_PREVIEW_CARDS && (
              <button
                type="button"
                data-testid="news-events-toggle"
                onClick={() => setShowAllEvents((v) => !v)}
                style={{
                  alignSelf: "center",
                  padding: "6px 14px",
                  fontSize: 12,
                  fontWeight: 600,
                  borderRadius: 6,
                  cursor: "pointer",
                  border: "1px solid var(--border)",
                  background: "transparent",
                  color: "var(--accent-cyan)",
                }}
              >
                {showAllEvents ? `Show top ${NEWS_PREVIEW_CARDS} ▲` : `Show all ${stories.length} stories ▼`}
              </button>
            )}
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
