"""Vessel schedule, destination resolution, and global UN/LOCODE reference models."""

import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import relationship

from app.database import Base


class UnlocodePort(Base):
    """Global UN/LOCODE maritime port and tanker anchorage reference dictionary."""

    __tablename__ = "unlocode_ports"

    locode = Column(String(16), primary_key=True)
    name = Column(String(255), nullable=False, index=True)
    normalized_name = Column(String(255), nullable=False, index=True)
    country_code = Column(String(2), nullable=False, index=True)
    region = Column(String(64), nullable=False, index=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    is_anchorage = Column(Boolean, nullable=False, default=False, server_default=text("false"))
    oil_port_id = Column(Integer, ForeignKey("ports.id", ondelete="SET NULL"), nullable=True, index=True)


class VesselSchedule(Base):
    """Current evaluated schedule, delay status, and projected sea route per vessel."""

    __tablename__ = "vessel_schedules"

    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), primary_key=True)
    raw_destination = Column(String(255), nullable=True)
    resolved_locode = Column(
        String(16),
        ForeignKey("unlocode_ports.locode", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    match_method = Column(String(32), nullable=True)  # unlocode, alias, name_prefix, fuzzy, for_orders, unmatched
    match_confidence = Column(Float, nullable=True)

    reported_eta = Column(DateTime(timezone=True), nullable=True)
    original_eta = Column(DateTime(timezone=True), nullable=True)
    calculated_eta = Column(DateTime(timezone=True), nullable=True)

    remaining_distance_nm = Column(Float, nullable=True)
    assumed_speed_knots = Column(Float, nullable=True)
    delay_hours = Column(Float, nullable=True)  # positive = late, negative = early
    eta_slippage_hours = Column(Float, nullable=True)  # reported_eta - original_eta

    schedule_status = Column(String(24), nullable=False, default="unmapped", index=True)
    # on_time | slight_delay | delayed | overdue | stale_eta | arrived | for_orders | unmapped

    route_type = Column(String(16), nullable=True)  # searoute | direct_fallback
    route_geojson = Column(JSONB, nullable=True)  # [[lat, lon], ...] simplified polyline
    last_routed_lat = Column(Float, nullable=True)
    last_routed_lon = Column(Float, nullable=True)

    voyage_started_at = Column(DateTime(timezone=True), nullable=True)
    evaluated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False, index=True)

    vessel = relationship("Vessel", backref="schedule", uselist=False)
    destination_port = relationship("UnlocodePort")

    __table_args__ = (
        Index("idx_vessel_schedules_status_eval", "schedule_status", "evaluated_at"),
        Index("idx_vessel_schedules_locode_status", "resolved_locode", "schedule_status"),
    )


class VesselScheduleHistory(Base):
    """Historical voyage schedule, ETA-creep, and actual-vs-planned arrival log."""

    __tablename__ = "vessel_schedule_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False, index=True)
    resolved_locode = Column(
        String(16),
        ForeignKey("unlocode_ports.locode", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    raw_destination = Column(String(255), nullable=True)

    voyage_started_at = Column(DateTime(timezone=True), nullable=False, server_default=text("NOW()"))
    original_eta = Column(DateTime(timezone=True), nullable=True)
    final_reported_eta = Column(DateTime(timezone=True), nullable=True)
    actual_arrival_at = Column(DateTime(timezone=True), nullable=True)
    actual_berth_at = Column(DateTime(timezone=True), nullable=True)

    transit_delay_hours = Column(Float, nullable=True)
    anchorage_wait_hours = Column(Float, nullable=True)
    eta_updates_count = Column(Integer, nullable=False, default=0, server_default=text("0"))
    max_slippage_hours = Column(Float, nullable=True)
    outcome = Column(String(24), nullable=False, default="in_progress", index=True)
    # in_progress | arrived_on_time | arrived_late | rerouted | abandoned

    __table_args__ = (
        Index("idx_vshist_mmsi_started", "mmsi", "voyage_started_at"),
        Index("idx_vshist_locode_outcome", "resolved_locode", "outcome"),
    )
