#!/usr/bin/env python3
"""Share of tankers, by size class, with known tanker type, cargo weight and laden/ballast status.

A second table says where the tanker type comes from, a third why the cargo weight is missing.

Read-only. Usage: python3 vessel_info_coverage.py http://SERVER:8000 [hours since last seen, default 168]
"""
import json
import sys
import urllib.request

SIZES = ["VLCC", "Suezmax", "Aframax", "Panamax", "MR", "Handy", "Small", None]
PAGE = 5000
TYPE_ORIGINS = ("Register", "Name/hull/feed", "Size guess", "Unknown")
NO_WEIGHT_REASONS = ("Gas carrier", "No deadweight", "No draft/hull")


def fetch_vessels(api_url, hours):
    ships, offset = {}, 0
    while True:
        url = f"{api_url.rstrip('/')}/api/vessels?limit={PAGE}&offset={offset}&seen_within_hours={hours}"
        with urllib.request.urlopen(url, timeout=120) as response:
            page = json.load(response)
        ships.update({ship["mmsi"]: ship for ship in page["vessels"]})
        offset += PAGE
        if offset >= page["total"]:
            return list(ships.values())


def known_fields(ship):
    return (
        ship.get("tanker_type") is not None,
        ship.get("cargo_tonnes") is not None,
        ship.get("cargo_status") in ("laden", "ballast"),
    )


def type_origin(ship):
    if ship.get("tanker_type") is None:
        return "Unknown"
    source = ship.get("tanker_type_source")
    return {"registry": "Register", "size": "Size guess"}.get(source, "Name/hull/feed")


def no_weight_reason(ship):
    """Why there is no cargo weight, checked in the app's own order; None when there is one.

    The API does not say "gas carrier": it is one with an LNG or LPG type, or an empty ship without
    the 0 tonnes that every other empty ship gets. A ship missing both deadweight and draft counts
    under deadweight only. The API's dwt is None unless a source gave it.
    """
    if ship.get("cargo_tonnes") is not None:
        return None
    if ship.get("tanker_type") in ("lng", "lpg") or ship.get("cargo_status") == "ballast":
        return "Gas carrier"
    return "No deadweight" if ship.get("dwt") is None else "No draft/hull"


def percent(count, total):
    return f"{100 * count / total:.1f}%" if total else "-"


def coverage_cells(ships):
    flags = [known_fields(ship) for ship in ships]
    counts = [sum(flag[i] for flag in flags) for i in range(3)]
    return [percent(n, len(ships)) for n in [*counts, sum(all(flag) for flag in flags)]]


def split_cells(classify, names):
    def cells(ships):
        found = [classify(ship) for ship in ships]
        return [percent(found.count(name), len(ships)) for name in names]
    return cells


def table(title, headers, cells, ships):
    groups = [(size or "Unknown", [s for s in ships if s.get("size_class") == size]) for size in SIZES]
    lines = [title, f"{'Size':<10}{'Ships':>7}" + "".join(f"{h:>16}" for h in headers)]
    for name, group in [*groups, ("Total", ships)]:
        lines.append(f"{name:<10}{len(group):>7}" + "".join(f"{c:>16}" for c in cells(group)))
    return "\n".join(lines)


def report(ships):
    return "\n\n".join([
        table("What is known", ("Tanker type", "Cargo weight", "Laden/ballast", "All three"), coverage_cells, ships),
        table("Where the tanker type comes from", TYPE_ORIGINS, split_cells(type_origin, TYPE_ORIGINS), ships),
        table("Why cargo weight is missing (share of all ships)", NO_WEIGHT_REASONS,
              split_cells(no_weight_reason, NO_WEIGHT_REASONS), ships),
    ])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(report(fetch_vessels(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 168)))
