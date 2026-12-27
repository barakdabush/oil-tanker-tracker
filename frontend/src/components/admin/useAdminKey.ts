"use client";

import { useState } from "react";
import { AdminKeyRejectedError } from "@/lib/api";

const ADMIN_KEY_STORAGE = "alert-rules-admin-key";

export type AdminAction = (adminKey: string) => Promise<void>;

/** Runs actions that need the admin key, and asks for the key when it is missing or wrong. */
export function useAdminKey() {
  const [actionAwaitingKey, setActionAwaitingKey] = useState<AdminAction | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (action: AdminAction, adminKey: string) => {
    setIsRunning(true);
    setError(null);
    try {
      await action(adminKey);
      localStorage.setItem(ADMIN_KEY_STORAGE, adminKey);
      setActionAwaitingKey(null);
    } catch (e) {
      if (e instanceof AdminKeyRejectedError) {
        localStorage.removeItem(ADMIN_KEY_STORAGE);
        setActionAwaitingKey(() => action);
        setError("Wrong admin key");
      } else {
        setError(e instanceof Error ? e.message : "Something went wrong");
      }
    } finally {
      setIsRunning(false);
    }
  };

  const runWithKey = (action: AdminAction) => {
    const savedKey = localStorage.getItem(ADMIN_KEY_STORAGE);
    if (savedKey) return run(action, savedKey);
    setError(null);
    setActionAwaitingKey(() => action);
  };

  return {
    runWithKey,
    isRunning,
    error,
    needsKey: actionAwaitingKey !== null,
    submitKey: (key: string) => actionAwaitingKey && run(actionAwaitingKey, key),
    cancelKey: () => {
      setActionAwaitingKey(null);
      setError(null);
    },
  };
}
