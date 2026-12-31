"""The day under which a daily price is stored: never a day on which the market is closed."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest

from app.services.macro_market_fetcher import MacroMarketFetcher
from app.services.market_bars_fetcher import parse_yahoo_ohlcv
from app.services.oil_price_fetcher import OilPriceFetcher
from app.utils.price_day import price_day

FRIDAY, SUNDAY, MONDAY = date(2026, 12, 18), date(2026, 12, 20), date(2026, 12, 21)


def at(text: str, zone: str = "America/New_York") -> float:
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(zone)).timestamp()


def chart(zone: str = "America/New_York") -> dict:
    return {"meta": {"exchangeTimezoneName": zone}}


@pytest.mark.parametrize("symbol, when, zone, expected", [
    ("BZ=F", "2026-12-18T00:00", "America/New_York", FRIDAY),
    ("BZ=F", "2026-12-18T16:59", "America/New_York", FRIDAY),
    ("BZ=F", "2026-12-20T18:05", "America/New_York", None),  # trading starts again on Sunday evening
    ("BZ=F", "2026-07-05T18:05", "America/New_York", None),
    ("BZ=F", "2026-12-21T18:05", "America/New_York", None),  # Tuesday's trading, still Monday in UTC
    ("BZ=F", "2026-12-20T19:05", "America/New_York", MONDAY),  # Monday in UTC as well
    ("^VIX", "2026-12-18T09:30", "America/New_York", FRIDAY),
    ("DX-Y.NYB", "2026-12-20T18:05", "America/New_York", None),
    ("CAD=X", "2026-07-06T00:00", "Europe/London", date(2026, 7, 6)),  # Sunday 23:00 in UTC
    ("CAD=X", "2026-12-20T22:30", "Europe/London", None),
])
def test_price_day(symbol, when, zone, expected):
    assert price_day(symbol, at(when, zone), chart(zone)) == expected


def _sunday_evening_answer() -> dict:
    """What Yahoo sends on Sunday evening: Friday's bar, and the live quote as a bar and in ``meta``."""
    live = at("2026-12-20T18:05")
    return {"chart": {"result": [{
        "meta": chart()["meta"] | {"regularMarketPrice": 88.27, "regularMarketTime": live},
        "timestamp": [at("2026-12-18T00:00"), live],
        "indicators": {"quote": [{"close": [90.02, 88.27]}]},
    }]}}


async def test_no_job_stores_the_quote_of_sunday_evening():
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=_sunday_evening_answer()))
    async with httpx.AsyncClient(transport=transport) as client:
        assert await OilPriceFetcher()._fetch_yahoo_symbol(client, "BZ=F", "1mo") == {"2026-12-18": 90.02}
        assert await MacroMarketFetcher()._fetch_yahoo_daily(client, "NG=F", "1mo") == {FRIDAY: 90.02}
    assert [bar["bar_date"] for bar in parse_yahoo_ohlcv("BZ=F", _sunday_evening_answer())] == [FRIDAY]
