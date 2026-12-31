"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { getApiUrl } from "@/lib/config";
import type { STSEvent } from "@/lib/types";

const LineChart = dynamic(() => import("recharts").then((m) => m.LineChart), { ssr: false });
const Line = dynamic(() => import("recharts").then((m) => m.Line), { ssr: false });
const BarChart = dynamic(() => import("recharts").then((m) => m.BarChart), { ssr: false });
const Bar = dynamic(() => import("recharts").then((m) => m.Bar), { ssr: false });
const XAxis = dynamic(() => import("recharts").then((m) => m.XAxis), { ssr: false });
const YAxis = dynamic(() => import("recharts").then((m) => m.YAxis), { ssr: false });
const CartesianGrid = dynamic(() => import("recharts").then((m) => m.CartesianGrid), { ssr: false });
const RechartsTooltip = dynamic(() => import("recharts").then((m) => m.Tooltip), { ssr: false });
const ResponsiveContainer = dynamic(() => import("recharts").then((m) => m.ResponsiveContainer), { ssr: false });

export const TREND_DAYS = 30;
const SERIES_COLOR = "#338ced"; // the app's validated first series slot (as in the oil-on-water chart)

interface SnapshotRow {
  snapshot_date: string;
  dark_vessels_count: number | null;
}

const axisTick = { fill: "var(--text-muted)", fontSize: 11 };
const axisStroke = "rgba(148,163,184,0.3)";
const tooltipStyle = { background: "var(--bg-card)", border: "1px solid var(--border)", fontSize: 12 };

/** UTC dates of the last `days` completed days (today is still filling, so it is left out). */
function completedDays(days: number): string[] {
  const out: string[] = [];
  const today = new Date();
  today.setUTCHours(0, 0, 0, 0);
  for (let i = days; i >= 1; i--) {
    out.push(new Date(today.getTime() - i * 86_400_000).toISOString().slice(0, 10));
  }
  return out;
}

const formatDay = (day: string) =>
  new Date(day).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function ChartPanel({
  title,
  subtitle,
  testId,
  note,
  children,
}: {
  title: string;
  subtitle: string;
  testId: string;
  note?: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className="panel animate-in" data-testid={testId}>
      <div className="panel-header">
        <div>
          <h3 style={{ margin: 0 }}>{title}</h3>
          <span style={{ fontSize: 12, color: "var(--text-muted)" }}>{subtitle}</span>
        </div>
      </div>
      <div style={{ padding: "12px 16px 16px", width: "100%", height: 236 }}>{children}</div>
      {note && <div style={{ padding: "0 16px 14px" }}>{note}</div>}
    </div>
  );
}

function Empty({ text }: { text: string }) {
  return (
    <div style={{ height: "100%", display: "grid", placeItems: "center", color: "var(--text-muted)", fontSize: 13 }}>
      {text}
    </div>
  );
}

/** Two 30-day trends that replace the long dark-fleet and STS tables on the Alerts page. */
export default function AlertTrendCharts({ stsEvents, stsLoaded }: { stsEvents: STSEvent[]; stsLoaded: boolean }) {
  const [snapshots, setSnapshots] = useState<SnapshotRow[] | null>(null);

  useEffect(() => {
    fetch(`${getApiUrl()}/api/global-oil-features/snapshots?days=${TREND_DAYS + 1}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((rows) => setSnapshots(Array.isArray(rows) ? rows : []))
      .catch(() => setSnapshots([]));
  }, []);

  const days = useMemo(() => completedDays(TREND_DAYS), []);

  const darkSeries = useMemo(() => {
    const byDate = new Map((snapshots ?? []).map((r) => [r.snapshot_date, r.dark_vessels_count]));
    return days
      .filter((d) => typeof byDate.get(d) === "number")
      .map((d) => ({ date: d, dark: byDate.get(d) as number }));
  }, [snapshots, days]);

  const darkKnownFrom = darkSeries.length > 0 && darkSeries[0].date > days[0] ? darkSeries[0].date : null;

  const stsSeries = useMemo(() => {
    const counts = new Map(days.map((d) => [d, { total: 0, confirmed: 0 }]));
    for (const ev of stsEvents) {
      if (ev.status === "dismissed") continue;
      const bucket = counts.get(ev.start_time.slice(0, 10));
      if (!bucket) continue;
      bucket.total += 1;
      if (ev.status === "confirmed") bucket.confirmed += 1;
    }
    return days.map((d) => ({ date: d, ...counts.get(d)! }));
  }, [stsEvents, days]);

  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fit, minmax(340px, 1fr))",
        gap: 16,
        marginBottom: 24,
      }}
    >
      <ChartPanel
        testId="dark-trend-chart"
        title="⚫ Possibly dark tankers per day"
        subtitle={`Went silent for 6+ hours while sailing where we hear ships · last ${TREND_DAYS} days`}
        note={
          darkKnownFrom && (
            <div data-testid="dark-known-from" style={{ fontSize: 11.5, color: "var(--text-muted)" }}>
              Starts on {formatDay(darkKnownFrom)}. Before that we did not record why a ship went silent.
            </div>
          )
        }
      >
        {snapshots === null ? (
          <Empty text="Loading…" />
        ) : darkSeries.length < 2 ? (
          <Empty text="Not enough daily history yet." />
        ) : (
          <ResponsiveContainer>
            <LineChart data={darkSeries} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
              <XAxis dataKey="date" tick={axisTick} tickFormatter={(d: string) => d.slice(5)} minTickGap={16} stroke={axisStroke} />
              <YAxis tick={axisTick} stroke={axisStroke} width={48} allowDecimals={false} tickFormatter={(v: number) => v.toLocaleString()} />
              <RechartsTooltip
                contentStyle={tooltipStyle}
                itemStyle={{ color: "var(--text-primary)" }}
                formatter={(value) => [`${Number(value).toLocaleString()} tankers`, "Possibly dark"]}
              />
              <Line
                dataKey="dark"
                name="Possibly dark"
                stroke={SERIES_COLOR}
                strokeWidth={2}
                dot={false}
                activeDot={{ r: 4 }}
                isAnimationActive={false}
              />
            </LineChart>
          </ResponsiveContainer>
        )}
      </ChartPanel>

      <ChartPanel
        testId="sts-trend-chart"
        title="⚠️ Ship-to-ship encounters per day"
        subtitle={`Selected types only, by start day · last ${TREND_DAYS} days · see them on the Live Map`}
      >
        {!stsLoaded ? (
          <Empty text="Loading…" />
        ) : (
          <ResponsiveContainer>
            <BarChart data={stsSeries} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid stroke="rgba(148,163,184,0.12)" vertical={false} />
              <XAxis dataKey="date" tick={axisTick} tickFormatter={(d: string) => d.slice(5)} minTickGap={16} stroke={axisStroke} />
              <YAxis tick={axisTick} stroke={axisStroke} width={32} allowDecimals={false} />
              <RechartsTooltip
                cursor={{ fill: "rgba(148,163,184,0.08)" }}
                contentStyle={tooltipStyle}
                itemStyle={{ color: "var(--text-primary)" }}
                formatter={(value, _name, item) => {
                  const p = (item as { payload?: (typeof stsSeries)[number] }).payload;
                  return [`${Number(value)} (${p?.confirmed ?? 0} confirmed)`, "Encounters"];
                }}
              />
              <Bar dataKey="total" name="Encounters" fill={SERIES_COLOR} radius={[4, 4, 0, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        )}
      </ChartPanel>
    </div>
  );
}
