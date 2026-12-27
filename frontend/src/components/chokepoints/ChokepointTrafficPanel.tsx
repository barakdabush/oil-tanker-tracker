"use client";

import { useEffect, useState } from "react";
import { getChokepointTraffic } from "@/lib/api";
import type { ChokepointTraffic } from "@/lib/types";
import ChokepointHistoryChart from "./ChokepointHistoryChart";
import ChokepointRow from "./ChokepointRow";
import { byUnusualFirst, describeUnusual, shownCount } from "./traffic";

/** Tankers per day at every chokepoint against normal, the unusual ones first. */
export default function ChokepointTrafficPanel() {
  const [chokepoints, setChokepoints] = useState<ChokepointTraffic[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [openId, setOpenId] = useState<number | null>(null);

  useEffect(() => {
    getChokepointTraffic()
      .then((rows) => setChokepoints(Array.isArray(rows) ? byUnusualFirst(rows) : []))
      .catch(() => setFailed(true));
  }, []);

  const scale = 1.02 * Math.max(1, ...(chokepoints ?? []).flatMap((c) => [shownCount(c).perDay ?? 0, shownCount(c).usual ?? 0]));

  return (
    <div className="panel animate-in" style={{ marginBottom: 24 }} data-testid="chokepoint-traffic">
      <div className="panel-header" style={{ display: "block" }}>
        <h3 style={{ margin: 0 }}>Tankers through the world&apos;s narrow sea lanes</h3>
        {chokepoints && (
          <div style={{ fontSize: 14, color: "var(--text-primary)", marginTop: 6 }} data-testid="chokepoint-headline">
            {describeUnusual(chokepoints)}
          </div>
        )}
        <div style={{ fontSize: 12, color: "var(--text-secondary)", marginTop: 6 }}>
          Bar: tankers per day, average of 7 days. <span style={{ color: "var(--text-primary)" }}>┃</span> normal, or a year ago.
          Tap a place to see its days.
        </div>
      </div>
      <div className="panel-body">
        {failed && <div style={{ color: "var(--text-secondary)" }}>The numbers could not be loaded.</div>}
        {!failed && !chokepoints && <div className="loading-spinner" />}
        {chokepoints?.length === 0 && <div style={{ color: "var(--text-secondary)" }}>No numbers yet.</div>}
        {chokepoints?.map((chokepoint) => (
          <div key={chokepoint.id} style={{ borderTop: "1px solid var(--border)" }}>
            <ChokepointRow
              chokepoint={chokepoint}
              scale={scale}
              isOpen={openId === chokepoint.id}
              onToggle={() => setOpenId(openId === chokepoint.id ? null : chokepoint.id)}
            />
            {openId === chokepoint.id && <ChokepointHistoryChart chokepoint={chokepoint} />}
          </div>
        ))}
        <div style={{ fontSize: 12, color: "var(--text-muted)", marginTop: 12 }}>
          Our own count takes ships we heard on one side and then on the other, so it is a minimum. The satellite count
          (IMF PortWatch) comes some days late. The two are never added together.
        </div>
      </div>
    </div>
  );
}
