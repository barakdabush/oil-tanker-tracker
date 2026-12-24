"use client";

import { useEffect, useState } from "react";
import { getTriggeredAlerts } from "@/lib/api";

const REFRESH_MS = 5 * 60_000;
export const ALERTS_CHANGED_EVENT = "alerts-changed";

/** Number of open alerts, shown next to the Alerts link on every page. */
export default function OpenAlertsBadge() {
  const [openCount, setOpenCount] = useState(0);

  useEffect(() => {
    const refresh = () =>
      getTriggeredAlerts(0)
        .then((alerts) => setOpenCount(alerts.length))
        .catch(() => {});
    refresh();
    const timer = setInterval(refresh, REFRESH_MS);
    window.addEventListener(ALERTS_CHANGED_EVENT, refresh);
    return () => {
      clearInterval(timer);
      window.removeEventListener(ALERTS_CHANGED_EVENT, refresh);
    };
  }, []);

  if (openCount === 0) return null;
  return (
    <span className="nav-alert-count" data-testid="open-alerts-badge" aria-label={`${openCount} open alerts`}>
      {openCount}
    </span>
  );
}
