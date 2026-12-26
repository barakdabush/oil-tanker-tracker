"use client";

import { useCallback, useEffect, useState } from "react";
import { useAdminKey, type AdminAction } from "@/components/admin/useAdminKey";
import { getAlertRules, getTriggeredAlerts } from "@/lib/api";
import type { AlertRule, TriggeredAlert } from "@/lib/types";
import { ALERTS_CHANGED_EVENT } from "./OpenAlertsBadge";

const REFRESH_MS = 5 * 60_000;

/** Rules and alerts, plus `change()`, which asks for the admin key when it is missing or wrong. */
export function useAlertRules() {
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [alerts, setAlerts] = useState<TriggeredAlert[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "failed">("loading");
  const admin = useAdminKey();

  const reload = useCallback(async () => {
    try {
      const [loadedRules, loadedAlerts] = await Promise.all([getAlertRules(), getTriggeredAlerts()]);
      setRules(loadedRules);
      setAlerts(loadedAlerts);
      setStatus("ready");
    } catch {
      setStatus((previous) => (previous === "ready" ? previous : "failed"));
    }
  }, []);

  useEffect(() => {
    reload();
    const timer = setInterval(reload, REFRESH_MS);
    return () => clearInterval(timer);
  }, [reload]);

  const change = (apply: AdminAction) =>
    admin.runWithKey(async (adminKey) => {
      await apply(adminKey);
      await reload();
      window.dispatchEvent(new Event(ALERTS_CHANGED_EVENT));
    });

  return {
    rules,
    alerts,
    status,
    change,
    isSaving: admin.isRunning,
    error: admin.error,
    needsKey: admin.needsKey,
    submitKey: admin.submitKey,
    cancelKey: admin.cancelKey,
  };
}
