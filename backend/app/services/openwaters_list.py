"""Open Waters' tanker list (/v1/vessels): the latest position of every tanker in our boxes.

The streams are limited to a number of messages a second and thin the rest; this
list is not, so it fills what they miss. Entries are turned into the same
messages a stream sends, so they pass the same checks.
"""

from typing import Optional

import httpx

from app.types.ais import AISMessage

TANKER_TYPE_FILTER = "80-89"
# A moored tanker reports every few minutes, so this covers every one still being heard
MAX_REPORT_AGE = "10m"


async def fetch_tankers(client: httpx.AsyncClient, url: str, token: str, boxes: list[list[float]]) -> list[dict]:
    """GeoJSON features of the tankers heard lately inside ``boxes``."""
    params = [("type", TANKER_TYPE_FILTER), ("max_age", MAX_REPORT_AGE), ("max_age_moving", MAX_REPORT_AGE)]
    params += [("bbox", ",".join(str(edge) for edge in box)) for box in boxes]
    response = await client.get(url, params=params, headers={"Authorization": f"Bearer {token}"})
    response.raise_for_status()
    return response.json()["features"]


def _meta(properties: dict, lat: float, lon: float) -> dict:
    source = properties.get("source")
    return {
        "MMSI": properties["mmsi"],
        "ShipName": (properties.get("name") or "").strip(),
        "latitude": lat,
        "longitude": lon,
        "time_utc": properties.get("seen"),
        "Source": f"openwaters:{source}" if source else "openwaters",
    }


def _message(msg_type: str, body: dict, meta: dict) -> AISMessage:
    return {"MessageType": msg_type, "Message": {msg_type: body}, "MetaData": meta}


def position_message(feature: dict) -> AISMessage:
    lon, lat = feature["geometry"]["coordinates"]
    properties = feature["properties"]
    body = {
        "UserID": properties["mmsi"],
        "Latitude": lat,
        "Longitude": lon,
        "Sog": properties.get("sog"),
        "Cog": properties.get("cog"),
        "TrueHeading": properties.get("heading"),
        "NavigationalStatus": properties.get("nav_status"),
    }
    return _message("PositionReport", body, _meta(properties, lat, lon))


def _eta(text: Optional[str]) -> Optional[dict]:
    """Parse the list's "MM-DD HH:MM" into the fields of an AIS ETA."""
    try:
        date, clock = text.split()
        month, day = date.split("-")
        hour, minute = clock.split(":")
        return {"Month": int(month), "Day": int(day), "Hour": int(hour), "Minute": int(minute)}
    except (AttributeError, ValueError):
        return None


def static_message(feature: dict) -> AISMessage:
    lon, lat = feature["geometry"]["coordinates"]
    properties = feature["properties"]
    body = {
        "UserID": properties["mmsi"],
        "Type": properties.get("type"),
        "Name": properties.get("name"),
        "CallSign": properties.get("callsign"),
        "ImoNumber": properties.get("imo"),
        "Destination": properties.get("destination"),
        "MaximumStaticDraught": properties.get("draught"),
        "Eta": _eta(properties.get("eta")),
        "Dimension": {
            "A": properties.get("to_bow"),
            "B": properties.get("to_stern"),
            "C": properties.get("to_port"),
            "D": properties.get("to_starboard"),
        },
    }
    return _message("ShipStaticData", body, _meta(properties, lat, lon))
