/** Pure UI formatting helpers for vessel schedule statuses (SSR-safe, no Leaflet imports). */

export function getScheduleStatusColor(status?: string | null): string {
  switch (status) {
    case "on_time":
    case "arrived":
      return "#10b981"; // emerald
    case "slight_delay":
      return "#f59e0b"; // amber
    case "delayed":
    case "overdue":
      return "#ef4444"; // red
    case "for_orders":
      return "#a855f7"; // purple
    default:
      return "#94a3b8"; // slate
  }
}

export function getScheduleStatusLabel(status?: string | null, delayHours?: number | null): string {
  const fmtDelay = (h: number) => {
    const abs = Math.abs(h);
    const sign = h >= 0 ? "+" : "-";
    if (abs >= 24) return `${sign}${(abs / 24).toFixed(1)}d`;
    return `${sign}${abs.toFixed(0)}h`;
  };
  switch (status) {
    case "on_time":
      return delayHours != null && delayHours <= -3 ? `Early ${fmtDelay(delayHours)}` : "On Time";
    case "slight_delay":
      return delayHours != null ? `Slight Delay ${fmtDelay(delayHours)}` : "Slight Delay";
    case "delayed":
      return delayHours != null ? `Delayed ${fmtDelay(delayHours)}` : "Delayed";
    case "overdue":
      return delayHours != null ? `Overdue ${fmtDelay(delayHours)}` : "Overdue";
    case "arrived":
      return "Arrived";
    case "for_orders":
      return "For Orders";
    case "stale_eta":
      return "Stale ETA";
    default:
      return "No Schedule";
  }
}
