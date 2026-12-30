"""Analytics-related Pydantic schemas."""

from pydantic import BaseModel

from app.schemas.cargo import CargoEventResponse


class FlowDataPoint(BaseModel):
    source_region: str
    destination_region: str
    volume_barrels: float
    vessel_count: int


class VolumeOverTime(BaseModel):
    date: str
    volume_barrels: float
    event_count: int


class TopRoute(BaseModel):
    origin_port: str
    destination_port: str
    voyage_count: int
    total_volume_barrels: float


class FleetStatus(BaseModel):
    """Every ship is in one of the groups, so from in_transit to silent_not_judged they add up to total_vessels."""

    total_vessels: int
    # Heard in the last 6 hours
    in_transit: int
    at_port: int  # at a berth
    waiting: int  # at anchor near a port
    stopped_at_sea: int
    state_unknown: int
    # Silent for longer
    currently_dark: int  # possibly AIS off: went silent while sailing where we hear ships (app/utils/dark_ships.py)
    silent_unclear: int  # silent in port, at anchor or for a reason that we do not know
    out_of_range: int  # silent outside AIS coverage (not evidence of AIS being off)
    silent_not_judged: int  # nobody worked out why, mostly ships last heard long ago
    # The last known cargo of all ships, whichever group they are in
    loaded: int
    ballast: int


class DashboardStats(BaseModel):
    fleet: FleetStatus
    active_alerts: int  # possibly dark ships + ongoing_sts_events + unusual_chokepoints + rule_alerts
    ongoing_sts_events: int
    congested_chokepoints: int  # clearly more ships than normal
    unusual_chokepoints: int  # clearly more or fewer
    rule_alerts: int  # open alerts of the alert rules, without those about an unusual chokepoint
    recent_cargo_events: list[CargoEventResponse]
    daily_volume_barrels: float


class IngestionDataPoint(BaseModel):
    """A single time-bucket data point for ingestion analytics."""
    timestamp: str
    vessel_positions: int = 0
    chokepoint_transits: int = 0
    sts_events: int = 0
    ais_gaps: int = 0
    cargo_events: int = 0


class PositionSourceStat(BaseModel):
    """Position count and percentage share for an AIS data source."""
    source: str
    count: int
    percentage: float
