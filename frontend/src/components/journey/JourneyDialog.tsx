"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";

const RANGES = [7, 14, 30];

export const journeyButtonStyle = (active = false) => ({
  padding: "3px 10px",
  fontSize: 11,
  borderRadius: 6,
  cursor: "pointer",
  border: `1px solid ${active ? "#22d3ee" : "var(--border)"}`,
  background: active ? "rgba(34,211,238,0.15)" : "transparent",
  color: active ? "#22d3ee" : "var(--text-muted)",
});

interface JourneyDialogProps {
  label: string;
  title: ReactNode;
  days: number;
  onDays: (days: number) => void;
  onClose: () => void;
  maxWidth?: number;
  rangePrefix?: string;
  actions?: ReactNode;
  children: ReactNode;
}

/** Overlay shared by the one-ship and the ship-to-ship journeys. */
export function JourneyDialog({ label, title, days, onDays, onClose, maxWidth = 640, rangePrefix = "", actions, children }: JourneyDialogProps) {
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onClick={onClose}
      style={{ position: "fixed", inset: 0, zIndex: 2000, background: "rgba(2,6,23,0.7)", display: "flex", alignItems: "center", justifyContent: "center", padding: 12 }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{ width: `min(${maxWidth}px, 100%)`, maxHeight: "92vh", display: "flex", flexDirection: "column", background: "var(--bg-card)", border: "1px solid var(--border)", borderRadius: 10 }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "10px 16px", borderBottom: "1px solid var(--border)", flexWrap: "wrap" }}>
          <h3 style={{ margin: 0, fontSize: 14, flex: 1 }}>{title}</h3>
          {actions}
          {RANGES.map((range) => (
            <button key={range} type="button" style={journeyButtonStyle(days === range)} aria-pressed={days === range} title={rangePrefix ? `${range} days before and after the meeting` : `Last ${range} days`} onClick={() => onDays(range)}>
              {rangePrefix}{range}d
            </button>
          ))}
          <button type="button" style={journeyButtonStyle()} aria-label="Close journey" onClick={onClose}>✕</button>
        </div>
        <div style={{ overflowY: "auto", padding: "12px 16px" }}>{children}</div>
      </div>
    </div>
  );
}

/** Button that opens a journey dialog above the map. */
export function OpenJourneyButton({ label, renderDialog }: { label: string; renderDialog: (close: () => void) => ReactNode }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        data-testid="journey-btn"
        onClick={() => setOpen(true)}
        style={{ alignSelf: "flex-start", padding: "5px 12px", fontSize: 12, fontWeight: 600, borderRadius: 6, cursor: "pointer", border: "1px solid #22d3ee", background: "rgba(34,211,238,0.1)", color: "#22d3ee" }}
      >
        {label}
      </button>
      {open && createPortal(renderDialog(() => setOpen(false)), document.body)}
    </>
  );
}
