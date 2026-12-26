# Inland barges are not shown

River tank barges, such as those on the Rhine, move oil inside a country. They are no part of oil at sea, so they
are left out when data is read. They stay in the database.

A ship counts as an inland barge when all of this is true (`backend/app/utils/port_zones.py`):

| | Limit |
|---|---|
| Length | up to 135 m |
| Width | up to 11.5 m, or up to 12 m when it has no valid IMO number |
| Deadweight | under 8,000 t, or unknown |

- **Why 12 m:** AIS sends the width in whole metres, so a barge of 11.45 m arrives as 12 m. Until 26 December 2026 only
  11.5 m was checked, and about 11% of the ships shown were barges.
- **Why the IMO number:** some small sea-going tankers are 12 m wide too, and those have one. A number with a wrong check digit
  does not count.
- **An unknown length or width** never makes a ship a barge.

One rule, three forms: `commercial_tanker_filter` for queries, `COMMERCIAL_TANKER_SQL_PREDICATE` (made from it) for raw SQL, and
`is_inland_tank_barge` in Python. Tests compare them. Counts of rows about ships, such as open AIS gaps, need `of_shown_ship`.

## Known limits

- **Hidden, but sea-going:** small coastal tankers without an IMO number, mostly Japanese (about 15 on 26 December 2026), and ships
  up to 11.5 m wide even with an IMO number.
- **Shown, but barges:** wider river tankers. About 250 ships 13 to 23 m wide without an IMO number, with a Dutch, Belgian, German,
  Swiss, Luxembourg or French flag, were near European rivers and ports on that day.
- **Still with barges:** `port_daily_stats` and what is made from it (berth capacity, average berthed), port calls, cargo events and
  waiting times.
