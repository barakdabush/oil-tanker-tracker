"""Cargo-related database models."""

import uuid

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from app.database import Base


class CargoEvent(Base):
    __tablename__ = "cargo_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False, index=True)
    port_id = Column(Integer, ForeignKey("ports.id"), nullable=True)
    event_type = Column(Enum("loading", "unloading", "unknown", name="cargo_event_type"), nullable=False)
    arrival_time = Column(DateTime(timezone=True), nullable=True)
    departure_time = Column(DateTime(timezone=True), nullable=True)
    draft_arrival = Column(Float, nullable=True)
    draft_departure = Column(Float, nullable=True)
    draft_change = Column(Float, nullable=True)
    estimated_volume_barrels = Column(Float, nullable=True)
    confidence = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))

    vessel = relationship("Vessel", back_populates="cargo_events")
    port = relationship("Port", back_populates="cargo_events")


class VoyageLeg(Base):
    __tablename__ = "voyage_legs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False, index=True)
    origin_port_id = Column(Integer, ForeignKey("ports.id"), nullable=True)
    destination_port_id = Column(Integer, ForeignKey("ports.id"), nullable=True)
    departure_time = Column(DateTime(timezone=True), nullable=True)
    arrival_time = Column(DateTime(timezone=True), nullable=True)
    cargo_type = Column(Enum("loaded", "ballast", "unknown", name="cargo_type"), nullable=True)
    estimated_volume_barrels = Column(Float, nullable=True)
    distance_nm = Column(Float, nullable=True)


class PortCall(Base):
    """A completed tanker port call, built from the vessel state history.

    Every call the detector sees is kept, including those with no usable draft
    change, so "calls seen" and "cargo measured" can be told apart. Calls that moved
    cargo link to their `cargo_events` row.
    """

    __tablename__ = "port_calls"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False)
    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), nullable=False)
    arrival_time = Column(DateTime(timezone=True), nullable=False)
    berth_start = Column(DateTime(timezone=True), nullable=False)
    departure_time = Column(DateTime(timezone=True), nullable=False)
    draft_in = Column(Float, nullable=True)
    draft_out = Column(Float, nullable=True)
    outcome = Column(String(16), nullable=False)  # loading | unloading | no_change | no_draft
    cargo_event_id = Column(UUID(as_uuid=True), ForeignKey("cargo_events.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))

    __table_args__ = (
        UniqueConstraint("mmsi", "port_id", "arrival_time", name="uq_port_calls_visit"),
        Index("idx_port_calls_port_departure", "port_id", "departure_time"),
    )


class PortBerthing(Base):
    """The first berth of a tanker port call and the wait from arrival to it.

    One row per call, written as soon as the ship berths (no need to wait for the
    departure), so each ship's wait counts once, on the UTC day it berthed. Calls where
    the ship berthed straight away are kept with a zero wait.
    """

    __tablename__ = "port_berthings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), nullable=False)
    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), nullable=False)
    arrival_time = Column(DateTime(timezone=True), nullable=False)
    berth_start = Column(DateTime(timezone=True), nullable=False)
    wait_hours = Column(Float, nullable=False)
    # False: the ship appeared in the port area after an AIS silence, so wait_hours is a lower bound.
    arrival_known = Column(Boolean, nullable=False)
    # history: from the live state classifier's interval log; replay: rebuilt from stored
    # positions for days before that log existed (see app.services.port_berthing_replay).
    source = Column(String(16), nullable=False, default="history", server_default="history")
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))

    __table_args__ = (
        UniqueConstraint("mmsi", "port_id", "berth_start", name="uq_port_berthings_berth"),
        Index("idx_port_berthings_port_berth", "port_id", "berth_start"),
    )


class PortStay(Base):
    """One visit of a ship to a port, also through a silence in which it lay still (app/services/port_stay_tracker.py).

    The waits and the time in port that we show. A row can change until 48 hours after a silence began.
    """

    __tablename__ = "port_stays"

    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), primary_key=True)
    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), primary_key=True)
    berth_start = Column(DateTime(timezone=True), primary_key=True)
    arrival_time = Column(DateTime(timezone=True), nullable=False)
    arrival_known = Column(Boolean, nullable=False)  # False: the ship can have been there before
    wait_hours = Column(Float, nullable=False)  # From arrival to berth
    wait_known = Column(Boolean, nullable=False)  # False: arrival or berth was in a silence
    departure_time = Column(DateTime(timezone=True), nullable=True)  # NULL: still there, or not sure yet
    departure_known = Column(Boolean, nullable=False)  # False: it went silent before it left

    __table_args__ = (
        Index("idx_port_stays_port_berth", "port_id", "berth_start"),
        Index("idx_port_stays_port_departure", "port_id", "departure_time"),
    )
