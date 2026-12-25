# Cargo weight per vessel

No free source publishes the cargo weight of each ship. Sites that show one estimate it, or sell
bill-of-lading data. We estimate it too: `estimate_cargo_weight` in `backend/app/utils/cargo.py`.

`weight = deadweight × 0.9 × fill`, where `fill` is how deep the ship sits between its empty and full
drafts (its own history when known, else typical drafts of its size class).

- `ballast` ships carry 0. Laden ships with no usable draft count as full, with a wide range.
- No weight is shown for gas carriers (gas is so light that draft says little about it), or for loaded
  ships whose deadweight has no source.
- API fields: `cargo_tonnes`, `cargo_tonnes_low`, `cargo_tonnes_high`, `cargo_fill`, `dwt`, `dwt_source`.

## Deadweight

AIS does not send deadweight. `vessels.dwt_source` says where each one came from:

| `dwt_source` | Meaning | Shown on the ship |
|---|---|---|
| `registry` | registered deadweight, from the open register below | yes |
| `us_fleet_list` | US Maritime Administration's list of US-flag ships, April 2023 | yes |
| `hormuz_now` | reported by the hormuz.now feed | yes |
| `gross_tonnage` | estimated from registered gross tonnage; median error 2–6% over 5,000 GT | yes, as an estimate |
| `NULL` | our guess from length × beam | no, "Unknown" |

- **One ship:** always go through `sourced_dwt()`. The API does, so a guess never reaches the browser as a
  ship's own figure. STS type reasons that rest on a guess say so.
- **Totals and rules** (oil on water, flows, port totals, STS types, size filters) still use the guess, or
  they would lose those ships. It is corrected per length band against 1,333 registered oil tankers
  (`estimate_dwt_from_dimensions`), which cut the typical error on ships under 170 m from 27–42% to 5–13%.
- **Older hormuz.now values** were stored without a source. They are recognised because our guesses are whole
  hundreds of tonnes and no other feed reports deadweight; 284 of 285 matched the live feed. A round value
  without a source cannot be told apart, so it counts as unknown.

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
