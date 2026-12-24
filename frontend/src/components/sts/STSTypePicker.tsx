"use client";

import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import type { STSEvent } from "@/lib/types";
import { DRAFT_RULE, SMALL_TANKER_RULE, STS_TYPES, typeOf } from "./stsTypes";
import styles from "./stsTypePicker.module.css";
import type { STSTypeFilter } from "./useSTSTypeFilter";

interface PickerProps {
  events: STSEvent[];
  filter: STSTypeFilter;
}

function PickerDialog({ events, filter, onClose }: PickerProps & { onClose: () => void }) {
  useEffect(() => {
    const closeOnEscape = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", closeOnEscape);
    return () => window.removeEventListener("keydown", closeOnEscape);
  }, [onClose]);

  return (
    <div role="dialog" aria-modal="true" aria-label="STS event types" className={styles.backdrop} onClick={onClose}>
      <div className={styles.card} onClick={(e) => e.stopPropagation()}>
        <div className={styles.header}>
          <h3>Which STS events to show</h3>
          <button type="button" aria-label="Close event types" onClick={onClose}>✕</button>
        </div>
        {STS_TYPES.map(({ id, label, definition }) => (
          <label key={id} className={styles.type}>
            <input type="checkbox" checked={!filter.hidden.includes(id)} onChange={() => filter.toggle(id)} />
            <span>
              <b>{label}</b> ({events.filter((event) => typeOf(event) === id).length})
              <small>{definition}</small>
            </span>
          </label>
        ))}
        <p className={styles.note}>
          Each event gets exactly one type: the first in this list that fits. {SMALL_TANKER_RULE} {DRAFT_RULE}
        </p>
      </div>
    </div>
  );
}

/** Button that opens the list of STS types, each with its exact rule and a switch. */
export function STSTypePicker({ events, filter, className }: PickerProps & { className: string }) {
  const [open, setOpen] = useState(false);
  const shown = events.filter(filter.isShown).length;
  return (
    <>
      <button type="button" data-testid="sts-type-btn" className={className} title="Choose which ship-to-ship events to show" onClick={() => setOpen(true)}>
        <span>⚠️</span>
        <span>STS {shown === events.length ? shown : `${shown}/${events.length}`}</span>
      </button>
      {open && createPortal(<PickerDialog events={events} filter={filter} onClose={() => setOpen(false)} />, document.body)}
    </>
  );
}
