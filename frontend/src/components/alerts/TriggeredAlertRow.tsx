import Link from "next/link";
import { ALERT_METRICS } from "@/lib/alertMetrics";
import type { TriggeredAlert } from "@/lib/types";

const PRICE_PADDING = 1.5; // zoom the price scale: a bar from $0 would hide any daily move

/** Bar length and the mark of the earlier value, in percent of the track. */
function barPositions({ metric, current_value: current, baseline_value: before }: TriggeredAlert) {
  if (metric === "brent_price") {
    const reach = Math.abs(current - before) * PRICE_PADDING || 1;
    const position = (v: number) => ((v - before + reach) / (2 * reach)) * 100;
    return { from: Math.min(position(current), 50), to: Math.max(position(current), 50), beforeAt: 50 };
  }
  const scaleMax = Math.max(current, before) * 1.1 || 1;
  return { from: 0, to: (current / scaleMax) * 100, beforeAt: (before / scaleMax) * 100 };
}

function timeAgo(iso: string): string {
  const hours = Math.floor((Date.now() - Date.parse(iso)) / 3_600_000);
  if (hours < 1) return "less than 1 hour ago";
  if (hours < 24) return `${hours} ${hours === 1 ? "hour" : "hours"} ago`;
  const days = Math.floor(hours / 24);
  return `${days} ${days === 1 ? "day" : "days"} ago`;
}

function detailsHref(alert: TriggeredAlert): string {
  if (alert.metric === "brent_price") return "/market";
  if (alert.metric === "chokepoint_transits") return "/analytics";
  return `/ports?port_id=${alert.target_id}`;
}

/** One alert: a bar for the current value with a mark at the earlier one, both spelled out below. */
export default function TriggeredAlertRow({ alert }: { alert: TriggeredAlert }) {
  const info = ALERT_METRICS[alert.metric];
  const { from, to, beforeAt } = barPositions(alert);
  const isRise = alert.current_value >= alert.baseline_value;

  return (
    <Link href={detailsHref(alert)} className="triggered-alert" data-testid="triggered-alert">
      <span className="triggered-alert-name">
        <strong>{info.icon} {alert.target_name}</strong>
        <small>{info.label}</small>
        <small>
          {alert.resolved_at ? `Ended ${timeAgo(alert.resolved_at)}` : `Alert started ${timeAgo(alert.started_at)}`}
        </small>
      </span>
      <span className="triggered-alert-comparison">
        <span className="triggered-alert-track" aria-hidden="true">
          <span className="triggered-alert-bar" style={{ left: `${from}%`, width: `${to - from}%` }} />
          <span className="triggered-alert-before" style={{ left: `${beforeAt}%` }} />
        </span>
        <span className="triggered-alert-values">
          <span className="triggered-alert-value" data-testid="alert-current">
            <i className="triggered-alert-key-bar" aria-hidden="true" />
            <strong>{isRise ? "↑" : "↓"} {info.format(alert.current_value)}</strong>
            <small>{info.currentPeriod}</small>
          </span>
          <span className="triggered-alert-value" data-testid="alert-before">
            <i className="triggered-alert-key-mark" aria-hidden="true" />
            <strong>{info.format(alert.baseline_value)}</strong>
            <small>{info.beforePeriod}</small>
          </span>
        </span>
      </span>
    </Link>
  );
}
