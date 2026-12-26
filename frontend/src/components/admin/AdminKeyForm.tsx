"use client";

import { useState } from "react";

interface AdminKeyFormProps {
  submitLabel?: string;
  isSaving: boolean;
  onSubmit: (key: string) => void;
  onCancel: () => void;
}

export default function AdminKeyForm({ submitLabel = "Save", isSaving, onSubmit, onCancel }: AdminKeyFormProps) {
  const [key, setKey] = useState("");
  return (
    <form
      className="alert-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (key.trim()) onSubmit(key.trim());
      }}
    >
      <input
        className="alert-field"
        type="password"
        autoFocus
        autoComplete="current-password"
        aria-label="Admin key"
        placeholder="Admin key"
        value={key}
        onChange={(e) => setKey(e.target.value)}
      />
      <button type="submit" className="alert-button alert-button-primary" disabled={isSaving || !key.trim()}>
        {submitLabel}
      </button>
      <button type="button" className="alert-button" onClick={onCancel}>Cancel</button>
    </form>
  );
}
