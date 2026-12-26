"use client";

import { useState } from "react";
import AdminKeyForm from "@/components/admin/AdminKeyForm";
import type { Chokepoint } from "@/lib/types";
import AlertRuleForm from "./AlertRuleForm";
import AlertRuleList from "./AlertRuleList";
import TriggeredAlertRow from "./TriggeredAlertRow";
import { useAlertRules } from "./useAlertRules";

/** The alerts that are open now, and the rules that raise them. */
export default function AlertCenter({ chokepoints }: { chokepoints: Chokepoint[] }) {
  const { rules, alerts, status, isSaving, error, change, needsKey, submitKey, cancelKey } = useAlertRules();
  const [showRules, setShowRules] = useState(false);

  const openAlerts = alerts.filter((a) => a.resolved_at === null);
  const endedAlerts = alerts.filter((a) => a.resolved_at !== null);

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="alert-center">
      <div className="panel-header" style={{ flexWrap: "wrap", gap: 10 }}>
        <h3>🔔 My alerts</h3>
        <button
          type="button"
          className="alert-button"
          aria-expanded={showRules}
          onClick={() => setShowRules((shown) => !shown)}
        >
          {showRules ? "Close" : "＋ Add or edit alerts"}
        </button>
      </div>

      {showRules && (
        <div className="alert-rules" data-testid="alert-rules">
          <AlertRuleForm chokepoints={chokepoints} isSaving={isSaving} change={change} />
          {needsKey && <AdminKeyForm isSaving={isSaving} onSubmit={submitKey} onCancel={cancelKey} />}
          {error && <div role="alert" className="alert-error">{error}</div>}
          <AlertRuleList rules={rules} openAlerts={openAlerts} isSaving={isSaving} change={change} />
        </div>
      )}

      <div className="panel-body">
        {openAlerts.map((alert) => <TriggeredAlertRow key={alert.id} alert={alert} />)}
        {openAlerts.length === 0 && (
          <div className="alert-empty">
            {status === "loading" && "Loading alerts…"}
            {status === "failed" && "Could not load alerts"}
            {status === "ready" && "✓ Nothing unusual now"}
          </div>
        )}
        {endedAlerts.length > 0 && (
          <details className="alert-ended">
            <summary>Ended in the last 7 days ({endedAlerts.length})</summary>
            <p className="alert-ended-note">Values and periods are from the last check before each alert ended.</p>
            {endedAlerts.map((alert) => <TriggeredAlertRow key={alert.id} alert={alert} />)}
          </details>
        )}
      </div>
    </div>
  );
}
