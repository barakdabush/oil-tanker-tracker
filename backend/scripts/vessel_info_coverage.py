#!/usr/bin/env python3
"""Share of tankers, by size class, with known tanker type, cargo weight and laden/ballast status.

Read-only. Usage: python3 vessel_info_coverage.py http://SERVER:8000 [hours since last seen, default 168]
"""
import json
import sys
import urllib.request

SIZES = ["VLCC", "Suezmax", "Aframax", "Panamax", "MR", "Handy", "Small", None]
PAGE = 5000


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


def row(name, ships):
    flags = [known_fields(ship) for ship in ships]
    counts = [sum(column) for column in zip(*flags)] or [0, 0, 0]
    counts.append(sum(all(f) for f in flags))
    cells = [f"{100 * n / len(ships):.1f}%" if ships else "-" for n in counts]
    return f"{name:<10}{len(ships):>7}" + "".join(f"{c:>15}" for c in cells)


def report(ships):
    header = f"{'Size':<10}{'Ships':>7}" + "".join(
        f"{h:>15}" for h in ("Tanker type", "Cargo weight", "Laden/ballast", "All three"))
    rows = [row(size or "Unknown", [s for s in ships if s.get("size_class") == size]) for size in SIZES]
    return "\n".join([header, *rows, row("Total", ships)])


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    print(report(fetch_vessels(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else 168)))
