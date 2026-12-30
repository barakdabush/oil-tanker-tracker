# How the tankers move

How many tankers sail, and how fast, per finished UTC day. Table `fleet_movement_daily`, API
`/api/global-oil-features/fleet-movement`, code `backend/app/services/fleet_movement.py`.
"Average Fleet Speed" on the Market page is `moving_speed_kn`.

## Why

`avg_fleet_speed` of the daily snapshots was the average of the last speed of every ship we heard, also of ships that lie
still. So it followed what we can hear, not the market. When our new sources brought many ships at anchor in November 2026 it
fell from about 5.8 to 3.2 knots, in the same weeks in which oil became cheaper. That gave a correlation of 0.85 with the oil
price that means nothing: against the daily change of the price it is about 0.1.
The old values are out of the table since 27 December 2026 (kept in `data_repair_undo`), and all days were worked out again.

## What counts

| | |
|---|---|
| Ships | the shared rule (`inland-barges.md`), each ship once, also when its MMSI changed |
| Moves | faster than 3 knots in at least half of the hours in which we know its speed |
| Speed of a ship | the average of the hours in which it moved. Hours first, as a sailing ship sends more often |
| Speed of the fleet | the average of the ships that move, each ship once |
| Loaded, empty | from the draft of that day (`determine_cargo_status`). Not clear: in neither |
| Too few | no number with fewer than 100 ships. Speeds of sailing tankers differ by 3 knots (standard deviation, 460 ships on 27 December 2026), so 100 ships give the average to about 0.6 knots |
| Unknown | days without data, gaps before the first stored gap, states before the first stored state. Never 0 |

## Possibly dark and floating storage, per day

`daily_ship_counts.py` is the one calculation for the daily snapshots and for `fleet_movement_daily`. A ship counts for a day when
it was so at any moment of that day, so a day can be higher than the number now.

| | |
|---|---|
| Possibly dark | silent for 6 hours or more, after sailing where we hear ships: the rule of the Dashboard (`dark_ships.py`). The last reason of a silence counts, so a day can still change a little when a ship comes back |
| Floating storage | loaded, and still at sea, away from ports, for 7 days (`port_clock.py`). The week goes on after a silence of up to 48 hours in total, or a sailing state of under 3 hours, if the ship is within 20 km |
| Unknown | possibly dark: before we stored the reason of a silence, in late December 2026. Floating storage: the first week with ship states |

Until 30 December 2026 the daily "dark" count was every silent ship, also in port (1,000 to 2,700 a day). Floating storage was almost
always 0: when a ship reached the week its state got a new name, which started a new week. All stored days are counted again when the
worker starts, and the old numbers are kept in `data_repair_undo`.

Not proven: neither count was checked against another source. A ship that drifts slowly for a week also counts as floating storage.

## When our coverage changes

- `is_coverage_step` marks a day on which we heard at least a fifth more or fewer ships than the day before, or that follows a
  day without data. The chart on the Market page has a dotted line there. A slow change, or a new source for one region only, is not marked.
- `same_ships_...` compare only the ships that we heard on both days, so a new source does not move them.

## Known limits

- Cargo of past days uses the draft of that day, but the draft range of the ship as we know it now. So a test of a forecast on
  the past knows a little more than it could have known.
- The number of ships that sail still follows our coverage. The share does too, when a source hears mostly ports.
- The speed does so a little, because it differs per sea. On 20 and 24 November and 19 and 23 December 2026, ships in the Baltic
  sailed at 10.6 to 11.5 knots and those at Singapore at 8.7 to 9.2. So compare days with the same ships, not the plain speed.
- Strait passages are not repeated here: `/api/chokepoints/{id}/history` has them per day, null when unknown (`chokepoints.md`).
- Port congestion is not here yet. It comes from `port_presence_daily` when the snapshots change.

## The past

The worker works out the days that are missing, the newest first, one per transaction, with a limit of 60 seconds per query and
a pause of 5 seconds. It waits while the server is busy. A day that fails is tried again in the next round, and does not
hold up the older days. Until a day is done its speed is empty in the chart. Raise `CALCULATION`, or `SHOWN_SHIPS_RULE` for the shared rule, and all
days are worked out again.
