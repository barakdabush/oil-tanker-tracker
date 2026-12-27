"""Vessel-related database models."""

from datetime import datetime
import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.types import TypeDecorator

from app.database import Base
from app.utils.geo import known_speed


class StoredSpeed(TypeDecorator):
    """Reads an impossible speed as None. Rows from before 2026-12-25 can hold 102.3, and changing them
    all would mean unpacking compressed history."""

    impl = Float
    cache_ok = True

    def process_result_value(self, value, dialect):
        return known_speed(value)


class Vessel(Base):
    __tablename__ = "vessels"

    mmsi = Column(BigInteger, primary_key=True)
    imo = Column(BigInteger, nullable=True, index=True)
    name = Column(String(255), nullable=True, index=True)
    ship_type = Column(Integer, nullable=True)  # AIS type 80-89 for tankers
    flag = Column(String(10), nullable=True)
    callsign = Column(String(20), nullable=True)
    length = Column(Float, nullable=True)
    beam = Column(Float, nullable=True)
    draft = Column(Float, nullable=True)  # Current draft
    dwt = Column(Float, nullable=True)  # Deadweight tonnage
    # registry | us_fleet_list | hormuz_now | gross_tonnage; NULL = our guess from length x beam,
    # for totals and rules only: show a ship's own figure through app.utils.cargo.sourced_dwt
    dwt_source = Column(String(16), nullable=True)
    is_gas_carrier = Column(Boolean, nullable=True)  # NULL = not in the ship register
    # crude | product | chemical | lng | lpg | special; NULL = unknown (app/utils/tanker_types.py)
    tanker_type = Column(String(8), nullable=True)
    tanker_type_source = Column(String(12), nullable=True)  # registry | name | hull | hormuz_now | size
    destination = Column(String(255), nullable=True)
    eta = Column(DateTime(timezone=True), nullable=True)
    eta_updated_at = Column(DateTime(timezone=True), nullable=True)
    last_seen = Column(DateTime(timezone=True), nullable=True)
    last_lat = Column(Float, nullable=True)
    last_lon = Column(Float, nullable=True)
    last_speed = Column(Float, nullable=True)
    last_course = Column(Float, nullable=True)
    last_heading = Column(Float, nullable=True)  # Where the bow points: app.utils.geo.bow_direction
    last_source = Column(String(64), nullable=True)
    operational_state = Column(String(32), nullable=True, index=True)
    state_reason = Column(String(48), nullable=True)
    state_since = Column(DateTime(timezone=True), nullable=True)
    # For a ship in port, also through a silence (app/services/port_stay_tracker.py). NULL: not worked out yet
    lying_since = Column(DateTime(timezone=True), nullable=True)
    lying_since_known = Column(Boolean, nullable=True)  # False: at least since then
    current_port_id = Column(Integer, ForeignKey("ports.id", ondelete="SET NULL"), nullable=True, index=True)
    cargo_status = Column(String(16), nullable=True)  # laden, ballast, unknown
    # Lightest and deepest draft ever reported, typing errors included. Decide laden or ballast.
    min_draft = Column(Float, nullable=True)
    max_draft = Column(Float, nullable=True)
    # The ship's own empty and full draft, NULL when not known (app/services/draft_history.py). Decide the weight.
    own_empty_draft = Column(Float, nullable=True)
    own_full_draft = Column(Float, nullable=True)
    registered_draft = Column(Float, nullable=True)  # Maximum draught from the ship register
    # The MMSI this ship was heard under later (app/services/ship_records.py); such a record is not counted
    superseded_by_mmsi = Column(BigInteger, nullable=True)
    superseded_surely = Column(Boolean, nullable=True)  # False: only probably the same ship
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), onupdate=datetime.utcnow)

    positions = relationship("VesselPosition", back_populates="vessel", lazy="dynamic")
    cargo_events = relationship("CargoEvent", back_populates="vessel", lazy="dynamic")
    state_history = relationship("VesselStateHistory", back_populates="vessel", lazy="dynamic")


class VesselStateHistory(Base):
    """Interval-based log of vessel operational state transitions."""

    __tablename__ = "vessel_state_history"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False, index=True)
    state = Column(String(32), nullable=False, index=True)
    cargo_status = Column(String(16), nullable=True)
    port_id = Column(Integer, ForeignKey("ports.id", ondelete="SET NULL"), nullable=True, index=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    duration_hours = Column(Float, nullable=True)
    start_lat = Column(Float, nullable=True)
    start_lon = Column(Float, nullable=True)
    # Worked out later (app/services/port_stay_tracker.py); the columns above stay what we heard.
    # Port and state are set for a silence in which the ship did not leave the port
    lying_port_id = Column(Integer, nullable=True)
    lying_state = Column(String(32), nullable=True)
    lying_since = Column(DateTime(timezone=True), nullable=True)
    lying_since_known = Column(Boolean, nullable=True)

    vessel = relationship("Vessel", back_populates="state_history")

    __table_args__ = (
        Index("idx_vsh_mmsi_started", "mmsi", "started_at"),
        Index("idx_vsh_state_started", "state", "started_at"),
        Index("idx_vsh_port_started", "port_id", "started_at"),
    )


class VesselPosition(Base):
    __tablename__ = "vessel_positions"

    time = Column(DateTime(timezone=True), primary_key=True, server_default=text("NOW()"))
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi"), primary_key=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    speed = Column(StoredSpeed, nullable=True)  # Speed over ground (knots)
    course = Column(Float, nullable=True)  # Course over ground (degrees)
    heading = Column(Float, nullable=True)  # True heading (degrees)
    draft = Column(Float, nullable=True)
    nav_status = Column(Integer, nullable=True)  # Navigation status code
    source = Column(String(64), nullable=True)

    vessel = relationship("Vessel", back_populates="positions")

    __table_args__ = (
        Index("idx_vessel_positions_mmsi_time", "mmsi", "time"),
    )


class VesselDraftDay(Base):
    """One draft a ship reported on one UTC day, as stored in vessel_positions."""

    __tablename__ = "vessel_draft_days"

    day = Column(Date, primary_key=True)
    mmsi = Column(BigInteger, primary_key=True)
    draft = Column(Float, primary_key=True)
    reports = Column(Integer, nullable=False)
    first_seen = Column(DateTime(timezone=True), nullable=False)
    last_seen = Column(DateTime(timezone=True), nullable=False)
