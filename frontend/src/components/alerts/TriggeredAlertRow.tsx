import Link from "next/link";
import { ALERT_METRICS } from "@/lib/alertMetrics";
import type { TriggeredAlert } from "@/lib/types";

const PRICE_PADDING = 1.5; // zoom the price scale: a bar from $0 would hide any daily move

/**
 * Both bar lengths in percent of the track, on one scale. A price scale is cut off below
 * the lower value: bars from $0 would hide any daily move.
 */
function barWidths({ metric, current_value: current, baseline_value: before }: TriggeredAlert) {
  const high = Math.max(current, before);
  const cut = metric === "brent_price";
  const floor = cut ? Math.min(current, before) - (Math.abs(current - before) * PRICE_PADDING || 1) : 0;
  const width = (value: number) => ((value - floor) / (high - floor || 1)) * 100;
  return { current: width(current), before: width(before), cut };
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

/** One alert: a bar for the current value above one for the earlier value, each with its value on it. */
export default function TriggeredAlertRow({ alert }: { alert: TriggeredAlert }) {
  const info = ALERT_METRICS[alert.metric];
  const width = barWidths(alert);
  const arrow = alert.current_value >= alert.baseline_value ? "↑" : "↓";
  const bars = [
    { id: "current", value: `${arrow} ${info.format(alert.current_value)}`, period: info.currentShort },
    { id: "before", value: info.format(alert.baseline_value), period: info.beforeShort },
  ] as const;

  return (
    <Link href={detailsHref(alert)} className="triggered-alert" data-testid="triggered-alert">
      <span className="triggered-alert-name">
        <strong>{alert.target_name}</strong>
        <small>
          {alert.resolved_at ? `Ended ${timeAgo(alert.resolved_at)}` : `Alert started ${timeAgo(alert.started_at)}`}
        </small>
      </span>
      <span className="triggered-alert-comparison">
        {bars.map((bar) => (
          <span key={bar.id} className={`triggered-alert-track triggered-alert-${bar.id}`} data-testid={`alert-${bar.id}`}>
            <span className="triggered-alert-bar" style={{ width: `${width[bar.id]}%` }} aria-hidden="true" />
            {width.cut && <span className="triggered-alert-cut" title="Scale does not start at zero">≈</span>}
            <span className="triggered-alert-value">
              <strong>{bar.value}</strong> {bar.period}
            </span>
          </span>
        ))}
      </span>
    </Link>
  );
}
