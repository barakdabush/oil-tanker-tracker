import { ALERT_METRICS, comparisonLabel } from "@/lib/alertMetrics";
import type { TriggeredAlert } from "@/lib/types";
import { groupBySubject } from "./groupAlerts";
import TriggeredAlertRow from "./TriggeredAlertRow";

/** Alerts under a title per subject, one row per port or strait. */
export default function AlertGroups({ alerts }: { alerts: TriggeredAlert[] }) {
  return groupBySubject(alerts).map((group) => (
    <section key={group.metric} className="alert-group" data-testid="alert-group">
      <h4>{ALERT_METRICS[group.metric].icon} {ALERT_METRICS[group.metric].label}</h4>
      <p>{comparisonLabel(group.metric)}</p>
      {group.alerts.map((alert) => <TriggeredAlertRow key={alert.id} alert={alert} />)}
    </section>
  ));
}
