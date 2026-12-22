import React, { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import Link from "next/link";
import { Popup, useMap } from "react-leaflet";
import type { MedianComparison, Port, PortOverview } from "@/lib/types";
import { portLabelPosition } from "./utils";
import PortDailyChart from "../PortDailyChart";

const formatHours = (hours: number) => `${hours}h`;

function FigureRow({
  label,
  figure,
  format = String,
}: {
  label: string;
  figure: MedianComparison;
  format?: (value: number) => string;
}) {
  const { value, median, pct_of_median: pct } = figure;
  return (
    <tr data-testid={`port-stat-${label.toLowerCase().replaceAll(" ", "-")}`}>
      <th scope="row">{label}</th>
      <td className="port-card-value">{value != null ? format(value) : "—"}</td>
      <td>{pct != null ? `${pct}%` : "—"}</td>
      <td className="port-card-muted">{median != null ? format(median) : "—"}</td>
    </tr>
  );
}

/** The selected port's figures, pinned to the map at the top of its berth square. */
export function PortCard({
  port,
  overview,
  failed,
  onClose,
}: {
  port: Port;
  overview: PortOverview | null;
  failed: boolean;
  onClose: () => void;
}) {
  const map = useMap();
  const [showChart, setShowChart] = useState(false);

  // Bring the card (which opens upwards from the square) fully into view, once per port
  useEffect(() => {
    map.panInside(portLabelPosition(port), { paddingTopLeft: [160, 260], paddingBottomRight: [160, 30] });
  }, [map, port]);

  return (
    <Popup
      position={portLabelPosition(port)}
      offset={[0, -6]}
      className="port-card-popup"
      minWidth={270}
      closeButton={false}
      closeOnClick={false}
      closeOnEscapeKey={false}
      autoClose={false}
      autoPan={false}
    >
      <div data-testid="port-card">
        <div className="port-card-header">
          <strong>⚓ {port.name}</strong>
          <button type="button" className="dock-close-btn" onClick={onClose} aria-label="Close port details">
            ✕
          </button>
        </div>
        {!overview ? (
          <div className="port-card-muted">
            {failed ? "Could not load this port. Retrying every minute." : "Loading port…"}
          </div>
        ) : (
          <table>
            <thead>
              <tr>
                <td />
                <th scope="col">Now</th>
                <th scope="col">% of median</th>
                <th scope="col">Median</th>
              </tr>
            </thead>
            <tbody>
              <FigureRow label="Inside" figure={overview.inside} />
              <FigureRow label="Waiting" figure={overview.waiting} />
              <FigureRow
                label="In transit"
                figure={{ value: overview.inbound_count, median: null, pct_of_median: null }}
              />
              <FigureRow label="Avg time in port" figure={overview.time_in_port_hours} format={formatHours} />
              <FigureRow label="Avg wait time" figure={overview.wait_hours} format={formatHours} />
            </tbody>
          </table>
        )}
        <div className="port-card-footer">
          <button type="button" className="port-card-chart-btn" onClick={() => setShowChart(true)} disabled={!overview}>
            📈 By day
          </button>
          <span className="port-card-muted">Times: last 7 days</span>
          <Link href={`/ports?port_id=${port.id}`}>View Port Stats →</Link>
        </div>
        {showChart &&
          overview &&
          createPortal(
            <PortDailyChart overview={overview} onClose={() => setShowChart(false)} />,
            document.body,
          )}
      </div>
    </Popup>
  );
}
