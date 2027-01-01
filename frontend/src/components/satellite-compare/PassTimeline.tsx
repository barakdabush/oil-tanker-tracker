import React from "react";
import type { AreaPass, AreaPassesResponse } from "@/lib/types";
import { formatUtcDateTime } from "../map/utils";
import styles from "./satelliteCompare.module.css";

const ROWS = [
  { mission: "sentinel-1", label: "Radar" },
  { mission: "sentinel-2", label: "Photo" },
] as const;

const formatDay = (time: string) =>
  new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function describePass(pass: AreaPass): string {
  const kind = pass.mission === "sentinel-1" ? "Radar" : "Photo";
  const cloud = pass.cloud_cover == null ? "" : `, ${Math.round(pass.cloud_cover)}% cloud in the region`;
  return `${kind} ${formatUtcDateTime(pass.acquired_at)}${cloud}`;
}

/** The passes of the last 30 days as dots on a time line. A cloudy photo is a faint dot. */
export function PassTimeline({
  found,
  selectedId,
  onSelect,
}: {
  found: AreaPassesResponse;
  selectedId: string | null;
  onSelect: (id: string) => void;
}) {
  const start = Date.parse(found.searched_from);
  const span = Date.parse(found.searched_until) - start;
  return (
    <div className={styles.timeline} role="group" aria-label="Satellite passes of the last 30 days">
      {ROWS.map(({ mission, label }) => (
        <div key={mission} className={styles.timelineRow}>
          <span>{label}</span>
          <div className={styles.track}>
            {found.passes.filter((pass) => pass.mission === mission).map((pass) => (
              <button
                key={pass.product_id}
                type="button"
                data-testid="satellite-pass-dot"
                aria-pressed={pass.product_id === selectedId}
                aria-label={describePass(pass)}
                title={describePass(pass)}
                onClick={() => onSelect(pass.product_id)}
                style={{
                  left: `${((Date.parse(pass.acquired_at) - start) / span) * 100}%`,
                  opacity: pass.product_id === selectedId ? 1 : 1 - 0.75 * ((pass.cloud_cover ?? 0) / 100),
                }}
              />
            ))}
          </div>
        </div>
      ))}
      <div className={styles.timelineDates}>
        <span>{formatDay(found.searched_from)}</span>
        <span>{formatDay(found.searched_until)}</span>
      </div>
    </div>
  );
}
