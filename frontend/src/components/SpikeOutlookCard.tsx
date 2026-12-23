"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { getApiUrl } from "@/lib/config";

const BarChart = dynamic(() => import("recharts").then((m) => m.BarChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const ComposedChart = dynamic(() => import("recharts").then((m) => m.ComposedChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const ReferenceLine = dynamic(() => import("recharts").then((m) => m.ReferenceLine), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

const SERIES_COLOR = "#338ced"; // the app's validated first series slot
const axisTick = { fill: "var(--text-muted)", fontSize: 11 };
const axisStroke = "rgba(148,163,184,0.3)";
const refStroke = "var(--text-muted)";
const tooltipStyle = { background: "var(--bg-card)", border: "1px solid var(--border)", fontSize: 12 };

type ModelKey = "climatology" | "stage1" | "stage2";

interface CalibrationBin {
  bin: string;
  n: number;
  mean_forecast_pct: number;
  observed_pct: number;
}

interface Scorecard {
  n: number;
  start?: string;
  end?: string;
  big_move_rate_pct?: number;
  brier?: Record<ModelKey, number | null>;
  skill_pct?: { stage1: number | null; stage2: number | null };
  auc?: { stage1: number | null; stage2: number | null };
  skill_z?: { stage1: number | null; stage2: number | null };
  calibration?: { stage1: CalibrationBin[]; stage2: CalibrationBin[] };
}

interface Adjustment {
  feature: string;
  label: string;
  value: number | null;
  delta_pp: number;
}

export interface SpikeOutlook {
  symbol: string;
  headline_model: ModelKey;
  latest: null | {
    as_of_date: string;
    target_date: string | null;
    threshold_pct: number;
    probabilities_pct: Partial<Record<ModelKey, number>>;
    headline_model: ModelKey;
    inputs: null | { last_move_pct: number; avg_move_5d_pct: number; avg_move_20d_pct: number; ovx: number | null };
    adjustments: Adjustment[];
    logged_at: string | null;
    realized_move_pct: number | null;
    outcome: boolean | null;
  };
  backtest: Scorecard & { feature_usage: { feature: string; label: string; share_pct: number }[] };
  live: Scorecard & {
    pending: number;
    recent: { target_date: string | null; probability_pct: number; realized_move_pct: number | null; threshold_pct: number; outcome: boolean | null }[];
  };
  log_window_london: string;
}

const MODEL_NAMES: Record<ModelKey, string> = {
  climatology: "Usual rate",
  stage1: "Base rate (recent swings)",
  stage2: "Base rate + signals",
};

function formatDay(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(`${iso}T00:00:00Z`);
  return d.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", timeZone: "UTC" });
}

function formatDate(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(`${iso}T00:00:00Z`);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

function signed(pp: number): string {
  return `${pp > 0 ? "+" : pp < 0 ? "−" : "±"}${Math.abs(pp).toFixed(1)} pts`;
}

function Step({ label, value, note, testId }: { label: string; value: string; note?: string; testId?: string }) {
  return (
    <div data-testid={testId} style={{ display: "flex", justifyContent: "space-between", gap: 12, padding: "6px 0", borderBottom: "1px solid var(--border)" }}>
      <div>
        <div style={{ fontSize: 13, color: "var(--text-primary)" }}>{label}</div>
        {note && <div style={{ fontSize: 11, color: "var(--text-muted)" }}>{note}</div>}
      </div>
      <div style={{ fontSize: 14, fontWeight: 600, color: "var(--text-primary)", whiteSpace: "nowrap" }}>{value}</div>
    </div>
  );
}

function SkillChart({ score, withSignals }: { score: Scorecard; withSignals: boolean }) {
  // With no signal ever selected, stage 2 is stage 1: show one bar, not a duplicate.
  const stages = withSignals ? (["stage1", "stage2"] as const) : (["stage1"] as const);
  const data = stages.map((m) => ({
    name: m === "stage1" ? "Recent swings" : "+ signals",
    skill: score.skill_pct?.[m] ?? 0,
    brier: score.brier?.[m] ?? null,
    usualBrier: score.brier?.climatology ?? null,
  }));
  return (
    <ResponsiveContainer width="100%" height="100%">
      <BarChart data={data} layout="vertical" margin={{ top: 22, right: 24, left: 8, bottom: 4 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={axisStroke} horizontal={false} />
        <XAxis type="number" tick={axisTick} stroke={axisStroke} tickFormatter={(v: number) => `${v}%`} domain={[(min: number) => Math.min(0, Math.floor(min - 2)), (max: number) => Math.max(5, Math.ceil(max + 2))]} />
        <YAxis type="category" dataKey="name" tick={axisTick} stroke={axisStroke} width={96} />
        <ReferenceLine x={0} stroke={refStroke} strokeWidth={1.5} strokeDasharray="6 4" label={{ value: "Usual rate", position: "top", fill: "var(--text-muted)", fontSize: 11 }} />
        <RechartsTooltip
          contentStyle={tooltipStyle}
          cursor={{ fill: "rgba(148,163,184,0.08)" }}
          formatter={(value, _name, item) => {
            const v = Number(value);
            const row = (item as { payload?: { brier: number | null; usualBrier: number | null } }).payload;
            return [
              `${v > 0 ? "+" : ""}${v}% better · Brier ${row?.brier?.toFixed(3) ?? "—"} vs ${row?.usualBrier?.toFixed(3) ?? "—"}`,
              "Score vs usual rate",
            ];
          }}
        />
        <Bar dataKey="skill" fill={SERIES_COLOR} radius={4} barSize={22} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  );
}

function CalibrationChart({ bins }: { bins: CalibrationBin[] }) {
  const top = Math.max(60, ...bins.map((b) => Math.max(b.mean_forecast_pct, b.observed_pct)));
  const max = Math.ceil(top / 10) * 10;
  return (
    <ResponsiveContainer width="100%" height="100%">
      <ComposedChart data={bins} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
        <CartesianGrid strokeDasharray="3 3" stroke={axisStroke} />
        <XAxis type="number" dataKey="mean_forecast_pct" domain={[0, max]} tick={axisTick} stroke={axisStroke} tickFormatter={(v: number) => `${v}%`}
          label={{ value: "We said", position: "insideBottomRight", offset: -2, fill: "var(--text-muted)", fontSize: 11 }} />
        <YAxis type="number" domain={[0, max]} tick={axisTick} stroke={axisStroke} tickFormatter={(v: number) => `${v}%`} width={40} />
        <ReferenceLine segment={[{ x: 0, y: 0 }, { x: max, y: max }]} stroke={refStroke} strokeWidth={1.5} strokeDasharray="6 4"
          label={{ value: "Honest", position: "insideTopLeft", fill: "var(--text-muted)", fontSize: 11 }} />
        <RechartsTooltip
          contentStyle={tooltipStyle}
          labelFormatter={() => ""}
          formatter={(_value, _name, item) => {
            const b = (item as { payload?: CalibrationBin }).payload;
            return b ? [`said ${b.mean_forecast_pct}%, happened ${b.observed_pct}% (${b.n} sessions)`, `Forecasts ${b.bin}`] : ["", ""];
          }}
        />
        <Line dataKey="observed_pct" stroke={SERIES_COLOR} strokeWidth={2} dot={{ r: 4, fill: SERIES_COLOR, stroke: "var(--bg-card)", strokeWidth: 2 }}
          activeDot={{ r: 6 }} isAnimationActive={false} />
      </ComposedChart>
    </ResponsiveContainer>
  );
}

export default function SpikeOutlookCard() {
  const [data, setData] = useState<SpikeOutlook | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    fetch(`${getApiUrl()}/api/forecast/spike-outlook`)
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((d: SpikeOutlook) => alive && setData(d))
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, []);

  const header = (
    <div className="panel-header">
      <div>
        <h3 style={{ margin: 0 }}>⚡ Big-move outlook · next Brent session</h3>
        <span style={{ fontSize: 12, color: "var(--text-muted)" }}>
          A probability, kept honest: every forecast is logged before Brent opens and scored after the close.
        </span>
      </div>
    </div>
  );

  if (failed || !data) {
    return (
      <div className="panel animate-in" data-testid="spike-outlook" style={{ marginBottom: 24 }}>
        {header}
        <div style={{ padding: 16, fontSize: 13, color: "var(--text-muted)" }}>
          {failed ? "The big-move outlook is unavailable right now." : "Loading the big-move outlook…"}
        </div>
      </div>
    );
  }

  const latest = data.latest;
  const bt = data.backtest;
  const live = data.live;
  const headline = latest?.headline_model ?? data.headline_model;
  const prob = latest?.probabilities_pct[headline] ?? null;
  const thr = latest?.threshold_pct;
  const settled = latest?.outcome != null;
  const hk: "stage1" | "stage2" = data.headline_model === "stage2" ? "stage2" : "stage1";
  const bins = bt.calibration?.[hk] ?? [];

  return (
    <div className="panel animate-in" data-testid="spike-outlook" style={{ marginBottom: 24 }}>
      {header}
      {!latest ? (
        <div style={{ padding: 16, fontSize: 13, color: "var(--text-muted)" }} data-testid="spike-warming">
          The next forecast is logged at {data.log_window_london} London time, before Brent opens at 01:00.
        </div>
      ) : (
        <div style={{ padding: "12px 16px 4px", display: "grid", gridTemplateColumns: "minmax(220px, 1fr) minmax(260px, 1.4fr)", gap: 24 }}>
          <div>
            <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
              Chance of a big move on {formatDay(latest.target_date)}
            </div>
            <div data-testid="spike-probability" style={{ fontSize: 52, fontWeight: 600, lineHeight: 1.1, color: "var(--text-primary)" }}>
              {prob != null ? `${Math.round(prob)}%` : "—"}
            </div>
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 4 }}>
              Big move = Brent closes ±{thr?.toFixed(1)}% or more from {formatDay(latest.as_of_date)}. That size was beaten on 1 day in 5 over the past year.
            </div>
            {settled && (
              <div data-testid="spike-result" style={{ marginTop: 10, fontSize: 13, color: "var(--text-primary)" }}>
                Result: Brent moved {latest.realized_move_pct?.toFixed(1)}%: {latest.outcome ? "a big move." : "not a big move."}
              </div>
            )}
          </div>
          <div data-testid="spike-steps">
            <div style={{ fontSize: 12, color: "var(--text-muted)", marginBottom: 2 }}>How we got there</div>
            <Step
              label="1. Usual rate"
              note="A big move is one of the biggest 1 in 5 moves of the past year"
              value={latest.probabilities_pct.climatology != null ? `${Math.round(latest.probabilities_pct.climatology)}%` : "—"}
            />
            <Step
              label="2. After recent swings"
              note={latest.inputs ? `Last move ${latest.inputs.last_move_pct.toFixed(1)}% · 5-day average ${latest.inputs.avg_move_5d_pct.toFixed(1)}% · 20-day ${latest.inputs.avg_move_20d_pct.toFixed(1)}%` : undefined}
              value={latest.probabilities_pct.stage1 != null ? `${Math.round(latest.probabilities_pct.stage1)}%` : "—"}
            />
            {latest.adjustments.length > 0 ? (
              latest.adjustments.map((a) => <Step key={a.feature} testId="spike-adjustment" label={`3. ${a.label}`} value={signed(a.delta_pp)} />)
            ) : (
              <Step label="3. Extra signals" note="No AIS, news or calendar signal has earned a place yet" value="±0 pts" testId="spike-no-adjustment" />
            )}
            <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 6 }}>
              Showing: {MODEL_NAMES[headline]}, the version that scored best in the backtest.
            </div>
          </div>
        </div>
      )}

      {bt.n > 0 && (
        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(300px, 1fr))", gap: 16, padding: "8px 16px 0" }}>
          <div data-testid="spike-skill-chart">
            <div style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>Better than the usual rate?</div>
            <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Brier score improvement over {bt.n} past sessions. Above 0% means better.</div>
            <div style={{ height: 150 }}>
              <SkillChart score={bt} withSignals={bt.feature_usage.length > 0} />
            </div>
          </div>
          <div data-testid="spike-calibration-chart">
            <div style={{ fontSize: 13, fontWeight: 600, color: "var(--text-primary)" }}>Are the percentages honest?</div>
            <div style={{ fontSize: 11, color: "var(--text-muted)" }}>Across: the chance we gave. Up: how often a big move happened. On the dashed line is honest.</div>
            <div style={{ height: 190 }}>
              <CalibrationChart bins={bins} />
            </div>
          </div>
        </div>
      )}

      <div style={{ padding: "8px 16px 16px", fontSize: 12, color: "var(--text-muted)", display: "grid", gap: 4 }}>
        <div data-testid="spike-live-record">
          {live.n > 0
            ? `Live record: ${live.n} forecast${live.n === 1 ? "" : "s"} scored since ${formatDay(live.start)}${
                live.skill_pct?.[headline === "stage2" ? "stage2" : "stage1"] != null
                  ? `, ${live.skill_pct[headline === "stage2" ? "stage2" : "stage1"]! > 0 ? "+" : ""}${live.skill_pct[headline === "stage2" ? "stage2" : "stage1"]}% vs the usual rate`
                  : ""
              }. It needs about 100 sessions before it means much.`
            : `Live record: starts with the forecast above. It is scored after ${formatDay(latest?.target_date)} closes.`}
        </div>
        {bt.n > 0 && bt.auc?.[hk] != null && (
          <div data-testid="spike-quality">
            {`It ranks a big-move day above a calm one ${Math.round((bt.auc[hk] ?? 0) * 100)}% of the time (50% = guessing). `}
            {bt.skill_z?.[hk] != null && bt.skill_z[hk]! >= 2
              ? "Its edge over the usual rate is unlikely to be luck."
              : "Its edge over the usual rate could still be luck."}
          </div>
        )}
        {bt.n > 0 && (
          <div data-testid="spike-signal-usage">
            {bt.feature_usage.length > 0
              ? `Signals that earned a place in the backtest: ${bt.feature_usage.slice(0, 3).map((f) => `${f.label} (${Math.round(f.share_pct)}% of sessions)`).join(", ")}.`
              : "No AIS, news or calendar signal earned a place in the backtest. Each must beat the base rate on unseen days."}
            {` Backtest: ${formatDate(bt.start)} to ${formatDate(bt.end)}, refitted monthly on past data only.`}
          </div>
        )}
      </div>
    </div>
  );
}
