"use client";

import { useEffect, useState } from "react";
import { createAlertRule, getPorts } from "@/lib/api";
import { ALERT_DIRECTIONS, ALERT_METRICS, comparisonLabel } from "@/lib/alertMetrics";
import type { AlertDirection, AlertMetric, AlertUnit, Chokepoint, NewAlertRule, Port } from "@/lib/types";

interface AlertRuleFormProps {
  chokepoints: Chokepoint[];
  isSaving: boolean;
  change: (apply: (adminKey: string) => Promise<void>) => void;
}

const byName = (a: { name: string }, b: { name: string }) => a.name.localeCompare(b.name);

export default function AlertRuleForm({ chokepoints, isSaving, change }: AlertRuleFormProps) {
  const [ports, setPorts] = useState<Port[]>([]);
  const [metric, setMetric] = useState<AlertMetric>("port_wait_hours");
  const [targetId, setTargetId] = useState("");
  const [direction, setDirection] = useState<AlertDirection>("any");
  const [threshold, setThreshold] = useState(String(ALERT_METRICS.port_wait_hours.defaultThreshold));
  const [unit, setUnit] = useState<AlertUnit>("absolute");

  useEffect(() => {
    getPorts({ limit: 500 })
      .then((response) => setPorts(response.ports))
      .catch(() => {});
  }, []);

  const info = ALERT_METRICS[metric];
  const targets = [...(info.targetKind === "port" ? ports : chokepoints)].sort(byName);

  const pickMetric = (next: AlertMetric) => {
    setMetric(next);
    setTargetId("");
    setUnit("absolute");
    setThreshold(String(ALERT_METRICS[next].defaultThreshold));
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const rule: NewAlertRule = {
      metric,
      target_id: targetId ? Number(targetId) : null,
      direction,
      threshold: Number(threshold),
      unit,
    };
    change((adminKey) => createAlertRule(rule, adminKey));
  };

  return (
    <form className="alert-form" onSubmit={submit}>
      <select
        className="alert-field"
        aria-label="What to watch"
        value={metric}
        onChange={(e) => pickMetric(e.target.value as AlertMetric)}
      >
        {Object.entries(ALERT_METRICS).map(([key, m]) => (
          <option key={key} value={key}>{m.icon} {m.label}</option>
        ))}
      </select>
      {info.targetKind && (
        <select
          className="alert-field"
          aria-label="Where"
          value={targetId}
          onChange={(e) => setTargetId(e.target.value)}
        >
          <option value="">{info.targetKind === "port" ? "Any port" : "Any strait"}</option>
          {targets.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
        </select>
      )}
      <select
        className="alert-field"
        aria-label="Direction"
        value={direction}
        onChange={(e) => setDirection(e.target.value as AlertDirection)}
      >
        {Object.entries(ALERT_DIRECTIONS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
      </select>
      <span className="alert-form-word">by</span>
      <input
        className="alert-field alert-field-number"
        type="number"
        required
        min="0.1"
        max="10000"
        step="any"
        aria-label="By at least"
        value={threshold}
        onChange={(e) => setThreshold(e.target.value)}
      />
      <select
        className="alert-field"
        aria-label="Unit"
        value={unit}
        onChange={(e) => setUnit(e.target.value as AlertUnit)}
      >
        <option value="absolute">{info.unitLabel}</option>
        <option value="percent">%</option>
      </select>
      <button type="submit" className="alert-button alert-button-primary" disabled={isSaving}>Add alert</button>
      <div className="alert-form-hint">{comparisonLabel(metric)}</div>
    </form>
  );
}
