# Tanker types and sizes

`backend/app/utils/tanker_types.py` decides both. AIS ship types 81–84 are hazard categories, not cargo
types, so they are not used.

## Type

`vessels.tanker_type` is `crude`, `product`, `chemical`, `lng`, `lpg`, `special` (bunker, bitumen, asphalt) or
`NULL` (unknown). `vessels.tanker_type_source` says how we know, best first:

| Source | Meaning |
|---|---|
| `registry` | the open ship register (see `cargo-weight.md`), unless its tonnage does not fit the ship's AIS size |
| `name` | a gas carrier's name; LNG by "LNG", "Gaslog", "Methane" or a hull of 240 m+, else LPG |
| `hull` | the hull of a large LNG carrier |
| `hormuz_now` | the text type in the hormuz.now feed |
| `size` | only probable: Aframax and larger mostly carry crude, but 80–120K t is also the size of LR2 product tankers |

- A register row without any tonnage has no size to check. Its type still counts, because a wrong IMO is rare
  (the register calls about 1% of the ships it knows something other than a tanker).
- "Oil tanker" and "Tanker" in the register say nothing about crude or products.
- Ships certified for both oil products and chemicals count as product tankers.
- "Gas carrier" is the EU MRV wording for LPG carriers; it lists LNG carriers apart.
- The daily job `vessel_registry_fetcher.py` writes the types. It also logs the ships that the register calls
  something else (tugs, container ships): some may report a wrong IMO.

## Size class

By deadweight with a source: VLCC 200K+, Suezmax 120K+, Aframax 80K+, Panamax 55K+, MR 25K+, Handy 10K+,
Small below. Otherwise by AIS length. The API sends it as `size_class`. Oil flow and oil on water keep their
own length classes (`classify_tanker_hull`).

## Direction on the map

`vessels.last_heading` is where the bow points: the true heading, else the course of a ship moving at 2 kn or
more. A stopped ship without a heading keeps its last known direction; with none, it is drawn pointing up.

## Fill on the map

The hull fills from the stern by `cargo_fill`. Empty ships are only an outline. A loaded ship without a known
amount is drawn full; gas carriers and ships with an unknown load get a faint fill.

## Replay

The replay draws the same shapes, sizes and sanctions edge. Cargo, berth and anchor of a past moment are not known
there, so the hull has the faint fill and no sign. The colour says moving, stopped or speed unknown. The bow follows
the course, else the track between two positions; a ship that lies still keeps its last known direction.
