"use client";

import AdminKeyForm from "./AdminKeyForm";
import type { useAdminKey } from "./useAdminKey";

/** Asks for the admin key when an action needs it, and says why an action failed. */
export default function AdminKeyPrompt({ admin }: { admin: ReturnType<typeof useAdminKey> }) {
  if (!admin.needsKey && !admin.error) return null;
  return (
    <div className="admin-key-prompt">
      {admin.needsKey && (
        <AdminKeyForm submitLabel="Start" isSaving={admin.isRunning} onSubmit={admin.submitKey} onCancel={admin.cancelKey} />
      )}
      {admin.error && <div role="alert" className="alert-error">{admin.error}</div>}
    </div>
  );
}
