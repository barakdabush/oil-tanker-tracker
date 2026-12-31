# AIS position sources

Every source is turned into aisstream-shaped `PositionReport` / `ShipStaticData` messages and goes
through the same pipeline in `backend/app/services/ais_ingestion.py`: tanker whitelist (AIS types
80–89), size filter, teleport guard, a position is dropped unless it is newer than the last one
kept for that ship, and the 30 min / 10 km save throttle. So overlapping feeds don't duplicate rows;
the newest fix wins. `vessel_positions.source` says which feed a stored row came from;
`get_ingestion_stats()` and the 📊 log line count messages per feed.

| Source | Area | Access | Module | Draught unit on the wire |
|---|---|---|---|---|
| aisstream.io (**deprecated, off**) | Worldwide (community terrestrial; none in Korea / China) | `AISSTREAM_ENABLED=true` and `AIS_API_KEY` | `ais_ingestion.py` | metres |
| Open Waters | 8 chokepoint boxes | optional `OPENWATERS_API_KEY` | `ais_ingestion.py` | metres |
| hormuz.now | Gulf / Strait of Hormuz | none | `hormuz_now_ingestion.py` | no draught |
| **Digitraffic** (Finland) | Gulf of Finland, Archipelago Sea, Gulf of Bothnia, northern Baltic | none, CC BY 4.0 | `digitraffic_ingestion.py` | **1/10 m**, converted |
| **BarentsWatch** (Norway) | Norwegian EEZ, Svalbard, Jan Mayen (terrestrial, offshore, Norwegian satellites) | free account + API client, NLOD | `barentswatch_ingestion.py` | **1/10 m**, converted |

## Digitraffic

Polls `https://meri.digitraffic.fi/api/ais/v1/vessels?from=<ms>` (static) then
`/api/ais/v1/locations?from=<ms>` (GeoJSON, `[lon, lat]`) every `DIGITRAFFIC_POLL_SECONDS` (60 s).
Formats from the Digitraffic source (`tmfg/digitraffic-marine`): `draught` in 1/10 m, `eta` as the
raw AIS bit field, sog 102.3 / cog 360 / heading 511 = not available. Sends the `Digitraffic-User`
header Digitraffic asks for. Switch off with `DIGITRAFFIC_ENABLED=false`.

Live check on 2026-12-20: 101 tankers in 24 h of static data, 48 heard in 15 minutes, of which 44
aisstream already had. So it mostly confirms aisstream in Finnish waters and adds a few ships
(4 of 48 that day) plus drafts.

## BarentsWatch

Runs only when `BARENTSWATCH_CLIENT_ID` and `BARENTSWATCH_CLIENT_SECRET` are set in the server's
`.env`. To get them, register at barentswatch.no, then on My Page create an API client. Token:
`POST https://id.barentswatch.no/connect/token` (client credentials, `scope=ais`). Data:
`GET https://live.ais.barentswatch.no/v1/latest/combined?since=<ISO>&modelType=Full` every 60 s.
Static data is forwarded only when it changes. Refused credentials stop the feed (logged) instead of
retrying. Covers Mongstad, Sture and Kårstø, where aisstream saw no port calls over Dec 5–11 (PortWatch had 29 at Mongstad).

Attribution: Digitraffic data © Fintraffic / digitraffic.fi, CC BY 4.0; Norwegian AIS © Norwegian
Coastal Administration (Kystverket) via BarentsWatch, NLOD. Both are named in the position-sources chart.

## Unknown speed

AIS sends 102.3 for "speed not available", and most feeds pass it on as a number. `known_speed()` in
`backend/app/utils/geo.py` turns every speed below 0 or above 40 kn into `NULL`; the position is kept. `NULL`
means unknown, never stopped: such a ship counts as stopped only if it did not move, reports that it is moored or
at anchor, or lies in a berth or anchorage zone.

Rows of `vessel_positions` that were already compressed when this came in still hold such values. The
`VesselPosition.speed` column reads them as `None`; raw SQL must use `KNOWN_SPEED_SQL`.

## IMO numbers with two extra zeros

A few ships send their IMO number as nine digits, with `00` behind it: 921525600 for 9215256. `read_imo()` in
`backend/app/utils/mmsi_mid.py` takes the first seven digits, only when they pass the check digit of an IMO number.
All sources go through it. Any other wrong number is kept as it was sent, and is never used as an IMO number.

On 26 December 2026 this was the case for 22 of 12,647 ships. For 18 of them a ship register or the US fleet list has a
ship of the same type and size under the seven digits; the other 4 are in neither, so they are not proven. The
migration `repair_imo_extra_zeros` repaired the stored numbers. It leaves a ship as it is when the number already
belongs to a ship of another size. With the right number a ship gets its deadweight from the register, is checked
against the sanctions list by IMO number, and is counted once when it changes its MMSI.
