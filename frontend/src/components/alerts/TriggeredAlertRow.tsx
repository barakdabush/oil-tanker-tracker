import Link from "next/link";
import { ALERT_METRICS } from "@/lib/alertMetrics";
import type { TriggeredAlert } from "@/lib/types";

const PRICE_PADDING = 1.5; // zoom the price scale: a bar from $0 would hide any daily move

/**
 * Bar length and the mark of the earlier value, in percent of the track. A price scale is cut
 * off below the lower value: a bar from $0 would hide any daily move.
 */
function barPositions({ metric, current_value: current, baseline_value: before }: TriggeredAlert) {
  const cut = metric === "brent_price";
  const floor = cut ? Math.min(current, before) - (Math.abs(current - before) * PRICE_PADDING || 1) : 0;
  const ceiling = Math.max(current, before);
  const position = (value: number) => ((value - floor) / (ceiling - floor || 1)) * 100;
  return { current: position(current), before: position(before), cut };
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

/** One alert: a bar for the current value with a mark at the earlier one, both values written on it. */
export default function TriggeredAlertRow({ alert }: { alert: TriggeredAlert }) {
  const info = ALERT_METRICS[alert.metric];
  const position = barPositions(alert);
  const arrow = alert.current_value >= alert.baseline_value ? "↑" : "↓";

  return (
    <Link href={detailsHref(alert)} className="triggered-alert" data-testid="triggered-alert">
      <span className="triggered-alert-name">
        <strong>{alert.target_name}</strong>
        <small>
          {alert.resolved_at ? `Ended ${timeAgo(alert.resolved_at)}` : `Alert started ${timeAgo(alert.started_at)}`}
        </small>
      </span>
      <span className="triggered-alert-track">
        <span className="triggered-alert-bar" style={{ width: `${position.current}%` }} aria-hidden="true" />
        <span className="triggered-alert-mark" style={{ left: `${position.before}%` }} aria-hidden="true" />
        <strong className="triggered-alert-value" data-testid="alert-current">
          {position.cut && <span title="Scale does not start at zero">≈ </span>}
          {arrow} {info.format(alert.current_value)}
        </strong>
        <span className="triggered-alert-value triggered-alert-before" data-testid="alert-before">
          {info.beforeShort} {info.format(alert.baseline_value)}
        </span>
      </span>
    </Link>
  );
}
