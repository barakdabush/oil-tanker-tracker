import type { OtherIdentity } from "@/lib/types";
import { PROBABLY_SAME_SHIP } from "../map/trailGaps";
import styles from "./stsJourney.module.css";

const countryNames = new Intl.DisplayNames(["en"], { type: "region" });

const formatDay = (time: string) =>
  new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

function Identity({ identity: { mmsi, name, flag, first_seen, last_seen, newer, source, probable } }: { identity: OtherIdentity }) {
  return (
    <div>
      {newer ? "Later" : "Previously"}: <b>{name || "no name"}</b>
      {flag && ` · ${countryNames.of(flag)}`} · MMSI {mmsi} · {formatDay(first_seen)} – {formatDay(last_seen)}
      {source === "gfw" && " · from Global Fishing Watch"}
      {probable && ` · ${PROBABLY_SAME_SHIP}`}
    </div>
  );
}

/** Names and radio numbers the same ship used before or after the one shown; the older ones fold away. */
export function OtherIdentities({ identities }: { identities?: OtherIdentity[] }) {
  if (!identities?.length) return null;
  const [newest, ...older] = identities;
  return (
    <div data-testid="other-identities" className={styles.identities} title="The same ship, recognised by its IMO number, which never changes">
      <Identity identity={newest} />
      {older.length > 0 && (
        <details>
          <summary>{older.length} older</summary>
          {older.map((identity) => <Identity key={`${identity.mmsi}-${identity.name}`} identity={identity} />)}
        </details>
      )}
    </div>
  );
}
