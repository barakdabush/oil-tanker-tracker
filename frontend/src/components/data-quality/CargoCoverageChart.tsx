import type { CargoCoverage, CargoCoverageResponse } from "@/lib/types";
import styles from "./CargoCoverageChart.module.css";

type CountKey = Exclude<keyof CargoCoverage, "size_class" | "ships">;

const SEGMENTS = [
  { kind: "sourced", label: "From a source" },
  { kind: "estimated", label: "Estimated" },
  { kind: "gas", label: "Gas carrier, not weighed" },
  { kind: "unknown", label: "Unknown" },
] as const;

type Kind = (typeof SEGMENTS)[number]["kind"];

const BARS: { name: string; parts: { key: CountKey; kind: Kind }[] }[] = [
  {
    name: "Capacity",
    parts: [
      { key: "capacity_sourced", kind: "sourced" },
      { key: "capacity_estimated", kind: "estimated" },
      { key: "capacity_unknown", kind: "unknown" },
    ],
  },
  {
    name: "On board",
    parts: [
      { key: "cargo_estimated", kind: "estimated" },
      { key: "cargo_gas", kind: "gas" },
      { key: "cargo_unknown", kind: "unknown" },
    ],
  },
];

const percent = (count: number, total: number) => (total ? Math.round((100 * count) / total) : 0);
const capacityKnown = (row: CargoCoverage) => row.capacity_sourced + row.capacity_estimated;
const sizeName = (row: CargoCoverage) => row.size_class ?? "Size unknown";

function SizeGroup({ name, row }: { name: string; row: CargoCoverage }) {
  return (
    <div className={styles.group} data-testid={`coverage-${name}`}>
      <div className={styles.size}>
        {name}
        <span>{row.ships.toLocaleString("en-US")} ships</span>
      </div>
      <div>
        {BARS.map((bar) => {
          const known = bar.name === "Capacity" ? capacityKnown(row) : row.cargo_estimated;
          return (
            <div className={styles.line} key={bar.name}>
              <span className={styles.barName}>{bar.name}</span>
              <div className={styles.bar}>
                {bar.parts.map(({ key, kind }) =>
                  row[key] ? (
                    <div
                      key={key}
                      className={styles[kind]}
                      style={{ flexGrow: row[key] }}
                      title={`${bar.name}, ${SEGMENTS.find((s) => s.kind === kind)?.label}: ${row[key]} ships (${percent(row[key], row.ships)}%)`}
                    />
                  ) : null,
                )}
              </div>
              <span className={styles.value}>{percent(known, row.ships)}%</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Two bars per ship size: how much the ship can carry, and how much it carries now. */
export default function CargoCoverageChart({ coverage }: { coverage: CargoCoverageResponse }) {
  const { total, sizes } = coverage;
  return (
    <section className={styles.card}>
      <h3 data-testid="coverage-headline">
        We know the capacity of {percent(capacityKnown(total), total.ships)}% of tankers, and the cargo on board of{" "}
        {percent(total.cargo_estimated, total.ships)}%
      </h3>
      <ul className={styles.legend}>
        {SEGMENTS.map((segment) => (
          <li key={segment.kind}>
            <i className={styles[segment.kind]} />
            {segment.label}
          </li>
        ))}
      </ul>

      <SizeGroup name="All sizes" row={total} />
      {sizes.map((row) => (
        <SizeGroup key={sizeName(row)} name={sizeName(row)} row={row} />
      ))}

      <p className={styles.note}>
        Capacity is the weight a ship can carry (deadweight). Cargo on board is always an estimate. Tankers heard in the
        last {coverage.window_days} days. Counted {new Date(coverage.checked_at).toISOString().slice(0, 16).replace("T", " ")} UTC.
      </p>

      <details>
        <summary>Show as table (ships)</summary>
        <div className={styles.tableWrap}>
          <table>
            <thead>
              <tr>
                <th>Size</th>
                <th>Ships</th>
                <th>Capacity: source</th>
                <th>Capacity: estimated</th>
                <th>Capacity: unknown</th>
                <th>On board: estimated</th>
                <th>On board: gas</th>
                <th>On board: unknown</th>
              </tr>
            </thead>
            <tbody>
              {[...sizes, total].map((row, index) => (
                <tr key={index}>
                  <th>{index === sizes.length ? "All sizes" : sizeName(row)}</th>
                  <td>{row.ships}</td>
                  {BARS.flatMap((bar) => bar.parts).map(({ key }) => (
                    <td key={key}>{row[key]}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
