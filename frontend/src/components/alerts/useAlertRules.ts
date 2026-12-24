"use client";

import { useCallback, useEffect, useState } from "react";
import { AdminKeyRejectedError, getAlertRules, getTriggeredAlerts } from "@/lib/api";
import type { AlertRule, TriggeredAlert } from "@/lib/types";
import { ALERTS_CHANGED_EVENT } from "./OpenAlertsBadge";

const ADMIN_KEY_STORAGE = "alert-rules-admin-key";
const REFRESH_MS = 5 * 60_000;

type RuleChange = (adminKey: string) => Promise<void>;

/** Rules and alerts, plus `change()`, which asks for the admin key when it is missing or wrong. */
export function useAlertRules() {
  const [rules, setRules] = useState<AlertRule[]>([]);
  const [alerts, setAlerts] = useState<TriggeredAlert[]>([]);
  const [status, setStatus] = useState<"loading" | "ready" | "failed">("loading");
  const [changeAwaitingKey, setChangeAwaitingKey] = useState<RuleChange | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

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

  const run = async (apply: RuleChange, adminKey: string) => {
    setIsSaving(true);
    setError(null);
    try {
      await apply(adminKey);
      localStorage.setItem(ADMIN_KEY_STORAGE, adminKey);
      setChangeAwaitingKey(null);
      await reload();
      window.dispatchEvent(new Event(ALERTS_CHANGED_EVENT));
    } catch (e) {
      if (e instanceof AdminKeyRejectedError) {
        localStorage.removeItem(ADMIN_KEY_STORAGE);
        setChangeAwaitingKey(() => apply);
        setError("Wrong admin key");
      } else {
        setError(e instanceof Error ? e.message : "Could not save");
      }
    } finally {
      setIsSaving(false);
    }
  };

  const change = (apply: RuleChange) => {
    const savedKey = localStorage.getItem(ADMIN_KEY_STORAGE);
    if (savedKey) return run(apply, savedKey);
    setError(null);
    setChangeAwaitingKey(() => apply);
  };

  return {
    rules,
    alerts,
    status,
    isSaving,
    error,
    change,
    needsKey: changeAwaitingKey !== null,
    submitKey: (key: string) => changeAwaitingKey && run(changeAwaitingKey, key),
    cancelKey: () => {
      setChangeAwaitingKey(null);
      setError(null);
    },
  };
}
