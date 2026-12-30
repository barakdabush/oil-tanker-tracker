import type { CrudeExportCheck, CrudeExportWeek } from "@/lib/types";
import styles from "./CrudeExportChart.module.css";

const millions = (kbd: number) => (kbd / 1000).toFixed(1);
const dayLabel = (day: string) =>
  new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

function describe(week: CrudeExportWeek) {
  const official = `Week to ${dayLabel(week.week_ending)}. Official ${millions(week.official_kbd)}M barrels a day`;
  if (week.ours_kbd === null) return `${official}, ours unknown`;
  return `${official}, ours ${millions(week.ours_kbd)}M from ${week.loadings} loadings`;
}

function headline({ share_pct, share_possible_pct, compared_weeks }: CrudeExportCheck) {
  if (share_pct === null) return "Not enough data yet to compare our US crude exports with the official figure";
  const low = Math.round(share_pct);
  const high = Math.round(share_possible_pct ?? share_pct);
  const share = high > low ? `${low}–${high}%` : `${low}%`;
  return `We saw ${share} of the crude the US officially exported, over ${compared_weeks} ${compared_weeks === 1 ? "week" : "weeks"}`;
}

/** Two columns per week: what the US government reports, and what our ships show. */
export default function CrudeExportChart({ check }: { check: CrudeExportCheck }) {
  const { weeks, ports } = check;
  const top = Math.max(...weeks.map((week) => Math.max(week.official_kbd, week.ours_possible_kbd ?? 0)), 1);
  const height = (kbd: number) => ({ height: `${(100 * kbd) / top}%` });
  const loading = ports.filter((port) => port.ours_kbd > 0).sort((a, b) => b.ours_kbd - a.ours_kbd);
  const silent = ports.filter((port) => port.ours_kbd === 0);

  return (
    <section className={styles.card} data-testid="crude-export-check">
      <h3>{headline(check)}</h3>
      {weeks.length > 0 && (
        <>
          <ul className={styles.legend}>
            <li><i className={styles.official} />Official (EIA)</li>
            <li><i className={styles.ours} />Ours, estimated</li>
            <li><i className={styles.possible} />Possibly crude</li>
            <li><i className={styles.missing} />We were not listening</li>
          </ul>
          <p className={styles.unit}>Million barrels a day, by last day of the week</p>
          <div className={styles.chart}>
            {weeks.map((week) => (
              <div className={styles.week} key={week.week_ending} title={describe(week)}>
                <div className={styles.columns}>
                  <div className={styles.official} style={height(week.official_kbd)} />
                  {week.ours_kbd === null ? (
                    <div className={styles.missing} style={{ height: "100%" }} data-testid="not-listening" />
                  ) : (
                    <div className={styles.stack} style={height(week.ours_possible_kbd ?? week.ours_kbd)}>
                      <div className={styles.possible} style={{ flexGrow: (week.ours_possible_kbd ?? week.ours_kbd) - week.ours_kbd }} />
                      <div className={styles.ours} style={{ flexGrow: week.ours_kbd }} />
                    </div>
                  )}
                </div>
                <span>{dayLabel(week.week_ending)}</span>
              </div>
            ))}
          </div>
        </>
      )}

      <p className={styles.note}>
        EIA is the energy office of the US government. Its figure does not come from ship signals, so it is a fair test of
        ours. We count foreign tankers that load at the US ports we follow. We miss other ports, and crude that leaves by
        pipeline.
        {loading.length > 0 && ` We saw loading at ${loading.map((port) => `${port.name} (${millions(port.ours_kbd)}M)`).join(", ")}.`}
        {silent.length > 0 && ` We saw none at ${silent.map((port) => port.name).join(", ")}.`}
      </p>

      {weeks.length > 0 && (
        <details>
          <summary>Show as table (thousand barrels a day)</summary>
          <div className={styles.tableWrap}>
            <table>
              <thead>
                <tr>
                  <th>Week to</th><th>Official</th><th>Ours</th><th>With possible crude</th><th>Loadings</th><th>Draft unknown</th>
                </tr>
              </thead>
              <tbody>
                {weeks.map((week) => (
                  <tr key={week.week_ending}>
                    <th>{week.week_ending}</th>
                    <td>{Math.round(week.official_kbd)}</td>
                    <td>{week.ours_kbd === null ? "Unknown" : Math.round(week.ours_kbd)}</td>
                    <td>{week.ours_possible_kbd === null ? "Unknown" : Math.round(week.ours_possible_kbd)}</td>
                    <td>{week.ours_kbd === null ? "Unknown" : week.loadings}</td>
                    <td>{week.ours_kbd === null ? "Unknown" : week.unmeasured_calls}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}
