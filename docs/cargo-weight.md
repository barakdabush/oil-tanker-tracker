# Cargo weight per vessel

No free source publishes the cargo weight of each ship. Sites that show one estimate it, or sell
bill-of-lading data. We estimate it too: `estimate_cargo_weight` in `backend/app/utils/cargo.py`.

`weight = deadweight × 0.9 × fill`. For a loaded ship, `fill` is a full cargo less the weight of the water it
no longer pushes aside: `length × beam × 0.9 × 1.025` tonnes per metre above its full draft. It is not the
way from the empty to the full draft: an empty ship sits as deep as it does because of ballast water. That
simpler rule is used only when it is not known whether the ship is loaded. This is ship physics; no free
source of real cargo weights was found to check it against.

- `ballast` ships carry 0. Laden ships with no usable draft count as full, with a wide range.
- **In doubt:** a ship marked laden that sits no more than 40% of the way from its empty to its full draft has
  a wrong status or a wrong draft. It gets the simpler rule, with a range from 0 to the weight a loaded ship
  would have at that draft. A ship marked ballast always counts as 0, however deep it sits.
- No weight is shown for gas carriers (gas is so light that draft says little about it), or for loaded
  ships whose deadweight has no source.
- API fields: `cargo_tonnes`, `cargo_tonnes_low`, `cargo_tonnes_high`, `cargo_fill`, `dwt`, `dwt_source`.

## Empty and full drafts

`draft_range()` gives both. Each side is the ship's own value when it can be trusted, else the typical one for
its size. For a loaded ship the ± range is 15% when the full draft is its own, else 25%.

- **Own drafts** come from `services/draft_history.py`, every 6 hours. It sums up `vessel_positions` once per
  UTC day in the small table `vessel_draft_days`, one day per transaction, and keeps 180 days. All MMSIs that
  are surely the same ship count together. It waits until the drafts stored before 3 December 2026 are repaired
  (`services/draft_repair.py`), as a day is summed up only once.
- **A draft counts only if** the ship was at least that deep (or that light) for 12 hours in 3 reports. Of the
  jumps of 1 m or more on 240 live ships, 80% of those under 3 hours went straight back without a port call,
  against 6% of those of 12–24 hours. An error that lasted longer is forgotten after 180 days.
- **Full** (`own_full_draft`) is, in this order:
  1. The maximum draught in the ship register (`registered_draft`). The register mixes these with drafts read
     from AIS on a day the ship was not full, so the value must fit the ship's deadweight and size
     (`fits_full_load`). It is dropped when the ship itself sat over 3% deeper.
  2. The deepest draft seen, if it is at least 95% of the typical full draft for its length.
  3. The typical full draft for its length: medians of 689 registered draughts (typical error 1–8%, 13% under 80 m).
- **Empty** (`own_empty_draft`) is the lightest draft seen, if the ship was then really light for its size.
- **Loaded or empty** (`cargo_status`) does not use these drafts. It still comes from `min_draft` and `max_draft`,
  the lightest and deepest draft ever reported: on 141 port calls the own drafts were no better at it.

`CARGO_CALCULATION` is stored with every oil-on-water estimate. When it changes, the oil charts mark the day of the
first estimate with the new number. Stored estimates and chokepoint passages keep the figures they got at the time.

## Deadweight

AIS does not send deadweight. `vessels.dwt_source` says where each one came from:

| `dwt_source` | Meaning | Shown on the ship |
|---|---|---|
| `registry` | registered deadweight, from the open register below | yes |
| `us_fleet_list` | US Maritime Administration's list of US-flag ships, April 2023 | yes |
| `hormuz_now` | reported by the hormuz.now feed | yes |
| `gross_tonnage` | estimated from registered gross tonnage; median error 2–6% over 5,000 GT | yes, as an estimate |
| `sister_ships` | median of register oil tankers of the same length and beam (±1 m, at least three) | yes, as an estimate |
| `NULL` | our guess from length × beam | no, "Unknown" |

- **One ship:** always go through `sourced_dwt()`. The API does, so a guess never reaches the browser as a
  ship's own figure. STS type reasons that rest on a guess say so.
- **Totals and rules** (oil on water, flows, port totals, STS types, size filters) still use the guess, or
  they would lose those ships. It is corrected per length band against 1,333 registered oil tankers
  (`estimate_dwt_from_dimensions`), which cut the typical error on ships under 170 m from 27–42% to 5–13%.
- **Older hormuz.now values** were stored without a source. They are recognised because our guesses are whole
  hundreds of tonnes and no other feed reports deadweight; 284 of 285 matched the live feed. A round value
  without a source cannot be told apart, so it counts as unknown.

A ship borrows from sister ships only when no source gives its own figure, and never a gas carrier. Any own
figure replaces the borrowed one, and the river-barge rule ignores it. Its cargo range uses ±15% for the
deadweight. Error against registered deadweight, each ship left out of its own estimate (2,993 oil tankers,
register of 2026-12-27):

| Length | Same size, median / 9 in 10 within | Formula, median / 9 in 10 within |
|---|---|---|
| under 170 m | 7.0% / 27% | 11.8% / 70% |
| 170–250 m | 1.8% / 12% | 4.3% / 17% |
| 250 m and over | 0.8% / 6% | 3.8% / 7% |

This used the register's own sizes. Sizes sent over AIS have more mistakes, so real errors are likely larger.

`vessel_registry_fetcher.py` runs once a day: it matches the fleet by IMO number
(`app/utils/vessel_registry.py` decides what to accept) and refreshes the guesses. Values that do not fit
the ship's AIS size are ignored: usually a wrong IMO, or a pusher tug whose AIS length includes its barge.

A deadweight more than 3.5 times larger or smaller than the hull can carry (`contradicts_hull`) belongs to
another ship. hormuz.now sends no IMO or MMSI number, so its rows are matched by name, position, flag and
size, and small barges once got the figure of a big tanker with the same name. Such a value is refused, and
the daily job removes stored ones. One found in a register by IMO number stays: there the AIS size is wrong.

Source: Kim, Hyoungchul (2026), *Vessels: Vessel Identifiers and Characteristics*,
https://github.com/hchulkim/vessels (GPL-2.0), built from EU MRV, INTERTANKO, MarineVessels, Wikidata
and others. It is downloaded at run time, not copied into this repository.

## Data quality tab

`/data-quality` shows, per ship size, how many tankers have a known capacity and an estimated cargo on board
(`GET /api/data-quality/cargo`, cached for 10 minutes). It counts each shown tanker heard in the last 7 days once.
Capacity "from a source" is a register or feed deadweight; "estimated" is from gross tonnage or sister ships.
