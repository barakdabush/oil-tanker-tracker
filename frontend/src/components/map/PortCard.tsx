import React, { useEffect } from "react";
import Link from "next/link";
import { Popup, useMap } from "react-leaflet";
import type { MedianComparison, Port, PortOverview } from "@/lib/types";
import { portLabelPosition } from "./utils";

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
  graphOpen,
  onToggleGraph,
}: {
  port: Port;
  overview: PortOverview | null;
  failed: boolean;
  onClose: () => void;
  graphOpen: boolean;
  onToggleGraph: () => void;
}) {
  const map = useMap();

  // Bring the card (which opens upwards from the square) fully into view, once per port
  useEffect(() => {
    const reveal = () =>
      map.panInside(portLabelPosition(port), { paddingTopLeft: [160, 260], paddingBottomRight: [160, 30] });
    reveal();
    // The map shrinks when the graph opens under it
    map.on("resize", reveal);
    return () => {
      map.off("resize", reveal);
    };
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
              <FigureRow label="In transit" figure={overview.inbound} />
              <FigureRow label="Avg time in port" figure={overview.time_in_port_hours} format={formatHours} />
              <FigureRow label="Avg wait time" figure={overview.wait_hours} format={formatHours} />
            </tbody>
          </table>
        )}
        <div className="port-card-footer">
          <button type="button" className="port-card-chart-btn" onClick={onToggleGraph} disabled={!overview} aria-pressed={graphOpen}>
            📈 By day
          </button>
          <span className="port-card-muted">Times: last 7 days</span>
          <Link href={`/ports?port_id=${port.id}`}>View Port Stats →</Link>
        </div>
      </div>
    </Popup>
  );
}
