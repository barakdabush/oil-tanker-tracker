import React from "react";
import type { AreaPass, AreaShip } from "@/lib/types";
import { UNAVAILABLE_TEXT } from "../map/STSSatelliteSection";
import { formatUtcDateTime } from "../map/utils";
import { PassTimeline } from "./PassTimeline";
import styles from "./satelliteCompare.module.css";
import { CERTAINTIES, CERTAINTY } from "./shipCertainty";
import type { Loaded, SatelliteCompare } from "./useSatelliteCompare";

const BLANK_BELOW_SHARE = 0.05;
const WHOLE_FROM_SHARE = 0.95;

function pictureNote({ found, picture }: SatelliteCompare): string | null {
  if (picture.status === "loading") return "Loading the image…";
  if (picture.status === "failed") {
    const reason = found?.imagery_available === false ? found.imagery_unavailable_reason : null;
    return UNAVAILABLE_TEXT[reason ?? ""] ?? picture.reason;
  }
  if (picture.value.seenShare < BLANK_BELOW_SHARE) return "This pass has no image of this spot. Choose another one.";
  if (picture.value.seenShare < WHOLE_FROM_SHARE) return "The satellite saw only a part of this area.";
  return null;
}

/** The rings on the map, each with its number of ships. */
function ShipSummary({ ships }: { ships: Loaded<AreaShip[]> }) {
  if (ships.status === "loading") return <>Loading our ships at that moment…</>;
  if (ships.status === "failed") return <>{ships.reason}</>;
  if (ships.value.length === 0) {
    return <>We heard no tankers here around that time, so there is nothing to compare. Ships may still have been here.</>;
  }
  return (
    <>
      {CERTAINTIES.map((certainty) => {
        const count = ships.value.filter((ship) => ship.certainty === certainty).length;
        const { label, color, dash } = CERTAINTY[certainty];
        return count === 0 ? null : (
          <span key={certainty} className={styles.ringLabel}>
            <i style={{ border: `2px ${dash ? "dashed" : "solid"} ${color}` }} />
            {count} {label}
          </span>
        );
      })}
    </>
  );
}

function PassDetails({ compare, pass }: { compare: SatelliteCompare; pass: AreaPass }) {
  const note = pictureNote(compare);
  const passes = compare.found?.passes ?? [];
  const index = passes.indexOf(pass);
  const step = (by: number) => compare.selectPass(passes[index + by].product_id);
  return (
    <>
      <div className={styles.passRow}>
        <button type="button" onClick={() => step(-1)} disabled={index === 0} aria-label="Earlier image">◀</button>
        <div>
          <strong data-testid="satellite-pass-time">{formatUtcDateTime(pass.acquired_at)}</strong>
          <small>
            {pass.mission === "sentinel-1" ? "Radar image (Sentinel-1)" : "Photo (Sentinel-2)"}
            {pass.cloud_cover != null && ` · ${Math.round(pass.cloud_cover)}% cloud in the region`}
          </small>
        </div>
        <button type="button" onClick={() => step(1)} disabled={index === passes.length - 1} aria-label="Later image">▶</button>
      </div>
      {note && <div className={styles.note} data-testid="satellite-picture-note">{note}</div>}
      <div className={styles.ships} data-testid="satellite-ships">
        <ShipSummary ships={compare.ships} />
      </div>
      <details className={styles.help}>
        <summary>How to read this</summary>
        <p>
          Rings show where AIS, the radio signal ships send, puts each tanker at the moment of the image.
          {pass.mission === "sentinel-1" && " On radar, ships are bright spots, and a moving ship can appear some hundred metres off."}
        </p>
        <p>A ship without a ring is usually not a tanker: we follow only tankers. It is no proof of a hidden ship.</p>
        <p>A ring without a ship: it possibly moved between two reports, or its AIS position is wrong.</p>
      </details>
      <small>Contains modified Copernicus Sentinel data {new Date(pass.acquired_at).getUTCFullYear()}</small>
    </>
  );
}

/** Bar at the bottom of the map: choose a spot, then step through its satellite passes. */
export function SatelliteCompareBar({ compare }: { compare: SatelliteCompare }) {
  if (!compare.isOpen) return null;
  const { isPicking, search, found, pass } = compare;
  return (
    <div className={styles.bar} data-testid="satellite-compare-bar">
      <div className={styles.head}>
        <strong>🛰️ {isPicking ? "Tap a place on the map to see it from space" : "Satellite image and our ships"}</strong>
        {!isPicking && <button type="button" onClick={compare.startPicking}>Other place</button>}
        <button type="button" onClick={compare.close} aria-label="Close satellite images">✕</button>
      </div>
      {!isPicking && search.status === "loading" && <div className={styles.note}>Searching images of the last 30 days…</div>}
      {!isPicking && search.status === "failed" && <div className={styles.note}>{search.reason}</div>}
      {found && found.passes.length === 0 && (
        <div className={styles.note}>No satellite passed over this place in the last 30 days.</div>
      )}
      {found && pass && (
        <>
          <PassTimeline found={found} selectedId={pass.product_id} onSelect={compare.selectPass} />
          <PassDetails compare={compare} pass={pass} />
        </>
      )}
    </div>
  );
}
