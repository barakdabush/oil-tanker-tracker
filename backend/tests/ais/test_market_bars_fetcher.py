"""Unit tests for the Yahoo OHLCV parser used by MarketBarsFetcher (pure function, no DB/network)."""

from datetime import date

from app.services.market_bars_fetcher import parse_yahoo_ohlcv


def _payload(ts, o, h, l, c, v):
    return {"chart": {"result": [{"timestamp": ts, "indicators": {"quote": [
        {"open": o, "high": h, "low": l, "close": c, "volume": v}]}}]}}


D1, D2, D3, D4 = 1700000000, 1700086400, 1700172800, 1700259200


def test_parses_valid_bars_in_date_order():
    rows = parse_yahoo_ohlcv("BZ=F", _payload([D1, D2], [70, 71], [72, 73], [69, 70], [71, 72], [100, 200]))
    assert [r["close"] for r in rows] == [71.0, 72.0]
    assert rows[0]["symbol"] == "BZ=F" and isinstance(rows[0]["bar_date"], date)
    assert rows[0]["volume"] == 100.0


def test_drops_bars_without_valid_close_including_negative_oil_2020():
    rows = parse_yahoo_ohlcv("CL=F", _payload([D1, D2, D3], [70, 10, 71], [72, 11, 73], [69, -40, 70],
                                              [71, -37.6, None], [1, 1, 1]))
    assert len(rows) == 1 and rows[0]["close"] == 71.0


def test_repairs_inconsistent_ohlc():
    rows = parse_yahoo_ohlcv("X", _payload([D1], [80.0], [70.0], [75.0], [90.0], [5]))
    r = rows[0]
    assert r["low"] <= min(r["open"], r["close"]) and r["high"] >= max(r["open"], r["close"])


def test_missing_ohlv_fall_back_to_close_and_none_volume():
    rows = parse_yahoo_ohlcv("X", _payload([D1], [None], [None], [None], [50.0], [None]))
    r = rows[0]
    assert r["open"] == r["high"] == r["low"] == r["close"] == 50.0 and r["volume"] is None


def test_duplicate_dates_keep_last_and_empty_payload_ok():
    rows = parse_yahoo_ohlcv("X", _payload([D1, D1 + 60], [1, 1], [2, 2], [1, 1], [1.5, 1.8], [1, 1]))
    assert len(rows) == 1 and rows[0]["close"] == 1.8
    assert parse_yahoo_ohlcv("X", {"chart": {"result": None}}) == []
