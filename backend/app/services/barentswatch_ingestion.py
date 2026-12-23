"""Norwegian Coastal Administration open AIS feed, served by BarentsWatch.

Data from Norway's terrestrial stations (mainland and Svalbard), Equinor's offshore stations and
Norwegian satellites, limited to the Norwegian economic zone, Svalbard and Jan Mayen. Open data
under the Norwegian Licence for Open Government Data (NLOD); a free BarentsWatch account and API
client are needed: https://developer.barentswatch.no/docs/AIS/live-ais-api . It covers the
Mongstad, Sture and Kårstø terminals and the North Sea / Barents tanker lanes.

Auth: ``POST https://id.barentswatch.no/connect/token`` with ``grant_type=client_credentials``,
``scope=ais`` and the client id and secret; then ``Authorization: Bearer <token>``.

``GET https://live.ais.barentswatch.no/v1/latest/combined?since=<ISO time>&modelType=Full``
returns the latest record of each vessel heard since ``since``, position and static data together.
Field formats (from the BarentsWatch API examples): ``draught`` is the raw AIS value in 1/10 m
(a 147 m tanker reports 70 = 7.0 m), ``eta`` is an "MMDDHHMM" string, ``msgtime`` is ISO 8601,
and unavailable speed, course and heading come as null.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, Optional

import httpx

logger = logging.getLogger(__name__)

SOURCE = "barentswatch"
TOKEN_URL = "https://id.barentswatch.no/connect/token"
TANKER_TYPES = frozenset(range(80, 90))
FIRST_POLL_LOOKBACK = timedelta(minutes=15)
TOKEN_REFRESH_MARGIN_SECONDS = 120
MAX_BACKOFF_SECONDS = 600
HEADING_NOT_AVAILABLE = 511


def draught_metres(raw) -> Optional[float]:
    """BarentsWatch sends the AIS draught in tenths of a metre; null or 0 means not available."""
    if raw is None:
        return None
    try:
        tenths = float(raw)
    except (TypeError, ValueError):
        return None
    if tenths <= 0:
        return None
    return round(tenths / 10.0, 1)


def decode_eta(raw: Optional[str]) -> dict:
    """"MMDDHHMM" -> the aisstream ``Eta`` dict; "00000000" and malformed values are not available."""
    if not raw or not isinstance(raw, str) or len(raw) != 8 or not raw.isdigit():
        return {}
    month, day, hour, minute = int(raw[0:2]), int(raw[2:4]), int(raw[4:6]), int(raw[6:8])
    if month == 0 or day == 0:
        return {}
    return {"Month": month, "Day": day, "Hour": hour, "Minute": minute}


def parse_msgtime(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _static_signature(rec: dict) -> tuple:
    return (
        rec.get("name"), rec.get("shipType"), rec.get("draught"), rec.get("destination"), rec.get("eta"),
        rec.get("imoNumber"), rec.get("callSign"),
        rec.get("dimensionA"), rec.get("dimensionB"), rec.get("dimensionC"), rec.get("dimensionD"),
    )


def static_message(rec: dict) -> Optional[dict]:
    mmsi = int(rec.get("mmsi") or 0)
    if not mmsi:
        return None
    name = (rec.get("name") or "").strip()
    static = {
        "UserID": mmsi,
        "Valid": True,
        "ImoNumber": int(rec.get("imoNumber") or 0),
        "CallSign": (rec.get("callSign") or "").strip(),
        "Name": name,
        "Type": int(rec.get("shipType") or 0),
        "Dimension": {
            "A": int(rec.get("dimensionA") or 0),
            "B": int(rec.get("dimensionB") or 0),
            "C": int(rec.get("dimensionC") or 0),
            "D": int(rec.get("dimensionD") or 0),
        },
        "Eta": decode_eta(rec.get("eta")),
        "MaximumStaticDraught": draught_metres(rec.get("draught")),
        "Destination": (rec.get("destination") or "").strip(),
    }
    return {
        "MessageType": "ShipStaticData",
        "Message": {"ShipStaticData": static},
        "MetaData": {"MMSI": mmsi, "ShipName": name, "time_utc": rec.get("msgtime"), "Source": SOURCE},
    }


def position_message(rec: dict) -> Optional[dict]:
    mmsi = int(rec.get("mmsi") or 0)
    lat, lon = rec.get("latitude"), rec.get("longitude")
    if not mmsi or lat is None or lon is None:
        return None
    heading = rec.get("trueHeading")
    if heading is not None and int(heading) == HEADING_NOT_AVAILABLE:
        heading = None
    name = (rec.get("name") or "").strip()
    meta = {
        "MMSI": mmsi,
        "ShipName": name,
        "latitude": lat,
        "longitude": lon,
        "time_utc": rec.get("msgtime"),
        "Source": SOURCE,
    }
    if rec.get("shipType") is not None:
        meta["ShipType"] = int(rec["shipType"])
    position = {
        "UserID": mmsi,
        "Valid": True,
        "Latitude": lat,
        "Longitude": lon,
        "Sog": rec.get("speedOverGround"),
        "Cog": rec.get("courseOverGround"),
        "TrueHeading": heading,
        "NavigationalStatus": rec.get("navigationalStatus"),
    }
    return {"MessageType": "PositionReport", "Message": {"PositionReport": position}, "MetaData": meta}


class BarentsWatchPoller:
    """Keeps the ``since`` cursor and the last static data sent per tanker between polls."""

    def __init__(self, now: Optional[datetime] = None):
        self.since: datetime = (now or datetime.now(timezone.utc)) - FIRST_POLL_LOOKBACK
        self._static_sent: dict[int, tuple] = {}

    def messages(self, records: list[dict]) -> list[dict]:
        """Tankers only. Static data goes first and only when it changed, then the position."""
        out = []
        newest = self.since
        for rec in records or []:
            ts = parse_msgtime(rec.get("msgtime"))
            if ts and ts > newest:
                newest = ts
            ship_type = rec.get("shipType")
            if ship_type is None or int(ship_type) not in TANKER_TYPES:
                continue
            mmsi = int(rec.get("mmsi") or 0)
            if not mmsi:
                continue
            signature = _static_signature(rec)
            if self._static_sent.get(mmsi) != signature:
                msg = static_message(rec)
                if msg:
                    out.append(msg)
                    self._static_sent[mmsi] = signature
            msg = position_message(rec)
            if msg:
                out.append(msg)
        # Records are latest-per-vessel, so ask again from the newest time seen (the pipeline drops
        # a position that is not newer than the last one it kept for that ship).
        self.since = newest
        return out


class _Token:
    def __init__(self):
        self.value: Optional[str] = None
        self.expires_at: datetime = datetime.min.replace(tzinfo=timezone.utc)

    async def get(self, client: httpx.AsyncClient, client_id: str, client_secret: str) -> str:
        now = datetime.now(timezone.utc)
        if self.value and now < self.expires_at:
            return self.value
        resp = await client.post(
            TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "scope": "ais",
                "grant_type": "client_credentials",
            },
        )
        resp.raise_for_status()
        body = resp.json()
        self.value = body["access_token"]
        ttl = float(body.get("expires_in") or 3600)
        self.expires_at = now + timedelta(seconds=max(60.0, ttl - TOKEN_REFRESH_MARGIN_SECONDS))
        return self.value


class BarentsWatchAuthError(RuntimeError):
    """The client id or secret was refused; retrying will not help."""


async def poll_barentswatch_forever(
    consume: Callable[[dict], Awaitable[None]],
    client_id: str,
    client_secret: str,
    base_url: str = "https://live.ais.barentswatch.no",
    poll_seconds: float = 60.0,
) -> None:
    poller = BarentsWatchPoller()
    token = _Token()
    backoff = poll_seconds
    async with httpx.AsyncClient(timeout=60.0) as client:
        while True:
            try:
                bearer = await token.get(client, client_id, client_secret)
                resp = await client.get(
                    f"{base_url.rstrip('/')}/v1/latest/combined",
                    params={"since": poller.since.isoformat(), "modelType": "Full", "modelFormat": "Json"},
                    headers={"Authorization": f"Bearer {bearer}"},
                )
                if resp.status_code == 401:
                    token.value = None  # expired early or revoked: fetch a new one next round
                resp.raise_for_status()
                for msg in poller.messages(resp.json()):
                    await consume(msg)
                backoff = poll_seconds
                await asyncio.sleep(poll_seconds)
            except asyncio.CancelledError:
                raise
            except httpx.HTTPStatusError as e:
                if e.request.url == httpx.URL(TOKEN_URL) and e.response.status_code in (400, 401):
                    raise BarentsWatchAuthError(
                        "BarentsWatch refused the client id/secret; check BARENTSWATCH_CLIENT_ID/SECRET"
                    ) from e
                logger.warning(f"BarentsWatch AIS poll failed (HTTP {e.response.status_code}); retrying in {backoff:.0f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
            except (httpx.HTTPError, ValueError, KeyError) as e:
                logger.warning(f"BarentsWatch AIS poll failed ({e.__class__.__name__}: {e}); retrying in {backoff:.0f}s")
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF_SECONDS)
