import type { AlertMetric, TriggeredAlert } from "@/lib/types";

export interface AlertGroup {
  metric: AlertMetric;
  alerts: TriggeredAlert[];
}

/** Size of the change from 0 to 1. A value that doubled ranks like one that halved. */
function changeSize({ current_value: current, baseline_value: before }: TriggeredAlert): number {
  return Math.abs(current - before) / (Math.max(current, before) || 1);
}

/** One group per subject. The biggest change comes first, both inside a group and between groups. */
export function groupBySubject(alerts: TriggeredAlert[]): AlertGroup[] {
  const groups = new Map<AlertMetric, TriggeredAlert[]>();
  for (const alert of [...alerts].sort((a, b) => changeSize(b) - changeSize(a))) {
    groups.set(alert.metric, [...(groups.get(alert.metric) ?? []), alert]);
  }
  return Array.from(groups, ([metric, grouped]) => ({ metric, alerts: grouped }));
}
