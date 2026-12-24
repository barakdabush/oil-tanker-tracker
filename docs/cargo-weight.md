# Cargo weight per vessel

No free source publishes the cargo weight of each ship. Sites that show one estimate it, or sell
bill-of-lading data. We estimate it too: `estimate_cargo_weight` in `backend/app/utils/cargo.py`.

`weight = deadweight × 0.9 × fill`, where `fill` is how deep the ship sits between its empty and full
drafts (its own history when known, else typical drafts of its size class).

- `ballast` ships carry 0. Laden ships with no usable draft count as full, with a wide range.
- Gas carriers get no weight: gas is so light that draft says little about it.
- API fields: `cargo_tonnes`, `cargo_tonnes_low`, `cargo_tonnes_high`, `cargo_fill`, `dwt_source`.

## Deadweight

AIS does not send deadweight, so most of ours were guessed from length × beam. Once a day
`vessel_registry_fetcher.py` matches the fleet by IMO number against an open ship register
(`app/utils/vessel_registry.py` decides what to accept):

| `dwt_source` | Meaning | Ships (live fleet, 2026-12-24) |
|---|---|---|
| `registry` | registered deadweight | 1,533 |
| `gross_tonnage` | from registered gross tonnage; median error 2–6% over 5,000 GT | 682 |
| empty | reported by a feed, or guessed from length × beam (16% high at the median) | 1,843 |

Values that do not fit the ship's AIS size are ignored: usually a wrong IMO, or a pusher tug whose AIS
length includes its barge.

Source: Kim, Hyoungchul (2026), *Vessels: Vessel Identifiers and Characteristics*,
https://github.com/hchulkim/vessels (GPL-2.0), built from EU MRV, INTERTANKO, MarineVessels, Wikidata
and others. It is downloaded at run time, not copied into this repository.
