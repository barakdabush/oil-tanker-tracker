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
  something else (tugs, container ships), and which of them are hidden.

## Ships that are no tankers

Some ships report as a tanker by mistake. Others never did: receivers near San Francisco, Venice and Hamburg mixed
their message with that of a tanker, so a ro-ro ship had the size of a VLCC. When the register is clear about such a ship, the daily job
sets `vessels.is_other_ship`, and the shared rule for shown ships (`commercial_tanker_filter`) hides it on every screen:

| What the register row says | Hidden when |
|---|---|
| A type from the EU MRV reports, which a verifier checked | it is any kind but a tanker, gas carrier, combination carrier or FSRU |
| Any other type | it is a container, passenger, ro-ro, vehicle, refrigerated, livestock or fishing ship or a yacht, and the row has the MMSI of the ship |

- **When unsure, a ship stays.** "Cargo" and "Other Type" stay, as the register uses them for real tankers too, such as
  INDEPENDENCE (IMO 9710191). Tugs stay, as the largest push oil barges (PRIDE, ATB FREEPORT).
- On 27 December 2026 it hid 25 of 12,876 ships, 15 of them on the map. Web sources agree for the four that were checked by hand.
- **Limit:** a real tanker that sends the IMO number of another kind of ship would be hidden too. None was found. The log of the daily
  job names every hidden ship.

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
