"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getApiUrl } from "@/lib/config";
import type {
  ActorItem,
  ActorRef,
  StatementAnomaly,
  StatementItem,
  StatementListResponse,
  StatementSummaryResponse,
} from "@/lib/types";

const ScatterChart = dynamic(() => import("recharts").then((m) => m.ScatterChart), { ssr: false });
const Scatter = dynamic(() => import("recharts").then((m) => m.Scatter), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const TOPICS = ["shipping", "sanctions", "military", "nuclear", "production", "prices", "trade", "diplomacy", "general"];
const RANGES = [7, 30, 90, 365];

const HOSTILE = "#f87171";
const FRIENDLY = "#34d399";
const NEUTRAL = "#94a3b8";

const KIND_STYLE: Record<string, { label: string; color: string }> = {
  stance_flip: { label: "⇄ Stance flip", color: "#f59e0b" },
  new_target: { label: "🆕 New target", color: "#38bdf8" },
  burst: { label: "📈 Burst", color: "#a855f7" },
};

const controlStyle: React.CSSProperties = {
  background: "var(--bg-secondary)",
  color: "var(--text-primary)",
  border: "1px solid var(--border)",
  borderRadius: 6,
  padding: "6px 10px",
  fontSize: 12,
};

function stanceColor(s: number): string {
  if (s <= -0.25) return HOSTILE;
  if (s >= 0.25) return FRIENDLY;
  return NEUTRAL;
}

function stanceLabel(s: number): string {
  if (s <= -0.6) return "Hostile";
  if (s <= -0.25) return "Critical";
  if (s >= 0.6) return "Conciliatory";
  if (s >= 0.25) return "Positive";
  return "Neutral";
}

function fmtWhen(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return d.toLocaleString(undefined, { month: "short", day: "numeric", year: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}

function StanceChip({ stance }: { stance: number }) {
  const c = stanceColor(stance);
  return (
    <span
      title={`Stance ${stance >= 0 ? "+" : ""}${stance.toFixed(2)} (-1 hostile … +1 conciliatory)`}
      style={{ color: c, background: `${c}22`, border: `1px solid ${c}55`, borderRadius: 999, padding: "1px 8px", fontSize: 11, fontWeight: 600, whiteSpace: "nowrap" }}
    >
      {stanceLabel(stance)} {stance >= 0 ? "+" : ""}
      {stance.toFixed(2)}
    </span>
  );
}

function Who({ speaker, target }: { speaker: ActorRef | null; target: ActorRef | null }) {
  return (
    <span style={{ fontWeight: 600, color: "var(--text-primary)" }}>
      {speaker?.name ?? "Many speakers"}
      <span style={{ color: "var(--text-muted)", margin: "0 6px" }}>→</span>
      {target?.name ?? <span style={{ color: "var(--text-muted)", fontWeight: 400 }}>(no target)</span>}
    </span>
  );
}

function Quote({ st }: { st: StatementItem }) {
  const text = st.is_direct_quote ? `“${st.quote}”` : st.quote;
  return (
    <span style={{ fontStyle: st.is_direct_quote ? "italic" : "normal", color: "var(--text-primary)" }}>
      {st.source_url ? (
        <a href={st.source_url} target="_blank" rel="noopener noreferrer" style={{ color: "inherit", textDecoration: "none" }}>
          {text}
        </a>
      ) : (
        text
      )}
    </span>
  );
}

function SideOfFlip({ label, st }: { label: string; st: StatementItem }) {
  return (
    <div style={{ flex: "1 1 220px", minWidth: 0, background: "var(--bg-secondary)", border: "1px solid var(--border)", borderRadius: 8, padding: 10 }}>
      <div style={{ display: "flex", justifyContent: "space-between", gap: 8, marginBottom: 6, fontSize: 11, color: "var(--text-secondary)" }}>
        <span>
          {label} · {fmtWhen(st.said_at)}
        </span>
        <StanceChip stance={st.stance} />
      </div>
      <div style={{ fontSize: 13, lineHeight: 1.4 }}>
        <Quote st={st} />
      </div>
      {st.source_name && <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 4 }}>{st.source_name}</div>}
    </div>
  );
}

function AnomalyCard({ a, onFocus }: { a: StatementAnomaly; onFocus: (speaker: string | null, target: string | null) => void }) {
  const k = KIND_STYLE[a.kind] ?? { label: a.kind, color: NEUTRAL };
  return (
    <div data-testid="statement-anomaly" style={{ border: `1px solid ${k.color}55`, borderLeft: `3px solid ${k.color}`, borderRadius: 10, padding: 12, background: "var(--bg-card)" }}>
      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10, marginBottom: 8 }}>
        <span style={{ color: k.color, fontSize: 12, fontWeight: 700 }}>{k.label}</span>
        <Who speaker={a.speaker} target={a.target} />
        {a.topic && <span style={{ fontSize: 11, color: "var(--text-muted)" }}>#{a.topic}</span>}
        <span style={{ marginLeft: "auto", fontSize: 11, color: "var(--text-secondary)" }}>
          {fmtWhen(a.detected_at)} · severity {(a.severity * 100).toFixed(0)}
        </span>
      </div>
      <div style={{ fontSize: 12, color: "var(--text-secondary)", marginBottom: a.before || a.after ? 8 : 0 }}>{a.description}</div>
      {(a.before || a.after) && (
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "stretch" }}>
          {a.before && <SideOfFlip label="Said" st={a.before} />}
          {a.before && a.after && <div style={{ alignSelf: "center", color: k.color, fontSize: 18 }}>→</div>}
          {a.after && <SideOfFlip label={a.before ? "Then said" : "Said"} st={a.after} />}
        </div>
      )}
      <button
        type="button"
        onClick={() => onFocus(a.speaker?.slug ?? null, a.target?.slug ?? null)}
        style={{ ...controlStyle, marginTop: 8, padding: "3px 10px", fontSize: 11, cursor: "pointer" }}
      >
        Show full history
      </button>
    </div>
  );
}

interface ChartPoint {
  t: number;
  stance: number;
  st: StatementItem;
}

function TimelineTooltip({ active, payload }: { active?: boolean; payload?: { payload: ChartPoint }[] }) {
  if (!active || !payload?.length) return null;
  const st = payload[0].payload.st;
  return (
    <div style={{ background: "#0f172a", border: "1px solid var(--border)", borderRadius: 8, padding: 10, maxWidth: 340, fontSize: 12 }}>
      <div style={{ marginBottom: 4 }}>
        <Who speaker={st.speaker} target={st.target} />
      </div>
      <div style={{ color: "var(--text-secondary)", marginBottom: 6 }}>
        {fmtWhen(st.said_at)} · #{st.topic}
      </div>
      <div style={{ marginBottom: 6 }}>{st.is_direct_quote ? `“${st.quote}”` : st.quote}</div>
      <StanceChip stance={st.stance} />
    </div>
  );
}

function StanceTimeline({ items }: { items: StatementItem[] }) {
  const series = useMemo(() => {
    const pts = items.map((st) => ({ t: Date.parse(st.said_at), stance: st.stance, st }));
    return {
      hostile: pts.filter((p) => p.stance <= -0.25),
      neutral: pts.filter((p) => p.stance > -0.25 && p.stance < 0.25),
      friendly: pts.filter((p) => p.stance >= 0.25),
    };
  }, [items]);
  return (
    <div style={{ width: "100%", height: 240 }}>
      <ResponsiveContainer>
        <ScatterChart margin={{ top: 10, right: 16, bottom: 4, left: -10 }}>
          <CartesianGrid stroke="#1e293b" strokeDasharray="3 3" />
          <XAxis
            dataKey="t"
            type="number"
            domain={["dataMin", "dataMax"]}
            scale="time"
            tick={{ fill: "#94a3b8", fontSize: 11 }}
            tickFormatter={(v: number) => new Date(v).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
          />
          <YAxis dataKey="stance" type="number" domain={[-1, 1]} ticks={[-1, -0.5, 0, 0.5, 1]} tick={{ fill: "#94a3b8", fontSize: 11 }} />
          <ReferenceLine y={0} stroke="#475569" />
          <RechartsTooltip content={<TimelineTooltip />} cursor={{ strokeDasharray: "3 3" }} />
          <Scatter name="Hostile" data={series.hostile} fill={HOSTILE} isAnimationActive={false} />
          <Scatter name="Neutral" data={series.neutral} fill={NEUTRAL} isAnimationActive={false} />
          <Scatter name="Conciliatory" data={series.friendly} fill={FRIENDLY} isAnimationActive={false} />
        </ScatterChart>
      </ResponsiveContainer>
    </div>
  );
}

export default function StatementsPage() {
  const [actors, setActors] = useState<ActorItem[]>([]);
  const [summary, setSummary] = useState<StatementSummaryResponse | null>(null);
  const [list, setList] = useState<StatementListResponse | null>(null);
  const [anomalies, setAnomalies] = useState<StatementAnomaly[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [speaker, setSpeaker] = useState("");
  const [target, setTarget] = useState("");
  const [topic, setTopic] = useState("");
  const [days, setDays] = useState(30);
  const [qInput, setQInput] = useState("");
  const [q, setQ] = useState("");

  // Debounce free-text search
  useEffect(() => {
    const id = setTimeout(() => setQ(qInput.trim()), 350);
    return () => clearTimeout(id);
  }, [qInput]);

  useEffect(() => {
    const API = getApiUrl();
    fetch(`${API}/api/statements/actors?active_only=true`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setActors(Array.isArray(d) ? d : []))
      .catch(() => setActors([]));
  }, []);

  useEffect(() => {
    const API = getApiUrl();
    fetch(`${API}/api/statements/summary?days=${days}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setSummary(d))
      .catch(() => setSummary(null));
  }, [days]);

  useEffect(() => {
    const API = getApiUrl();
    const params = new URLSearchParams({ days: String(days), limit: "200" });
    if (speaker) params.set("speaker", speaker);
    if (target) params.set("target", target);
    if (topic) params.set("topic", topic);
    if (q) params.set("q", q);
    const anomalyParams = new URLSearchParams({ days: String(Math.min(days, 365)) });
    if (speaker) anomalyParams.set("speaker", speaker);
    if (target) anomalyParams.set("target", target);

    setLoading(true);
    setError(null);
    Promise.all([
      fetch(`${API}/api/statements?${params}`).then((r) => {
        if (!r.ok) throw new Error(`API error ${r.status}`);
        return r.json();
      }),
      fetch(`${API}/api/statements/anomalies?${anomalyParams}`).then((r) => (r.ok ? r.json() : [])),
    ])
      .then(([l, a]) => {
        setList(l);
        setAnomalies(Array.isArray(a) ? a : []);
      })
      .catch((e: Error) => {
        setError(e.message);
        setList(null);
        setAnomalies([]);
      })
      .finally(() => setLoading(false));
  }, [speaker, target, topic, q, days]);

  const focus = (s: string | null, t: string | null) => {
    setSpeaker(s ?? "");
    setTarget(t ?? "");
    setTopic("");
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const items = list?.items ?? [];
  const actorOptions = (
    <>
      {actors.map((a) => (
        <option key={a.slug} value={a.slug}>
          {a.name}
        </option>
      ))}
    </>
  );
  const flips = anomalies.filter((a) => a.kind === "stance_flip").length;

  return (
    <>
      <div className="page-header">
        <h2>🗣️ Statements</h2>
        <p>Who said what about whom: public statements by leaders, governments and oil institutions, extracted from free news sources, with sudden changes of tone flagged</p>
      </div>

      <div className="page-body">
        <div className="stats-grid animate-in" style={{ marginBottom: 20 }}>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-cyan)" } as React.CSSProperties}>
            <div className="stat-card-label">Statements ({days}d)</div>
            <div className="stat-card-value" data-testid="kpi-statements">{summary ? summary.total.toLocaleString() : "—"}</div>
            <div className="stat-card-sub">{summary ? `${summary.last_24h} in the last 24h` : "Loading…"}</div>
            <div className="stat-card-icon">🗣️</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-amber)" } as React.CSSProperties}>
            <div className="stat-card-label">Anomalies (30d)</div>
            <div className="stat-card-value">{summary ? summary.anomalies : "—"}</div>
            <div className="stat-card-sub">Stance flips, new targets, bursts</div>
            <div className="stat-card-icon">⚠️</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-purple)" } as React.CSSProperties}>
            <div className="stat-card-label">Top pair</div>
            <div className="stat-card-value" style={{ fontSize: 18 }}>
              {summary?.top_pairs[0] ? `${summary.top_pairs[0].speaker.name} → ${summary.top_pairs[0].target.name}` : "—"}
            </div>
            <div className="stat-card-sub">{summary?.top_pairs[0] ? `${summary.top_pairs[0].count} statements` : "No pairs yet"}</div>
            <div className="stat-card-icon">🎯</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-blue)" } as React.CSSProperties}>
            <div className="stat-card-label">Articles waiting</div>
            <div className="stat-card-value">{summary ? summary.pending_articles.toLocaleString() : "—"}</div>
            <div className="stat-card-sub">Not yet read by the extractor</div>
            <div className="stat-card-icon">📰</div>
          </div>
        </div>

        {/* Filters */}
        <div className="panel" style={{ marginBottom: 20 }}>
          <div className="panel-body" style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <label style={{ fontSize: 12, color: "var(--text-secondary)" }}>Who</label>
            <select aria-label="Speaker" value={speaker} onChange={(e) => setSpeaker(e.target.value)} style={controlStyle}>
              <option value="">Anyone</option>
              {actorOptions}
            </select>
            <button
              type="button"
              aria-label="Swap speaker and target"
              title="Swap: what did the other side say?"
              onClick={() => {
                setSpeaker(target);
                setTarget(speaker);
              }}
              style={{ ...controlStyle, cursor: "pointer" }}
            >
              ⇄
            </button>
            <label style={{ fontSize: 12, color: "var(--text-secondary)" }}>said about</label>
            <select aria-label="Target" value={target} onChange={(e) => setTarget(e.target.value)} style={controlStyle}>
              <option value="">Anyone / anything</option>
              {actorOptions}
            </select>
            <select aria-label="Topic" value={topic} onChange={(e) => setTopic(e.target.value)} style={controlStyle}>
              <option value="">All topics</option>
              {TOPICS.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <input
              type="text"
              aria-label="Search quotes"
              placeholder="Search quotes…"
              value={qInput}
              onChange={(e) => setQInput(e.target.value)}
              style={{ ...controlStyle, minWidth: 160 }}
            />
            <div style={{ display: "flex", gap: 4, marginLeft: "auto" }}>
              {RANGES.map((d) => (
                <button
                  key={d}
                  type="button"
                  onClick={() => setDays(d)}
                  style={{
                    ...controlStyle,
                    cursor: "pointer",
                    padding: "4px 10px",
                    borderColor: d === days ? "var(--accent-cyan)" : "var(--border)",
                    color: d === days ? "var(--accent-cyan)" : "var(--text-secondary)",
                  }}
                >
                  {d === 365 ? "1y" : `${d}d`}
                </button>
              ))}
            </div>
          </div>
        </div>

        {error && (
          <div className="panel" style={{ marginBottom: 20, borderColor: "var(--accent-red)" }}>
            <div className="panel-body" style={{ color: HOSTILE, fontSize: 13 }}>Could not load statements: {error}</div>
          </div>
        )}

        {/* Anomalies */}
        <div className="panel" style={{ marginBottom: 20 }}>
          <div className="panel-header">
            <h3>⚠️ Anomalies — said one thing, then another</h3>
            <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
              {anomalies.length} found · {flips} stance flip{flips === 1 ? "" : "s"}
            </span>
          </div>
          <div className="panel-body" style={{ display: "grid", gap: 10 }}>
            {loading && anomalies.length === 0 ? (
              <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>Loading…</div>
            ) : anomalies.length === 0 ? (
              <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>No anomalies for this selection.</div>
            ) : (
              anomalies.slice(0, 12).map((a, i) => <AnomalyCard key={`${a.kind}-${a.detected_at}-${i}`} a={a} onFocus={focus} />)
            )}
          </div>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: 20, marginBottom: 20 }}>
          {/* Timeline */}
          <div className="panel" style={{ flex: "2 1 460px", minWidth: 0 }}>
            <div className="panel-header">
              <h3>Tone over time{speaker || target ? "" : " (all statements)"}</h3>
              <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>-1 hostile · 0 neutral · +1 conciliatory</span>
            </div>
            <div className="panel-body">
              {items.length > 0 ? (
                <StanceTimeline items={items} />
              ) : (
                <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>{loading ? "Loading…" : "No statements to plot."}</div>
              )}
            </div>
          </div>

          {/* Top pairs */}
          <div className="panel" style={{ flex: "1 1 280px", minWidth: 0 }}>
            <div className="panel-header">
              <h3>Most talked-about pairs</h3>
            </div>
            <div className="panel-body" style={{ display: "grid", gap: 6 }}>
              {(summary?.top_pairs ?? []).length === 0 && <div style={{ fontSize: 13, color: "var(--text-secondary)" }}>No pairs yet.</div>}
              {(summary?.top_pairs ?? []).map((p) => (
                <button
                  key={`${p.speaker.slug}-${p.target.slug}`}
                  type="button"
                  onClick={() => focus(p.speaker.slug, p.target.slug)}
                  style={{ ...controlStyle, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, cursor: "pointer", textAlign: "left" }}
                >
                  <Who speaker={p.speaker} target={p.target} />
                  <span style={{ display: "flex", gap: 6, alignItems: "center" }}>
                    <span style={{ color: "var(--text-secondary)" }}>{p.count}</span>
                    <StanceChip stance={p.avg_stance} />
                  </span>
                </button>
              ))}
            </div>
          </div>
        </div>

        {/* Statement table */}
        <div className="panel">
          <div className="panel-header">
            <h3>Statements</h3>
            <span style={{ fontSize: 11, color: "var(--text-secondary)" }} data-testid="statements-total">
              {list ? `${list.total.toLocaleString()} total${list.total > items.length ? ` · showing ${items.length}` : ""}` : ""}
            </span>
          </div>
          <div style={{ overflowX: "auto" }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Who → about</th>
                  <th>Statement</th>
                  <th>Topic</th>
                  <th>Tone</th>
                  <th>Source</th>
                </tr>
              </thead>
              <tbody>
                {items.map((st) => (
                  <tr key={st.id} data-testid="statement-row">
                    <td style={{ whiteSpace: "nowrap", fontSize: 12 }}>{fmtWhen(st.said_at)}</td>
                    <td style={{ fontSize: 12, minWidth: 160 }}>
                      <Who speaker={st.speaker} target={st.target} />
                    </td>
                    <td style={{ fontSize: 13, minWidth: 280, lineHeight: 1.4 }}>
                      <Quote st={st} />
                    </td>
                    <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>#{st.topic}</td>
                    <td>
                      <StanceChip stance={st.stance} />
                    </td>
                    <td style={{ fontSize: 11, color: "var(--text-secondary)", whiteSpace: "nowrap" }}>
                      {st.source_url ? (
                        <a href={st.source_url} target="_blank" rel="noopener noreferrer" style={{ color: "var(--accent-cyan)" }}>
                          {st.source_name || "link"}
                        </a>
                      ) : (
                        st.source_name || "—"
                      )}
                      {st.mention_count > 1 && <span title="Same quote in other outlets the same day"> · ×{st.mention_count}</span>}
                      {st.extraction_method === "llm" && <span title="Extracted by the optional LLM pass"> · AI</span>}
                    </td>
                  </tr>
                ))}
                {!loading && items.length === 0 && (
                  <tr>
                    <td colSpan={6} style={{ textAlign: "center", color: "var(--text-secondary)", padding: 24 }}>
                      No statements match. Statements are pulled from news headlines every 15 minutes.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </>
  );
}
