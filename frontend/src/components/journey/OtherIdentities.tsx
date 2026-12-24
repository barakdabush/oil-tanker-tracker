import type { OtherIdentity } from "@/lib/types";
import styles from "./stsJourney.module.css";

const countryNames = new Intl.DisplayNames(["en"], { type: "region" });

const formatDay = (time: string) =>
  new Date(time).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

/** Names and radio numbers the same ship used before or after the one shown. */
export function OtherIdentities({ identities }: { identities?: OtherIdentity[] }) {
  if (!identities?.length) return null;
  return (
    <ul data-testid="other-identities" className={styles.identities} title="The same ship, recognised by its IMO number, which never changes">
      {identities.map(({ mmsi, name, flag, first_seen, last_seen, newer }) => (
        <li key={`${mmsi}-${name}`}>
          {newer ? "Later" : "Previously"}: <b>{name || "no name"}</b>
          {flag && ` · ${countryNames.of(flag)}`} · MMSI {mmsi} · {formatDay(first_seen)} – {formatDay(last_seen)}
        </li>
      ))}
    </ul>
  );
}
