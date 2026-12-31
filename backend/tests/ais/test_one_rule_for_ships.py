"""Every query that shows or counts ships must leave out river barges and small craft, with the shared rule.

A screen, alert or forecast that forgets it shows other numbers than the rest of the app. The test reads the code: a query
on a table with ships needs the rule, or must be about ships that were chosen before, or stand in EXCEPTIONS with a reason.
"""

import ast
import re
from collections import defaultdict
from pathlib import Path

import app.models  # noqa: F401  every table
from app.database import Base

APP = Path(__file__).parents[2] / "app"

_COLLECTS = "collects, joins or cleans the data of every ship; the rule applies when the data is read"
_RECEPTION = "measures what we receive, not the fleet: a barge that is heard proves reception as well"
_MIDNIGHT = "port_daily_stats keeps barges, as it checks other counts; only the snapshots still use it (NOT DONE YET)"

# Whole files that show and count nothing
FILES_WITHOUT_THE_RULE = {
    "services/ais_ingestion.py": _COLLECTS,
    "services/cargo_detector.py": _COLLECTS,
    "services/chokepoint_monitor.py": _COLLECTS,
    "services/dark_fleet_detector.py": _COLLECTS,
    "services/draft_history.py": _COLLECTS,
    "services/draft_repair.py": _COLLECTS,
    "services/position_cleanup.py": _COLLECTS,
    "services/speed_cleanup.py": _COLLECTS,
    "services/sts_detector.py": _COLLECTS,
    "services/sts_evidence.py": _COLLECTS,
    "services/sts_meetings.py": _COLLECTS,
    "services/vessel_dedup_audit.py": _COLLECTS,
    "services/vessel_registry_fetcher.py": _COLLECTS,
    "services/data_coverage.py": _RECEPTION,
    "api/system.py": _RECEPTION,
    "api/debug.py": "for administrators: shows what is stored",
    "services/data_checks/checks.py": "looks for wrong rows in all stored data",
    "services/port_berthing_replay.py": _COLLECTS,
}

# file::function -> (number of queries without the rule, why). One more, or one less, fails
QUERIES_WITHOUT_THE_RULE = {
    "api/analytics.py::get_ingestion_analytics": (1, _RECEPTION),
    "api/analytics.py::get_position_sources": (1, _RECEPTION),
    "api/chokepoints.py::get_coverage_confidence": (2, _RECEPTION),
    "api/analytics.py::get_sanctioned_vessels": (1, "a ship on a sanctions list is named whatever its size"),
    "api/satellite.py::list_satellite_detections": (1, "objects on a radar image, most without a known ship"),
    "api/satellite.py::get_satellite_summary": (1, "objects on a radar image, most without a known ship"),
    "services/global_oil_feature_builder.py::aggregate": (
        5, "NOT DONE YET: ships in the last position of a day, new and ended AIS gaps, strait transits and ship states. They "
        "change together with their history"
    ),
    "services/global_oil_feature_builder.py::recompute_cargo_history": (1, "only the time of the first stored event"),
    "services/daily_ship_counts.py::count_possibly_dark": (1, "only the time of the first stored reason"),
    "services/daily_ship_counts.py::count_floating_storage": (1, "only the time of the first stored state"),
    "services/fleet_movement.py::_count_gaps": (1, "only the time of the first stored gap"),
    "services/fleet_movement.py::_count_states": (1, "only the time of the first stored state"),
    "services/fleet_movement.py::missing_days": (1, "only the start of the history"),
    "services/gnss_spoofing_detector.py::build_spoofing_overview": (1, "events that were made from shown ships only"),
    "services/gnss_spoofing_detector.py::run_once": (2, _COLLECTS),
    "services/oil_on_water_estimator.py::compute": (1, "looks up the silence of ships that were chosen by the rule"),
    "services/gfw_identity_fetcher.py::_sts_imos": (1, _COLLECTS),
    "services/late_call_drafts.py::look_again": (1, _COLLECTS),
    "services/late_call_drafts.py::_weigh_events_again": (1, _COLLECTS),
    "services/passage_history.py::_cargo_can_be_known": (1, "only whether any ship has its own draft range"),
    "services/passage_monitor.py::_last_positions_before": (1, "positions of ships that were chosen before"),
    "services/passage_monitor.py::store_hearing": (1, _RECEPTION),
    "services/passage_monitor.py::_start_of_first_scan": (1, "only the time of the last stored passage"),
    "services/port_presence.py::missing_days": (1, "only the start of the history"),
    "services/port_reception.py::module": (2, _RECEPTION),
    "services/port_wait_tracker.py::module": (1, "NOT DONE YET: the port wait of the snapshots, which changes together with its history"),
    "services/port_wait_tracker.py::history_handover": (1, "only the start of the history"),
    "services/port_wait_tracker.py::refresh": (1, _COLLECTS),
    "services/port_wait_tracker.py::_berthed_mmsis": (1, _COLLECTS),
    "services/port_stats_backfill.py::_load_candidates": (1, "count_ships_at applies the rule in Python; " + _MIDNIGHT),
    "services/sentinel1_sar_detector.py::_load_ais_candidates": (1, "names an object on a radar image, which can be any ship"),
    "services/sentinel1_sar_detector.py::_load_prior_dark_points": (1, "objects on a radar image without a known ship"),
    "services/ship_records.py::mark_replaced_records": (1, _COLLECTS),
    "services/us_crude_exports.py::load_crude_export_check": (1, "only the time of the first call at a US port"),
    "services/vessel_search.py::find_past_identities": (2, "old names of ships; the list that uses them has the rule"),
    "services/vessel_state_classifier.py::_classify_once": (4, f"{_COLLECTS}; {_MIDNIGHT}"),
}

_RULE = re.compile(r"commercial_tanker_filter|COMMERCIAL_TANKER_SQL_PREDICATE|of_shown_ship|is_in_port_now|load_valid_sts_events|\b_SHOWN\b")
# Of an MMSI that is given: "= :mmsi", "= ANY(:ids)", ".in_(mmsis)" or "== mmsi", but not a join or a subquery
_CHOSEN_SHIPS = re.compile(
    r"mmsi\s*=\s*(?:ANY\s*\(|:)|mmsi IN \(:|mmsi\.in_\((?!\s*select)|mmsi ==(?!\s*[A-Z]\w*\.)(?!\s*\w+\.c\.)"
)


def _ship_tables() -> dict[str, str]:
    """``{model or table name: table}`` of every table whose rows are about a ship."""
    names = {}
    for mapper in Base.registry.mappers:
        table = mapper.local_table
        if any("mmsi" in column.name for column in table.columns):
            names[mapper.class_.__name__] = names[table.name] = table.name
    return names


_NAMES = _ship_tables()
_MODEL_NAMES = {name for name in _NAMES if name[0].isupper()}
_READS_A_MODEL = re.compile(rf"\bselect\([^\n]*?\b({'|'.join(_MODEL_NAMES)})\b|\bselect\(\s*(?:\w+\.)*({'|'.join(_MODEL_NAMES)})\b")
_READS_A_TABLE = re.compile(rf"\b(?:FROM|JOIN)\s+({'|'.join(_NAMES.keys() - _MODEL_NAMES)})\b")


def _source_of(node: ast.stmt, lines: list[str]) -> str:
    return "\n".join(lines[node.lineno - 1 : node.end_lineno])


class _Statement:
    def __init__(self, node: ast.stmt, lines: list[str]):
        self.line = node.lineno
        self.source = _source_of(node, lines)
        targets = node.targets if isinstance(node, ast.Assign) else [getattr(node, "target", None)]
        self.names = {target.id for target in targets if isinstance(target, ast.Name)}
        self.used = {name.id for name in ast.walk(node) if isinstance(name, ast.Name)} - self.names


def _statements(body: list[ast.stmt], lines: list[str]) -> list[_Statement]:
    """The simple statements of a function or module, also inside if, for, with and try, but not of inner functions."""
    found = []
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue  # Docstring
        blocks = [getattr(node, name, []) for name in ("body", "orelse", "finalbody")]
        blocks += [handler.body for handler in getattr(node, "handlers", [])]
        if any(blocks):
            for block in blocks:
                found += _statements(block, lines)
        else:
            found.append(_Statement(node, lines))
    return found


def _reads_ships(sql_or_code: str) -> bool:
    return bool(_READS_A_MODEL.search(sql_or_code) or _READS_A_TABLE.search(sql_or_code))


def _queries_without_the_rule(path: Path) -> dict[str, list[int]]:
    """``{function: lines}``. A query that is built in steps, or from a function of the same file, counts as one."""
    source = path.read_text()
    tree, lines = ast.parse(source), source.split("\n")
    module = _statements(tree.body, lines)
    functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    found = defaultdict(list)
    for name, own in [("module", module)] + [(f.name, _statements(f.body, lines)) for f in functions]:
        by_name = defaultdict(list)
        for statement in module + own if name != "module" else module:
            for target in statement.names:
                by_name[target].append(statement)

        helpers = {f.name: _source_of(f, lines) for f in functions if f.name != name}

        def whole(statement: _Statement) -> str:
            parts, waiting, seen = [statement.source], statement.used | statement.names, set()
            while waiting:
                name = waiting.pop()
                seen.add(name)
                parts.append(helpers.get(name, ""))
                for part in by_name.get(name, ()):
                    parts.append(part.source)
                    waiting |= part.used - seen
            return "\n".join(parts)

        for statement in own:
            if _reads_ships(statement.source):
                query = whole(statement)
                if not _RULE.search(query) and not _CHOSEN_SHIPS.search(query):
                    found[name].append(statement.line)
    return found


def _all_queries_without_the_rule() -> dict[str, list[int]]:
    return {
        f"{path.relative_to(APP)}::{function}": lines
        for path in sorted(APP.rglob("*.py"))
        for function, lines in _queries_without_the_rule(path).items()
    }


def test_every_query_on_ships_uses_the_shared_rule():
    without = _all_queries_without_the_rule()
    missing = {
        place: lines for place, lines in without.items()
        if place.split("::")[0] not in FILES_WITHOUT_THE_RULE and len(lines) > QUERIES_WITHOUT_THE_RULE.get(place, (0,))[0]
    }
    assert not missing, (
        "These queries (place: lines) read ships without the rule that hides river barges and small craft. Add "
        "commercial_tanker_filter, COMMERCIAL_TANKER_SQL_PREDICATE or of_shown_ship, or an exception with its reason: "
        f"{missing}"
    )
    files = {place.split("::")[0] for place in without}
    old = [place for place, (count, _) in QUERIES_WITHOUT_THE_RULE.items() if len(without.get(place, [])) < count]
    old += FILES_WITHOUT_THE_RULE.keys() - files
    assert not old, f"These exceptions are no longer needed. Lower the number or remove them: {old}"


def test_the_scan_finds_a_query_without_the_rule(tmp_path):
    """One filtered query does not cover for another one in the same function."""
    path = tmp_path / "screen.py"
    path.write_text('''
SHOWN = f"SELECT count(*) FROM vessels v WHERE {COMMERCIAL_TANKER_SQL_PREDICATE}"
RAW = "SELECT count(*) FROM cargo_events"

def _only_shown(query):
    return query.where(commercial_tanker_filter(Vessel))

async def screen(db, mmsi):
    total = await db.execute(select(func.count()).select_from(Vessel).where(commercial_tanker_filter(Vessel)))
    if total:
        cargo = await db.execute(select(func.sum(CargoEvent.estimated_volume_barrels)).where(CargoEvent.created_at > 1))
    joined = select(AISGap).join(Vessel, Vessel.mmsi == AISGap.mmsi)
    steps = select(PortCall)
    steps = steps.where(of_shown_ship(PortCall.mmsi))
    helped = _only_shown(select(Vessel))
    one_ship = select(CargoEvent).where(CargoEvent.mmsi == mmsi)
    ports = select(Port)
''')
    assert _queries_without_the_rule(path) == {"module": [3], "screen": [11, 12]}
