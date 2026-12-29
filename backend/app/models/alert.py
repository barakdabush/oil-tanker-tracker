"""Alert-related database models (AIS gaps, STS events, GNSS spoofing)."""

import uuid
from datetime import datetime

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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from app.database import Base


class AISGap(Base):
    __tablename__ = "ais_gaps"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    mmsi = Column(BigInteger, ForeignKey("vessels.mmsi"), nullable=False, index=True)
    gap_start = Column(DateTime(timezone=True), nullable=False)
    gap_end = Column(DateTime(timezone=True), nullable=True)
    last_known_lat = Column(Float, nullable=True)
    last_known_lon = Column(Float, nullable=True)
    reappear_lat = Column(Float, nullable=True)
    reappear_lon = Column(Float, nullable=True)
    distance_jumped_km = Column(Float, nullable=True)
    status = Column(
        Enum(
            "monitoring", "dark", "extended_dark", "resolved", "out_of_coverage", name="ais_gap_status"
        ),
        nullable=False,
        default="monitoring",
    )
    spoofing_suspected = Column(Boolean, default=False)
    near_port_on_reappear = Column(String(255), nullable=True)
    # Why a long silence is dark or out of coverage (app/utils/ais_coverage_grid.py), and the
    # motion its projection used: "track" (its own last positions), "reported" (AIS SOG/COG)
    # or "none". motion_source NULL = not worked out yet.
    silence_reason = Column(String(40), nullable=True)
    motion_source = Column(String(16), nullable=True)
    motion_speed_kn = Column(Float, nullable=True)
    motion_course = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))


class AISCoverageCell(Base):
    """1-degree cell of the empirical AIS coverage grid (app/utils/ais_coverage_grid.py)."""

    __tablename__ = "ais_coverage_cells"

    cell_lat = Column(Integer, primary_key=True)  # floor(latitude)
    cell_lon = Column(Integer, primary_key=True)  # floor(longitude)
    active_hours = Column(Integer, nullable=False)  # hours with >=1 tanker position in the window
    window_hours = Column(Integer, nullable=False)
    vessels = Column(Integer, nullable=False)  # distinct tankers heard in the window
    covered = Column(Boolean, nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)


class STSEvent(Base):
    __tablename__ = "sts_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    vessel_a_mmsi = Column(BigInteger, ForeignKey("vessels.mmsi"), nullable=False)
    vessel_b_mmsi = Column(BigInteger, ForeignKey("vessels.mmsi"), nullable=False)
    start_time = Column(DateTime(timezone=True), nullable=False)
    end_time = Column(DateTime(timezone=True), nullable=True)
    lat = Column(Float, nullable=True)
    lon = Column(Float, nullable=True)
    distance_from_port_km = Column(Float, nullable=True)
    vessel_a_draft_change = Column(Float, nullable=True)
    vessel_b_draft_change = Column(Float, nullable=True)
    estimated_volume_barrels = Column(Float, nullable=True)
    status = Column(
        Enum("detected", "ongoing", "confirmed", "dismissed", name="sts_status"),
        nullable=False,
        default="detected",
    )
    confidence = Column(Float, nullable=True)
    detection_rule = Column(String(16), nullable=True)  # contact (NULL on old rows), alongside, anchorage
    cargo_transfer = Column(String(16), nullable=True)  # confirmed, possible, unlikely, unknown
    cargo_from_mmsi = Column(BigInteger, nullable=True)
    sanctioned_vessel = Column(Boolean, nullable=True)
    # The first meeting of the same pair that this row belongs to, or its own id; NULL = not checked yet
    meeting_id = Column(UUID(as_uuid=True), ForeignKey("sts_events.id", ondelete="SET NULL"), nullable=True, index=True)
    draft_basis = Column(String(8), nullable=True)  # own, split, shared; see app.services.draft_sharing
    draft_shared_mmsi = Column(BigInteger, nullable=True)  # the ship whose draft change covers several meetings
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))


class STSOpenMeeting(Base):
    """Two tankers that are alongside each other now (app/services/sts_open_meetings.py). When they part it is
    an STSEvent and leaves this table."""

    __tablename__ = "sts_open_meetings"

    vessel_a_mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), primary_key=True)
    vessel_b_mmsi = Column(BigInteger, ForeignKey("vessels.mmsi", ondelete="CASCADE"), primary_key=True)
    started_at = Column(DateTime(timezone=True), nullable=False)
    last_together_at = Column(DateTime(timezone=True), nullable=False)


class GNSSSpoofingEvent(Base):
    """Detected regional GNSS spoofing / electronic warfare (EW) sink event."""

    __tablename__ = "gnss_spoofing_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    region_name = Column(String(128), nullable=False)
    center_lat = Column(Float, nullable=False)
    center_lon = Column(Float, nullable=False)
    radius_km = Column(Float, nullable=False, default=1.5)
    started_at = Column(DateTime(timezone=True), nullable=False, index=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=False, index=True)
    ended_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(16), nullable=False, default="active", index=True)  # active, ended
    severity = Column(String(16), nullable=False, default="moderate")  # moderate, high, severe
    peak_vessel_count = Column(Integer, nullable=False, default=0)
    total_vessel_count = Column(Integer, nullable=False, default=0)
    impacted_dwt = Column(Float, nullable=False, default=0.0)
    affected_mmsis = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    sample_vessels = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at = Column(DateTime(timezone=True), server_default=text("NOW()"))
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), onupdate=datetime.utcnow)

    __table_args__ = (
        Index("idx_gnss_spoofing_status_started", "status", "started_at"),
    )

