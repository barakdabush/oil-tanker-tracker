"use client";

import { deleteAlertRule, updateAlertRule } from "@/lib/api";
import { ALERT_DIRECTIONS, ALERT_METRICS, comparisonLabel } from "@/lib/alertMetrics";
import type { AlertRule, TriggeredAlert } from "@/lib/types";

interface AlertRuleListProps {
  rules: AlertRule[];
  openAlerts: TriggeredAlert[];
  isSaving: boolean;
  change: (apply: (adminKey: string) => Promise<void>) => void;
}

function targetLabel(rule: AlertRule): string | null {
  const kind = ALERT_METRICS[rule.metric].targetKind;
  if (kind === null) return null;
  return rule.target_name ?? (kind === "port" ? "Any port" : "Any strait");
}

export default function AlertRuleList({ rules, openAlerts, isSaving, change }: AlertRuleListProps) {
  const saveThreshold = (rule: AlertRule, input: HTMLInputElement) => {
    const threshold = Number(input.value);
    if (threshold === rule.threshold) return;
    if (!input.checkValidity() || !(threshold > 0)) {
      input.value = String(rule.threshold);
      return;
    }
    change((adminKey) => updateAlertRule(rule.id, { threshold }, adminKey));
  };

  return (
    <ul className="alert-rule-list">
      {rules.map((rule) => {
        const info = ALERT_METRICS[rule.metric];
        const target = targetLabel(rule);
        const openCount = openAlerts.filter((a) => a.rule_id === rule.id).length;
        return (
          <li key={rule.id} className={rule.enabled ? "" : "alert-rule-paused"} data-testid="alert-rule">
            <span>
              {info.icon} <strong>{info.label}</strong>{target && ` · ${target}`} {ALERT_DIRECTIONS[rule.direction]} by
            </span>
            <input
              key={rule.threshold}
              className="alert-field alert-field-number"
              type="number"
              min="0.1"
              max="10000"
              step="any"
              aria-label={`Threshold for ${info.label}`}
              defaultValue={rule.threshold}
              disabled={isSaving}
              onBlur={(e) => saveThreshold(rule, e.currentTarget)}
              onKeyDown={(e) => e.key === "Enter" && e.currentTarget.blur()}
            />
            <span>{rule.unit === "percent" ? "%" : info.unitLabel}</span>
            {openCount > 0 && <span className="nav-alert-count" aria-label={`${openCount} open`}>{openCount}</span>}
            <span className="alert-rule-actions">
              <button
                type="button"
                className="alert-button"
                disabled={isSaving}
                onClick={() => change((adminKey) => updateAlertRule(rule.id, { enabled: !rule.enabled }, adminKey))}
              >
                {rule.enabled ? "Pause" : "Resume"}
              </button>
              <button
                type="button"
                className="alert-button"
                aria-label={`Delete ${info.label} alert`}
                disabled={isSaving}
                onClick={() => {
                  if (window.confirm("Delete this alert and its history?")) {
                    change((adminKey) => deleteAlertRule(rule.id, adminKey));
                  }
                }}
              >
                🗑
              </button>
            </span>
            <small className="alert-form-hint">{comparisonLabel(rule.metric)}</small>
          </li>
        );
      })}
    </ul>
  );
}
