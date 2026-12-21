"""Finnish Transport Infrastructure Agency (Digitraffic) open AIS feed.

Digitraffic publishes the Finnish coastal AIS network (Gulf of Finland, Archipelago Sea,
Gulf of Bothnia and the northern Baltic) as open data under CC BY 4.0, with no key:
https://www.digitraffic.fi/en/marine-traffic/ . It covers the tanker lane out of the Russian
Baltic export terminals (Primorsk, Ust-Luga) and the Finnish refineries (Porvoo, Naantali).

Two REST endpoints are polled and turned into aisstream-shaped messages for the shared
pipeline in ``ais_ingestion``:

* ``/api/ais/v1/vessels?from=<epoch ms>``: static data (name, AIS type, dimensions, draught,
  destination, ETA, IMO) updated since ``from``.
* ``/api/ais/v1/locations?from=<epoch ms>``: a GeoJSON FeatureCollection of the latest position
  of each vessel updated since ``from``.

Field formats are those of the Digitraffic API models (tmfg/digitraffic-marine,
``VesselMetadataJsonV1`` and ``VesselLocationPropertiesV1``):

* ``draught`` is the raw AIS value in 1/10 m (0 = not available, 255 = 25.5 m or more).
* ``eta`` is the raw AIS bit field: month bits 19-16, day 15-11, hour 10-6, minute 5-0.
* ``sog`` is knots (102.3 = not available), ``cog`` degrees (360 = not available),
  ``heading`` degrees (511 = not available).
* ``timestampExternal`` is the position's receive time in ms from the Unix epoch.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

import httpx

logger = logging.getLogger(__name__)

SOURCE = "digitraffic"
USER_AGENT = "oil-tanker-tracker/1.0"
TANKER_TYPES = frozenset(range(80, 90))
FIRST_LOCATIONS_LOOKBACK = timedelta(minutes=15)  # never replay a day of old fixes on start-up
MAX_BACKOFF_SECONDS = 600

SOG_NOT_AVAILABLE = 102.3
COG_NOT_AVAILABLE = 360.0
HEADING_NOT_AVAILABLE = 511


def decode_ais_eta(raw: Optional[int]) -> dict:
    """Unpack the AIS ETA bit field into the aisstream ``Eta`` dict (0/24/60 = not available)."""
    if not raw:
        return {}
    value = int(raw)
    return {
        "Month": (value >> 16) & 0xF,
        "Day": (value >> 11) & 0x1F,
        "Hour": (value >> 6) & 0x1F,
        "Minute": value & 0x3F,
    }


def draught_metres(raw: Optional[int]) -> Optional[float]:
    """Digitraffic sends the AIS draught in tenths of a metre; 0 means not available."""
    if raw is None:
        return None
    try:
        tenths = int(raw)
    except (TypeError, ValueError):
        return None
    if tenths <= 0:
        return None
    return round(tenths / 10.0, 1)


def _ms_to_iso(ms: Optional[int]) -> Optional[str]:
    if not ms:
        return None
    return datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc).isoformat()


def static_message(rec: dict) -> Optional[dict]:
    """One ``/vessels`` record -> an aisstream ``ShipStaticData`` message."""
    mmsi = int(rec.get("mmsi") or 0)
    if not mmsi:
        return None
    name = (rec.get("name") or "").strip()
    static = {
        "UserID": mmsi,
        "Valid": True,
        "ImoNumber": int(rec.get("imo") or 0),
        "CallSign": (rec.get("callSign") or "").strip(),
        "Name": name,
        "Type": int(rec.get("shipType") or 0),
        "Dimension": {
            "A": int(rec.get("referencePointA") or 0),
            "B": int(rec.get("referencePointB") or 0),
            "C": int(rec.get("referencePointC") or 0),
            "D": int(rec.get("referencePointD") or 0),
        },
        "Eta": decode_ais_eta(rec.get("eta")),
        "MaximumStaticDraught": draught_metres(rec.get("draught")),
        "Destination": (rec.get("destination") or "").strip(),
    }
    return {
        "MessageType": "ShipStaticData",
        "Message": {"ShipStaticData": static},
        "MetaData": {
            "MMSI": mmsi,
            "ShipName": name,
            "time_utc": _ms_to_iso(rec.get("timestamp")),
            "Source": SOURCE,
        },
    }


def position_message(feature: dict, ship_type: Optional[int] = None, name: str = "") -> Optional[dict]:
    """One ``/locations`` GeoJSON feature -> an aisstream ``PositionReport`` message."""
    props = feature.get("properties") or {}
    mmsi = int(feature.get("mmsi") or props.get("mmsi") or 0)
    coords = (feature.get("geometry") or {}).get("coordinates") or []
    if not mmsi or len(coords) < 2:
        return None
    lon, lat = coords[0], coords[1]

    sog = props.get("sog")
    if sog is not None and float(sog) >= SOG_NOT_AVAILABLE:
        sog = None
    cog = props.get("cog")
    if cog is not None and float(cog) >= COG_NOT_AVAILABLE:
        cog = None
    heading = props.get("heading")
    if heading is not None and int(heading) == HEADING_NOT_AVAILABLE:
        heading = None

    position = {
        "UserID": mmsi,
        "Valid": True,
        "Latitude": lat,
        "Longitude": lon,
        "Sog": sog,
        "Cog": cog,
        "TrueHeading": heading,
        "NavigationalStatus": props.get("navStat"),
        "PositionAccuracy": props.get("posAcc"),
        "Raim": props.get("raim"),
    }
    meta = {
        "MMSI": mmsi,
        "ShipName": name,
        "latitude": lat,
        "longitude": lon,
        "time_utc": _ms_to_iso(props.get("timestampExternal")),
        "Source": SOURCE,
    }
    if ship_type is not None:
        meta["ShipType"] = ship_type
    return {"MessageType": "PositionReport", "Message": {"PositionReport": position}, "MetaData": meta}


class DigitrafficPoller:
    """Keeps the ``from`` cursors and vessel types between polls; turns responses into messages."""

    def __init__(self, now: Optional[datetime] = None):
        start = now or datetime.now(timezone.utc)
        self.vessels_from_ms: Optional[int] = None  # None: the API's default, the last 24 h
        self.locations_from_ms: int = int((start - FIRST_LOCATIONS_LOOKBACK).timestamp() * 1000)
        self.ship_types: dict[int, int] = {}
        self.names: dict[int, str] = {}

    def vessels_messages(self, records: list[dict]) -> list[dict]:
        """Remember every vessel's type; return static messages for tankers only."""
        out = []
        newest = self.vessels_from_ms or 0
        for rec in records or []:
            mmsi = int(rec.get("mmsi") or 0)
            if not mmsi:
                continue
            ship_type = int(rec.get("shipType") or 0)
            if ship_type:
                self.ship_types[mmsi] = ship_type
            name = (rec.get("name") or "").strip()
            if name:
                self.names[mmsi] = name
            newest = max(newest, int(rec.get("timestamp") or 0))
            if ship_type in TANKER_TYPES:
                msg = static_message(rec)
                if msg:
                    out.append(msg)
        if newest:
            self.vessels_from_ms = newest + 1
        return out

    def locations_messages(self, collection: dict) -> list[dict]:
        """Positions of tankers, and of vessels whose type we don't know yet (the pipeline buffers
        those until static data arrives); vessels known to be something else are skipped."""
        out = []
        newest = self.locations_from_ms
        for feature in (collection or {}).get("features") or []:
            props = feature.get("properties") or {}
            mmsi = int(feature.get("mmsi") or props.get("mmsi") or 0)
            if not mmsi:
                continue
            newest = max(newest, int(props.get("timestampExternal") or 0))
            ship_type = self.ship_types.get(mmsi)
            if ship_type is not None and ship_type not in TANKER_TYPES:
                continue
            msg = position_message(feature, ship_type, self.names.get(mmsi, ""))
            if msg:
                out.append(msg)
        self.locations_from_ms = newest + 1 if newest > self.locations_from_ms else self.locations_from_ms
        return out


async def poll_digitraffic_forever(
    consume: Callable[[dict], Awaitable[None]],
    base_url: str,
    poll_seconds: float = 60.0,
    on_poll: Optional[Callable[[int], None]] = None,
) -> None:
    """Poll static data then positions every ``poll_seconds``; static first so a new tanker's
    type is known before its position arrives."""
    poller = DigitrafficPoller()
    headers = {"Digitraffic-User": USER_AGENT, "Accept-Encoding": "gzip", "Accept": "application/json"}
    backoff = poll_seconds
    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=30.0, headers=headers) as client:
        while True:
            try:
                params = {"from": poller.vessels_from_ms} if poller.vessels_from_ms else None
                resp = await client.get("/api/ais/v1/vessels", params=params)
                resp.raise_for_status()
                messages = poller.vessels_messages(resp.json())

                resp = await client.get("/api/ais/v1/locations", params={"from": poller.locations_from_ms})
                resp.raise_for_status()
                messages += poller.locations_messages(resp.json())

                for msg in messages:
                    await consume(msg)
                if on_poll:
                    on_poll(len(messages))
                backoff = poll_seconds
                await asyncio.sleep(poll_seconds)
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"Digitraffic AIS poll failed ({e.__class__.__name__}: {e}); retrying in {backoff:.0f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
