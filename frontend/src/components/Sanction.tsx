import type { SanctionMatch, Vessel } from "@/lib/types";

const CERTAIN = "#f87171";
const POSSIBLE = "#fbbf24";

/** Red for a ship on the US list, amber when it is only possibly that ship. */
export function SanctionBadge({ vessel }: { vessel?: Pick<Vessel, "is_sanctioned" | "sanctions_program" | "sanction"> | null }) {
  const certain = vessel?.is_sanctioned;
  if (!certain && !vessel?.sanction) return null;
  const color = certain ? CERTAIN : POSSIBLE;
  return (
    <span
      data-testid="sanction-badge"
      style={{
        background: `${color}2e`,
        color,
        border: `1px ${certain ? "solid" : "dashed"} ${color}73`,
        borderRadius: 9999,
        padding: "2px 8px",
        fontSize: 10,
        fontWeight: 700,
        letterSpacing: "0.03em",
        whiteSpace: "nowrap",
      }}
    >
      {certain ? `⛔ OFAC · ${vessel.sanctions_program || "sanctioned"}` : "Possibly sanctioned"}
    </span>
  );
}

const CONFIRMED = { imo: "The IMO matches too.", name: "The name matches too.", callsign: "The call sign matches too." };

/** For example "Probably the same ship as MMSI 613442805, on the US list as BAY GLOBAL (IRAN), matched by IMO 9408695." */
export function describeSanction(match: SanctionMatch): string {
  const { certain, program, listed_name, matched_on, matched_number, confirmed_by, same_ship_mmsi } = match;
  const listing = `on the US list as ${listed_name} (${program})`;
  if (matched_on === "imo" && same_ship_mmsi == null && !certain) {
    return `This ship recently also sent IMO ${matched_number}, which is ${listing}.`;
  }
  const ship =
    same_ship_mmsi == null ? "This ship is" : `${certain ? "The same ship as" : "Probably the same ship as"} MMSI ${same_ship_mmsi},`;
  if (matched_on === "imo") return `${ship} ${listing}, matched by IMO ${matched_number}.`;
  if (confirmed_by) return `${ship} ${listing}, matched by MMSI ${matched_number}. ${CONFIRMED[confirmed_by]}`;
  const unconfirmed = "No IMO, name or call sign confirms it, and an MMSI can pass to another ship.";
  const sender = same_ship_mmsi == null ? "this ship" : "a record of probably the same ship";
  return `MMSI ${matched_number}, used by ${sender}, is ${listing}. ${unconfirmed}`;
}

export function SanctionReason({ match }: { match?: SanctionMatch | null }) {
  if (!match) return null;
  return (
    <div data-testid="sanction-reason" style={{ fontSize: 11, lineHeight: 1.45, color: match.certain ? CERTAIN : POSSIBLE }}>
      {!match.certain && <b>Possibly sanctioned: </b>}
      {describeSanction(match)}
    </div>
  );
}
