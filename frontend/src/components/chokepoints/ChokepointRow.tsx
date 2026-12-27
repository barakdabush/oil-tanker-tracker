import type { ChokepointTraffic } from "@/lib/types";
import { LEVELS, formatCount, formatDay, shownCount } from "./traffic";

const OWN_BAR = "#0891b2";
const SATELLITE_BAR = "#64748b";

interface ChokepointRowProps {
  chokepoint: ChokepointTraffic;
  /** The count that fills the whole width. */
  scale: number;
  isOpen: boolean;
  onToggle: () => void;
}

export default function ChokepointRow({ chokepoint, scale, isOpen, onToggle }: ChokepointRowProps) {
  const { own, portwatch, hearing } = chokepoint;
  const { perDay, usual, usualLabel, isOwn } = shownCount(chokepoint);
  const level = LEVELS[chokepoint.level];
  const width = (count: number) => `${Math.min(100, (count / scale) * 100)}%`;

  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={isOpen}
      data-testid={`chokepoint-${chokepoint.id}`}
      style={{
        display: "block", width: "100%", padding: "12px 0", textAlign: "left", cursor: "pointer",
        background: "none", border: 0, color: "var(--text-primary)", font: "inherit",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", gap: 8, alignItems: "baseline" }}>
        <span style={{ fontSize: 14, fontWeight: 600 }}>
          {chokepoint.name}
          {level && <span style={{ color: level.color, fontSize: 12, marginLeft: 8, whiteSpace: "nowrap" }}>{level.label}</span>}
        </span>
        <span style={{ whiteSpace: "nowrap", fontVariantNumeric: "tabular-nums" }}>
          <strong style={{ fontSize: 16 }}>{perDay == null ? "Unknown" : formatCount(perDay)}</strong>
          {usual != null && (
            <span style={{ fontSize: 12, color: "var(--text-secondary)" }}> / {formatCount(usual)} {usualLabel}</span>
          )}
        </span>
      </div>
      <div style={{ position: "relative", height: 8, margin: "8px 0", borderRadius: 4, background: "rgba(148,163,184,0.12)" }}>
        {perDay != null && (
          <div style={{ height: 8, width: width(perDay), borderRadius: 4, background: isOwn ? OWN_BAR : SATELLITE_BAR }} />
        )}
        {usual != null && (
          <div style={{ position: "absolute", top: -3, left: width(usual), width: 2, height: 14, background: "var(--text-primary)" }} />
        )}
      </div>
      <div style={{ fontSize: 12, color: "var(--text-secondary)" }}>
        {own ? (
          <>
            We heard in 24 h: <strong>{own.last_24_hours.inward}</strong> {chokepoint.inward_label},{" "}
            <strong>{own.last_24_hours.outward}</strong> {chokepoint.outward_label}
            {own.is_minimum && own.per_day != null && ` · at least ${formatCount(own.per_day)} a day this week`}
            {hearing === "part" && <span style={{ color: "#fbbf24" }}> · we hear only a part</span>}
          </>
        ) : (
          <span style={{ color: "#fbbf24" }}>We hear no ships here</span>
        )}
        {!isOwn && portwatch && <span> · satellite count until {formatDay(portwatch.last_day)}</span>}
      </div>
    </button>
  );
}
