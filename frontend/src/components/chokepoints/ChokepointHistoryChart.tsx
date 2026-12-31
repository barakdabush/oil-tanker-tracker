"use client";

import { useEffect, useState } from "react";
import { Bar, CartesianGrid, ComposedChart, Line, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { getChokepointHistory } from "@/lib/api";
import type { ChokepointHistory, ChokepointTraffic } from "@/lib/types";
import ReplayPicker from "./ReplayPicker";
import { INWARD_COLOR, OUTWARD_COLOR, formatCount, formatDay } from "./traffic";

const SATELLITE = "#cbd5e1";
/** From this day on we listen worldwide, so our own count goes up without more ships. */
const HEARING_MORE_SINCE = "2026-12-21";

function Key({ color, label }: { color: string; label: string }) {
  return (
    <span style={{ marginRight: 14, whiteSpace: "nowrap" }}>
      <span style={{ display: "inline-block", width: 10, height: 10, borderRadius: 3, background: color, marginRight: 5 }} />
      {label}
    </span>
  );
}

export default function ChokepointHistoryChart({ chokepoint }: { chokepoint: ChokepointTraffic }) {
  const [history, setHistory] = useState<ChokepointHistory | null>(null);
  const [failed, setFailed] = useState(false);
  const [replayDay, setReplayDay] = useState("");

  useEffect(() => {
    getChokepointHistory(chokepoint.id).then(setHistory).catch(() => setFailed(true));
  }, [chokepoint.id]);

  if (failed) return <div style={{ padding: "0 0 16px", fontSize: 13 }}>The days could not be loaded.</div>;
  if (!history) return <div className="loading-spinner" style={{ margin: "0 auto 16px" }} />;

  const { own, portwatch } = chokepoint;
  const hasOwnDays = history.days.some((d) => d.inward != null);
  const cargo = own?.last_24_hours;
  const replayDays = history.days.filter((d) => (d.inward ?? 0) + (d.outward ?? 0) > 0).map((d) => d.day).reverse();
  return (
    <div style={{ paddingBottom: 16, fontSize: 12, color: "var(--text-secondary)" }} data-testid="chokepoint-history">
      <div style={{ marginBottom: 8 }}>{chokepoint.oil_reason}.</div>
      {own && portwatch?.per_day != null && own.per_day != null && (
        <div style={{ marginBottom: 8 }}>
          Per day: we heard {own.is_minimum && "at least "}
          {formatCount(own.per_day)}, the satellite count says {formatCount(portwatch.per_day)} (until{" "}
          {formatDay(portwatch.last_day)}).
        </div>
      )}
      {cargo && (
        <div style={{ marginBottom: 8 }}>
          Last 24 h: {cargo.loaded} loaded, {cargo.empty} empty, {cargo.cargo_unknown} unknown.
        </div>
      )}
      <div style={{ marginBottom: 6 }}>
        {hasOwnDays && <Key color={INWARD_COLOR} label={chokepoint.inward_label ?? "in"} />}
        {hasOwnDays && <Key color={OUTWARD_COLOR} label={chokepoint.outward_label ?? "out"} />}
        {portwatch && <Key color={SATELLITE} label="satellite count" />}
      </div>
      <ResponsiveContainer width="100%" height={200}>
        <ComposedChart
          data={history.days}
          margin={{ top: 16, right: 4, left: 0, bottom: 0 }}
          onClick={({ activeLabel }) => replayDays.includes(String(activeLabel)) && setReplayDay(String(activeLabel))}
        >
          <CartesianGrid vertical={false} stroke="rgba(148, 163, 184, 0.12)" />
          <XAxis dataKey="day" tick={{ fill: "#94a3b8", fontSize: 11 }} tickFormatter={formatDay} minTickGap={36} />
          <YAxis tick={{ fill: "#94a3b8", fontSize: 11 }} width={28} allowDecimals={false} />
          <Tooltip
            labelFormatter={(day) => formatDay(String(day))}
            contentStyle={{ background: "#1a2332", border: "1px solid #2a3548", borderRadius: 8, fontSize: 12 }}
          />
          <Bar dataKey="inward" stackId="own" name={chokepoint.inward_label ?? "in"} fill={INWARD_COLOR} isAnimationActive={false} />
          <Bar dataKey="outward" stackId="own" name={chokepoint.outward_label ?? "out"} fill={OUTWARD_COLOR} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          <Line dataKey="portwatch" name="satellite count" stroke={SATELLITE} strokeWidth={2} dot={false} isAnimationActive={false} />
          {hasOwnDays && (
            <ReferenceLine
              x={HEARING_MORE_SINCE}
              stroke="#94a3b8"
              strokeDasharray="4 4"
              label={{ value: "we hear more ships", position: "insideTopRight", fill: "#94a3b8", fontSize: 11 }}
            />
          )}
        </ComposedChart>
      </ResponsiveContainer>
      {hasOwnDays && <div>A day without a bar: we heard too few ships to count.</div>}
      {own && <ReplayPicker chokepointId={chokepoint.id} days={replayDays} day={replayDay} onChangeDay={setReplayDay} />}
    </div>
  );
}
