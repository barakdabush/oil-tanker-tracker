import Link from "next/link";
import { ALERT_METRICS } from "@/lib/alertMetrics";
import type { TriggeredAlert } from "@/lib/types";

const PRICE_PADDING = 1.5; // zoom the price scale: a bar from $0 would hide any daily move

/** Bar length and normal mark, in percent of the track. */
function barPositions({ metric, current_value: current, baseline_value: normal }: TriggeredAlert) {
  if (metric === "brent_price") {
    const reach = Math.abs(current - normal) * PRICE_PADDING || 1;
    const position = (v: number) => ((v - normal + reach) / (2 * reach)) * 100;
    return { from: Math.min(position(current), 50), to: Math.max(position(current), 50), normalAt: 50 };
  }
  const scaleMax = Math.max(current, normal) * 1.1 || 1;
  return { from: 0, to: (current / scaleMax) * 100, normalAt: (normal / scaleMax) * 100 };
}

function sinceLabel(iso: string): string {
  const hours = Math.floor((Date.now() - Date.parse(iso)) / 3_600_000);
  if (hours < 1) return "new";
  return hours < 24 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

function detailsHref(alert: TriggeredAlert): string {
  if (alert.metric === "brent_price") return "/market";
  if (alert.metric === "chokepoint_transits") return "/analytics";
  return `/ports?port_id=${alert.target_id}`;
}

/** One alert: a bar for the value now, with a mark at its normal level. */
export default function TriggeredAlertRow({ alert }: { alert: TriggeredAlert }) {
  const info = ALERT_METRICS[alert.metric];
  const { from, to, normalAt } = barPositions(alert);
  const normal = info.format(alert.baseline_value);
  const isRise = alert.current_value >= alert.baseline_value;

  return (
    <Link
      href={detailsHref(alert)}
      className="triggered-alert"
      data-testid="triggered-alert"
      title={`Normal ${normal} · ${info.comparedTo}`}
    >
      <span className="triggered-alert-name">
        <strong>{info.icon} {alert.target_name}</strong>
        <small>{info.label}</small>
      </span>
      <span
        className="triggered-alert-track"
        role="img"
        aria-label={`${info.format(alert.current_value)}, normal ${normal}`}
      >
        <span className="triggered-alert-bar" style={{ left: `${from}%`, width: `${to - from}%` }} />
        <span className="triggered-alert-normal" style={{ left: `${normalAt}%` }}>
          <small>normal</small>
        </span>
      </span>
      <span className="triggered-alert-value">{isRise ? "↑" : "↓"} {info.format(alert.current_value)}</span>
      <span className="triggered-alert-since">{sinceLabel(alert.started_at)}</span>
    </Link>
  );
}
