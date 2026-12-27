# River barges are not shown

River tank barges, such as those on the Rhine, carry oil inland that a sea tanker already brought. They are left out when
data is read, and stay in the database. On 26 December 2026 they were about 16% of the ships shown in 24 hours and about
0.2% of the oil on water.

A ship counts as a river barge when all of this is true (`backend/app/utils/port_zones.py`):

| | Limit |
|---|---|
| IMO number | none, or one with a wrong check digit. A valid number always protects a ship |
| Country of the MMSI | Netherlands, Belgium, Germany, Switzerland, Luxembourg, France, Austria, Hungary, Slovakia, Czechia, Serbia |
| Size or call sign | up to 136 m long and up to 24 m wide, **or** a river call sign: two letters and four digits, such as OT5302 |
| Deadweight | under 8,000 t, or unknown. Our own estimate from the size counts as unknown |

- **Why the IMO number:** sea-going ships have one for life; river barges have another kind of number.
- **Why the country:** many small coastal tankers, most of them Japanese, have no IMO number either. They stay.
- **Why our estimate does not count:** it is made from the length and width, so it tells nothing new, and it gives 9,000 t for a barge of
  135 x 14 m. Until 26 December 2026 it kept 139 of the largest barges visible.
- **Why the call sign:** it does not depend on the size, which some barges send wrong (511 x 63 m) or not at all. Sea-going ships of these
  countries have four letters. All 26 ships that this hid on 27 December 2026 were heard only on rivers, canals and in ports for 30 days.
- **An unknown length or width** alone never makes a ship a barge.
- **Countries on the lower Danube with a sea coast** (Romania, Bulgaria, Ukraine, Croatia) are not in the list. We hardly hear that river.

One rule, three forms: `commercial_tanker_filter` for queries, `COMMERCIAL_TANKER_SQL_PREDICATE` (made from it) for raw SQL, and
`is_inland_tank_barge` in Python. Tests compare them. Counts of rows about ships, such as open AIS gaps, need `of_shown_ship`.
The check `river_barges_shown` (`data-checks.md`) looks at places (no tanker sails above Duisburg), and at ships with a river call sign that a
known weight keeps visible.

## Marked on the charts

The daily counts of dark ships, new and ended AIS gaps and idle ships step down when the rule goes live. A dotted line marks the
day. It is found in the stored snapshots, which hold the version of the rule (`SHOWN_SHIPS_RULE`). Version 3 hid 26 more barges on
27 December 2026. At most 3 of them were among some 1,600 dark ships, too few to see as a step, so the mark stays at version 2 (`BARGES_HIDDEN_SINCE_RULE`).

## Known limits

- **Not proven against a register.** Position, call sign and destination of the hidden ships fit river barges, except perhaps
  DEMI-K (MMSI 244922000), whose call sign looks like that of a sea-going ship.
- **Shown, but barges:** three without a river call sign: STAVO, AQUA TEAM and one with a garbled name (244650974).
- **Shown, perhaps a barge:** EMMA (244044538) was heard at sea off Zeebrugge. Its known weight is probably that of another EMMA in the Gulf.

## Everywhere the same

The rule is applied when data is read, so it reaches past days at once: port cargo, the cargo charts, the AI briefing, schedules and
traffic lanes. The cargo columns of the daily snapshots (`oil_market_snapshots`) are counted again for all days at every start of the
worker, so those charts have no step and need no mark. `fleet_counts.py` holds the counts that more than one screen names.

`tests/ais/test_one_rule_for_ships.py` reads the code and fails when a query on a table with ships lacks the rule. Its list of exceptions
gives the reason of each one. Those that start with "NOT DONE YET" still include barges:

- in the daily snapshots: active ships, in transit, at port, new and ended AIS gaps, strait
  transits by the old count (`chokepoint_transits`), waiting ships, floating storage,
  ships in transit laden and in ballast, port congestion and port waits. The forecast models read some of these, so they change together
  with their history, and with a new test of the forecast. Most of their replacements without barges are already
  counted (`fleet-movement.md`). The average speed has moved there: no forecast used it.

`port_daily_stats` keeps the count at midnight with barges. Only the port figures of the daily snapshots and the check of
`port_presence_daily` use it (`port-graph.md`).
