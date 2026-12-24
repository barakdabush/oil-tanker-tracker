"""Estimated routes are drawn only when a ship could have sailed them."""

from app.schemas import RouteLeg
from app.services import estimated_route
from app.services.sea_router import SeaRouteResult


def _leg(to_lat, to_lon, hours):
    return RouteLeg(from_lat=26.0, from_lon=52.0, to_lat=to_lat, to_lon=to_lon, hours=hours)


def test_long_silence_gets_a_sea_route_between_the_two_positions():
    route = estimated_route.estimate_route(_leg(1.0, 104.0, 31 * 24))
    assert len(route) > 2 and (route[0], route[-1]) == ((26.0, 52.0), (1.0, 104.0))


def test_no_route_when_the_ship_barely_moved_or_had_too_little_time():
    legs = [_leg(26.1, 52.1, 48), _leg(1.0, 104.0, 48)]
    assert estimated_route.estimate_routes(legs) == [None, None]


def test_direct_fallback_is_not_shown_as_a_sea_route(monkeypatch):
    straight = SeaRouteResult(500.0, [[26.0, 52.0], [20.0, 60.0]], "direct_fallback")
    monkeypatch.setattr(estimated_route, "compute_sea_route", lambda *_: straight)
    assert estimated_route.estimate_route(_leg(20.0, 60.0, 900)) is None
