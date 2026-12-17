"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getApiUrl } from "@/lib/config";
import type {
  ActorItem,
  ActorRef,
  StatementAnomaly,
  StatementChannel,
  StatementDomain,
  StatementItem,
  StatementListResponse,
  StatementSummaryResponse,
  StatementCandidate,
} from "@/lib/types";

const ScatterChart = dynamic(() => import("recharts").then((m) => m.ScatterChart), { ssr: false });
const Scatter = dynamic(() => import("recharts").then((m) => m.Scatter), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const RANGES = [7, 30, 90, 365, 1825];
const rangeLabel = (d: number) => (d >= 365 ? `${Math.round(d / 365)}y` : `${d}d`);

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

const NARRATIVE_COLOR: Record<string, string> = {
  threat: "#ef4444",
  accusation: "#f97316",
  criticism: "#f87171",
  denial: "#a78bfa",
  warning: "#f59e0b",
  demand: "#38bdf8",
  promise: "#22d3ee",
  praise: "#34d399",
  conciliation: "#10b981",
};

function NarrativeBadge({ narrative, label }: { narrative: string; label?: string }) {
  const c = NARRATIVE_COLOR[narrative] ?? NEUTRAL;
  return (
    <span
      data-testid="narrative-badge"
      title="What the statement does (from its speech verb and words)"
      style={{ fontSize: 11, padding: "2px 8px", borderRadius: 10, border: `1px solid ${c}`, color: c, whiteSpace: "nowrap" }}
    >
      {label ?? narrative}
    </span>
  );
}

const SENSE_STYLE: Record<string, { label: string; color: string }> = {
  negative: { label: "Negative", color: HOSTILE },
  neutral: { label: "Neutral", color: NEUTRAL },
  positive: { label: "Positive", color: FRIENDLY },
};

function SenseChip({ st }: { st: StatementItem }) {
  if (!st.sentiment_label) return null;
  const s = SENSE_STYLE[st.sentiment_label] ?? SENSE_STYLE.neutral;
  const score = st.sentiment ?? 0;
  const how = st.sense_method && st.sense_method !== "rules" ? `model ${st.sense_method}` : "word lists";
  return (
    <span
      data-testid="sense-chip"
      title={`Sentiment of the sentence ${score >= 0 ? "+" : ""}${score.toFixed(2)} (${how})`}
      style={{ fontSize: 11, color: s.color, whiteSpace: "nowrap" }}
    >
      ● {s.label}
    </span>
  );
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

// Curly quotes mirror badly in right-to-left text; Hebrew uses straight ones.
function quoted(st: StatementItem): string {
  if (!st.is_direct_quote) return st.quote;
  return st.language === "he" ? `"${st.quote}"` : `“${st.quote}”`;
}

function Quote({ st }: { st: StatementItem }) {
  const text = quoted(st);
  return (
    <span dir="auto" lang={st.language} style={{ fontStyle: st.is_direct_quote && st.language !== "he" ? "italic" : "normal", color: "var(--text-primary)", unicodeBidi: "plaintext" }}>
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

function ago(iso: string | null): string {
  if (!iso) return "never";
  const mins = Math.max(0, Math.round((Date.now() - Date.parse(iso)) / 60000));
  if (mins < 60) return `${mins}m ago`;
  if (mins < 48 * 60) return `${Math.round(mins / 60)}h ago`;
  return `${Math.round(mins / 1440)}d ago`;
}

// People found by title in Hebrew headlines ("ח"כ X") who are not in the lists yet.
// Nothing about them is stored as a statement until someone approves them here.
function CandidateRow({ c, onDone }: { c: StatementCandidate; onDone: (msg: string) => void }) {
  const [name, setName] = useState(c.name);
  const [nameEn, setNameEn] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const variants = Object.entries(c.name_variants).sort((a, b) => b[1] - a[1]);
  const titles = Object.keys(c.titles).join(" · ");

  const act = async (action: "approve" | "decline") => {
    setBusy(true);
    setErr(null);
    try {
      const r = await fetch(`${getApiUrl()}/api/statements/candidates/${c.id}/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: action === "approve" ? JSON.stringify({ name, name_en: nameEn || null }) : undefined,
      });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(d.detail || `API error ${r.status}`);
      onDone(
        action === "approve"
          ? `Added ${nameEn || name}: ${d.statements} statement${d.statements === 1 ? "" : "s"} from ${d.articles_reread} article${d.articles_reread === 1 ? "" : "s"}`
          : `Declined ${name}`,
      );
    } catch (e) {
      setErr((e as Error).message);
      setBusy(false);
    }
  };

  return (
    <tr data-testid="statement-candidate">
      <td style={{ fontSize: 12, minWidth: 220 }}>
        <input
          aria-label={`Hebrew name for ${c.name}`}
          dir="rtl"
          value={name}
          onChange={(e) => setName(e.target.value)}
          style={{ ...controlStyle, width: "100%", fontWeight: 600 }}
        />
        <input
          aria-label={`English name for ${c.name} (optional)`}
          placeholder="English name (optional)"
          value={nameEn}
          onChange={(e) => setNameEn(e.target.value)}
          style={{ ...controlStyle, width: "100%", marginTop: 4 }}
        />
        <div style={{ color: "var(--text-muted)", fontSize: 11, marginTop: 4 }} dir="auto">
          {titles}
          {variants.length > 1 && <> · seen as {variants.map(([v, n]) => `${v} (${n})`).join(", ")}</>}
        </div>
      </td>
      <td style={{ fontSize: 13, fontWeight: 600, textAlign: "center" }}>{c.sightings}</td>
      <td style={{ fontSize: 12, maxWidth: 520 }}>
        {c.examples.map((ex) => (
          <div key={ex.url} dir="auto" style={{ marginBottom: 4, whiteSpace: "normal" }}>
            <a href={ex.url} target="_blank" rel="noreferrer" style={{ color: "var(--text-primary)" }}>
              {ex.title}
            </a>{" "}
            <span style={{ color: "var(--text-muted)", fontSize: 11 }}>
              {ex.source_name} · {new Date(ex.published_at).toLocaleDateString()}
            </span>
          </div>
        ))}
      </td>
      <td style={{ whiteSpace: "nowrap" }}>
        <button
          type="button"
          disabled={busy || !name.trim()}
          onClick={() => act("approve")}
          style={{ ...controlStyle, cursor: "pointer", color: FRIENDLY, borderColor: FRIENDLY, marginRight: 6 }}
        >
          ✓ Approve
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => act("decline")}
          style={{ ...controlStyle, cursor: "pointer", color: HOSTILE, borderColor: HOSTILE }}
        >
          ✕ Decline
        </button>
        {err && <div style={{ color: HOSTILE, fontSize: 11, maxWidth: 220, whiteSpace: "normal", marginTop: 4 }}>{err}</div>}
      </td>
    </tr>
  );
}

function CandidatesPanel({ domain, onChanged }: { domain: string; onChanged: () => void }) {
  const [items, setItems] = useState<StatementCandidate[]>([]);
  const [note, setNote] = useState<string | null>(null);
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const qs = domain ? `?domain=${encodeURIComponent(domain)}` : "";
    fetch(`${getApiUrl()}/api/statements/candidates${qs}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setItems(Array.isArray(d) ? d : []))
      .catch(() => setItems([]));
  }, [domain, reload]);

  if (items.length === 0 && !note) return null;
  return (
    <div className="panel" style={{ marginBottom: 20 }} data-testid="candidates-panel">
      <div className="panel-header">
        <h3>🧑‍⚖️ People to review — found by title, not in the list yet</h3>
        <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
          {items.length} waiting · nothing is stored about them until approved
        </span>
      </div>
      {note && (
        <div className="panel-body" style={{ fontSize: 12, color: FRIENDLY, paddingBottom: 0 }} role="status">
          {note}
        </div>
      )}
      {items.length > 0 && (
        <div style={{ overflowX: "auto" }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Name (fix if needed)</th>
                <th>Seen</th>
                <th>Where</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {items.map((c) => (
                <CandidateRow
                  key={c.id}
                  c={c}
                  onDone={(msg) => {
                    setNote(msg);
                    setItems((prev) => prev.filter((x) => x.id !== c.id));
                    setReload((n) => n + 1);
                    onChanged();
                  }}
                />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

function ChannelsPanel({ channels, domains }: { channels: StatementChannel[]; domains: StatementDomain[] }) {
  const domainName = (k: string) => domains.find((d) => d.key === k)?.name ?? k;
  return (
    <div className="panel" style={{ marginTop: 20 }}>
      <div className="panel-header">
        <h3>📡 News channels</h3>
        <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
          Add channels in <code>backend/app/statements/config/channels.toml</code>
        </span>
      </div>
      <div style={{ overflowX: "auto" }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>Channel</th>
              <th>Type</th>
              <th>Domains</th>
              <th>Last fetch</th>
              <th>Items</th>
              <th>Statements</th>
            </tr>
          </thead>
          <tbody>
            {channels.map((c) => {
              const color = !c.enabled ? NEUTRAL : c.last_status === "error" ? HOSTILE : c.last_status === "ok" ? FRIENDLY : NEUTRAL;
              const label = !c.enabled ? (c.in_config ? "paused" : "removed") : c.last_status ?? "pending";
              return (
                <tr key={c.key} data-testid="statement-channel">
                  <td style={{ fontSize: 12 }}>
                    <div dir="auto" style={{ fontWeight: 600, color: "var(--text-primary)" }}>{c.name}</div>
                    <div style={{ color: "var(--text-muted)", fontSize: 11 }}>
                      {c.key} · {c.language}
                    </div>
                  </td>
                  <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>{c.kind}</td>
                  <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>{c.domains.map(domainName).join(", ")}</td>
                  <td style={{ fontSize: 12 }}>
                    <span style={{ color, fontWeight: 600 }}>● {label}</span>{" "}
                    <span style={{ color: "var(--text-secondary)" }}>{ago(c.last_fetched_at)}</span>
                    {c.last_status === "error" && c.last_error && (
                      <div style={{ color: HOSTILE, fontSize: 11, maxWidth: 360, whiteSpace: "normal" }}>{c.last_error}</div>
                    )}
                  </td>
                  <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>{c.items_total.toLocaleString()}</td>
                  <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>{c.statement_count.toLocaleString()}</td>
                </tr>
              );
            })}
            {channels.length === 0 && (
              <tr>
                <td colSpan={6} style={{ textAlign: "center", color: "var(--text-secondary)", padding: 20 }}>
                  No channels yet. The worker registers channels.toml on its first run.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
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
      <div dir="auto" style={{ marginBottom: 6, unicodeBidi: "plaintext" }}>{quoted(st)}</div>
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
  const [domains, setDomains] = useState<StatementDomain[]>([]);
  const [domain, setDomain] = useState("");
  const [channels, setChannels] = useState<StatementChannel[]>([]);
  const [actors, setActors] = useState<ActorItem[]>([]);
  const [summary, setSummary] = useState<StatementSummaryResponse | null>(null);
  const [list, setList] = useState<StatementListResponse | null>(null);
  const [anomalies, setAnomalies] = useState<StatementAnomaly[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [speaker, setSpeaker] = useState("");
  const [target, setTarget] = useState("");
  const [topic, setTopic] = useState("");
  const [narrative, setNarrative] = useState("");
  const [sense, setSense] = useState("");
  const [days, setDays] = useState(30);
  const [refreshKey, setRefreshKey] = useState(0); // bumped after approving a person
  // A custom From/To range (YYYY-MM-DD) replaces the day buttons, e.g. to look at May 2021.
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const custom = Boolean(startDate);
  const rangeQs = custom
    ? `start=${startDate}${endDate ? `&end=${endDate}` : ""}`
    : `days=${days}`;
  // Anomalies compare against the 180 days before, so the day buttons cap them at a year.
  const anomalyRangeQs = custom ? rangeQs : `days=${Math.min(days, 365)}`;
  const rangeText = custom ? `${startDate} – ${endDate || "today"}` : rangeLabel(days);
  const chooseDays = (d: number) => {
    setDays(d);
    setStartDate("");
    setEndDate("");
  };
  const [qInput, setQInput] = useState("");
  const [q, setQ] = useState("");

  // Debounce free-text search
  useEffect(() => {
    const id = setTimeout(() => setQ(qInput.trim()), 350);
    return () => clearTimeout(id);
  }, [qInput]);

  useEffect(() => {
    const API = getApiUrl();
    fetch(`${API}/api/statements/domains`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setDomains(Array.isArray(d) ? d : []))
      .catch(() => setDomains([]));
  }, []);

  // A new domain starts a new question: clear the who/about/topic filters.
  const chooseDomain = (key: string) => {
    setDomain(key);
    setSpeaker("");
    setTarget("");
    setTopic("");
    setNarrative("");
  };
  const domainQs = domain ? `&domain=${encodeURIComponent(domain)}` : "";

  useEffect(() => {
    const API = getApiUrl();
    fetch(`${API}/api/statements/actors?active_only=true${domainQs}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setActors(Array.isArray(d) ? d : []))
      .catch(() => setActors([]));
    fetch(`${API}/api/statements/channels?${domainQs.slice(1)}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((d) => setChannels(Array.isArray(d) ? d : []))
      .catch(() => setChannels([]));
  }, [domainQs, refreshKey]);

  useEffect(() => {
    const API = getApiUrl();
    fetch(`${API}/api/statements/summary?${rangeQs}${domainQs}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => setSummary(d))
      .catch(() => setSummary(null));
  }, [rangeQs, domainQs, refreshKey]);

  const topics = useMemo(() => {
    const pool = domain ? domains.filter((d) => d.key === domain) : domains;
    const set = new Set<string>();
    pool.forEach((d) => d.topics.forEach((t) => set.add(t)));
    set.delete("general");
    return [...Array.from(set).sort(), "general"];
  }, [domains, domain]);

  const narrativeLabels = useMemo(() => {
    const pool = domain ? domains.filter((d) => d.key === domain) : domains;
    const m = new Map<string, string>();
    pool.forEach((d) => (d.narratives ?? []).forEach((n) => m.set(n.key, n.label)));
    return m;
  }, [domains, domain]);

  useEffect(() => {
    const API = getApiUrl();
    const params = new URLSearchParams(`${rangeQs}&limit=200`);
    if (domain) params.set("domain", domain);
    if (speaker) params.set("speaker", speaker);
    if (target) params.set("target", target);
    if (topic) params.set("topic", topic);
    if (narrative) params.set("narrative", narrative);
    if (sense) params.set("sentiment", sense);
    if (q) params.set("q", q);
    const anomalyParams = new URLSearchParams(anomalyRangeQs);
    if (domain) anomalyParams.set("domain", domain);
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
  }, [domain, speaker, target, topic, narrative, sense, q, rangeQs, anomalyRangeQs, refreshKey]);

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
        <p>Who said what about whom: public statements extracted from free news channels, grouped by domain, with sudden changes of tone flagged</p>
      </div>

      <div className="page-body">
        <div role="tablist" aria-label="Domain" style={{ display: "flex", flexWrap: "wrap", gap: 8, marginBottom: 16 }}>
          {[{ key: "", name: "All domains", statement_count: domains.reduce((n, d) => n + d.statement_count, 0), description: "Everything from every channel" }, ...domains].map((d) => {
            const active = d.key === domain;
            return (
              <button
                key={d.key || "all"}
                type="button"
                role="tab"
                aria-selected={active}
                title={d.description}
                onClick={() => chooseDomain(d.key)}
                style={{
                  ...controlStyle,
                  cursor: "pointer",
                  padding: "6px 14px",
                  fontSize: 13,
                  fontWeight: 600,
                  borderColor: active ? "var(--accent-cyan)" : "var(--border)",
                  color: active ? "var(--accent-cyan)" : "var(--text-secondary)",
                  background: active ? "rgba(6, 182, 212, 0.12)" : "var(--bg-secondary)",
                }}
              >
                {d.name} <span style={{ opacity: 0.7, fontWeight: 400 }}>· {d.statement_count.toLocaleString()}</span>
              </button>
            );
          })}
        </div>

        <div className="stats-grid animate-in" style={{ marginBottom: 20 }}>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-cyan)" } as React.CSSProperties}>
            <div className="stat-card-label">Statements ({rangeText})</div>
            <div className="stat-card-value" data-testid="kpi-statements">{summary ? summary.total.toLocaleString() : "—"}</div>
            <div className="stat-card-sub">{summary ? (custom ? `${summary.days} days selected` : `${summary.last_24h} in the last 24h`) : "Loading…"}</div>
            <div className="stat-card-icon">🗣️</div>
          </div>
          <div className="stat-card" style={{ "--card-accent": "var(--accent-amber)" } as React.CSSProperties}>
            <div className="stat-card-label">{custom ? "Anomalies (last 30d of range)" : "Anomalies (30d)"}</div>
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
              {topics.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <select aria-label="Narrative" value={narrative} onChange={(e) => setNarrative(e.target.value)} style={controlStyle}>
              <option value="">All narratives</option>
              {Array.from(narrativeLabels.entries()).map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
            </select>
            <select aria-label="Sentiment" value={sense} onChange={(e) => setSense(e.target.value)} style={controlStyle}>
              <option value="">Any sentiment</option>
              <option value="negative">Negative</option>
              <option value="neutral">Neutral</option>
              <option value="positive">Positive</option>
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
                  onClick={() => chooseDays(d)}
                  style={{
                    ...controlStyle,
                    cursor: "pointer",
                    padding: "4px 10px",
                    borderColor: !custom && d === days ? "var(--accent-cyan)" : "var(--border)",
                    color: !custom && d === days ? "var(--accent-cyan)" : "var(--text-secondary)",
                  }}
                >
                  {rangeLabel(d)}
                </button>
              ))}
            </div>
            <div style={{ display: "flex", gap: 4, alignItems: "center" }}>
              <input
                type="date"
                aria-label="From date"
                value={startDate}
                min="2015-02-18"
                max={endDate || undefined}
                onChange={(e) => setStartDate(e.target.value)}
                style={{
                  ...controlStyle,
                  borderColor: custom ? "var(--accent-cyan)" : "var(--border)",
                  colorScheme: "dark",
                }}
              />
              <span style={{ color: "var(--text-secondary)", fontSize: 12 }}>to</span>
              <input
                type="date"
                aria-label="To date"
                value={endDate}
                min={startDate || "2015-02-18"}
                onChange={(e) => setEndDate(e.target.value)}
                style={{
                  ...controlStyle,
                  borderColor: custom ? "var(--accent-cyan)" : "var(--border)",
                  colorScheme: "dark",
                }}
              />
            </div>
          </div>
        </div>

        {error && (
          <div className="panel" style={{ marginBottom: 20, borderColor: "var(--accent-red)" }}>
            <div className="panel-body" style={{ color: HOSTILE, fontSize: 13 }}>Could not load statements: {error}</div>
          </div>
        )}

        <CandidatesPanel domain={domain} onChanged={() => setRefreshKey((n) => n + 1)} />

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

        {/* Narratives */}
        {(summary?.narratives ?? []).length > 0 && (
          <div className="panel" style={{ marginBottom: 20 }} data-testid="narratives-panel">
            <div className="panel-header">
              <h3>What they are doing</h3>
              <span style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                {(summary?.sentiments ?? [])
                  .map((x) => `${x.count.toLocaleString()} ${x.label}`)
                  .join(" · ")}
              </span>
            </div>
            <div className="panel-body" style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
              {(summary?.narratives ?? []).map((n) => {
                const on = narrative === n.narrative;
                return (
                  <button
                    key={n.narrative}
                    type="button"
                    aria-pressed={on}
                    title={`Average sentiment ${n.avg_sentiment >= 0 ? "+" : ""}${n.avg_sentiment.toFixed(2)} · click to filter`}
                    onClick={() => setNarrative(on ? "" : n.narrative)}
                    style={{
                      ...controlStyle,
                      cursor: "pointer",
                      display: "flex",
                      gap: 6,
                      alignItems: "center",
                      borderColor: on ? "var(--accent-cyan)" : "var(--border)",
                    }}
                  >
                    <NarrativeBadge narrative={n.narrative} label={n.label} />
                    <span style={{ color: "var(--text-secondary)" }}>{n.count.toLocaleString()}</span>
                  </button>
                );
              })}
            </div>
          </div>
        )}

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
                  <th>Narrative</th>
                  <th>Sense · stance</th>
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
                    <td style={{ fontSize: 12, color: "var(--text-secondary)" }}>
                      <div style={{ display: "grid", gap: 4, justifyItems: "start" }}>
                        <NarrativeBadge narrative={st.narrative} label={narrativeLabels.get(st.narrative)} />
                        <span>#{st.topic}</span>
                      </div>
                    </td>
                    <td>
                      <div style={{ display: "grid", gap: 4, justifyItems: "start" }}>
                        <SenseChip st={st} />
                        <StanceChip stance={st.stance} />
                      </div>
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
                      No statements match. Channels are read every 15 minutes (see News channels below).
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <ChannelsPanel channels={channels} domains={domains} />
      </div>
    </>
  );
}
