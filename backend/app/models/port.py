"""Port database model."""

from geoalchemy2 import Geography, Geometry
from sqlalchemy import (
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
from sqlalchemy.orm import relationship

from app.database import Base


class Port(Base):
    __tablename__ = "ports"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), nullable=False, index=True)
    country = Column(String(100), nullable=True)
    region = Column(String(100), nullable=True)
    port_type = Column(String(50), nullable=True)  # oil_terminal, port, refinery
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    position = Column(Geography("POINT", srid=4326, spatial_index=False), nullable=True)
    berth_boundary = Column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=False), nullable=True)
    anchorage_boundary = Column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=False), nullable=True)
    max_vessel_size = Column(String(50), nullable=True)
    oil_capacity_barrels = Column(Float, nullable=True)
    max_parallel_berths = Column(Integer, nullable=True)
    # Matching IMF PortWatch port id (e.g. "port1091"); NULL when PortWatch has no counterpart.
    portwatch_portid = Column(String(32), nullable=True)

    cargo_events = relationship("CargoEvent", back_populates="port", lazy="dynamic")

    __table_args__ = (
        Index("idx_ports_position", "position", postgresql_using="gist"),
        Index("idx_ports_berth_boundary", "berth_boundary", postgresql_using="gist"),
        Index("idx_ports_anchorage_boundary", "anchorage_boundary", postgresql_using="gist"),
    )


class PortDailyStat(Base):
    """Daily port fullness and anchorage congestion rollup."""

    __tablename__ = "port_daily_stats"

    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), primary_key=True)
    stat_date = Column(Date, primary_key=True)
    berthed_count = Column(Integer, nullable=False, default=0)
    anchored_waiting_count = Column(Integer, nullable=False, default=0)
    avg_wait_hours = Column(Float, nullable=True)
    median_wait_hours = Column(Float, nullable=True)
    utilization_pct = Column(Float, nullable=True)
    data_source = Column(String(16), nullable=False, default="live", server_default="live")  # live | backfill
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"))


class PortInboundDaily(Base):
    """Ships heading to a port, counted every 10 minutes. No row: not recorded.

    The average of a UTC day is ``inbound_sum / run_count``. Rows with ``run_count`` 0 are from before
    2026-12-26: only the last count of the day, by a rule that left out ships without an ETA.
    """

    __tablename__ = "port_inbound_daily"

    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), primary_key=True)
    stat_date = Column(Date, primary_key=True)
    inbound_count = Column(Integer, nullable=False)  # last count of the day
    inbound_sum = Column(Integer, nullable=False, default=0, server_default="0")
    run_count = Column(Integer, nullable=False, default=0, server_default="0")
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)


class PortPresenceDaily(Base):
    """Average number of ships at berth and waiting over a finished UTC day (app/services/port_presence.py).

    NULL averages: unknown, as the sources did not agree.
    ``port_daily_stats`` holds the count at midnight itself.
    """

    __tablename__ = "port_presence_daily"

    port_id = Column(Integer, ForeignKey("ports.id", ondelete="CASCADE"), primary_key=True)
    stat_date = Column(Date, primary_key=True)
    inside_avg = Column(Float, nullable=True)
    waiting_avg = Column(Float, nullable=True)
    # Ships at anchor at the end of the day: how long they had waited by then. NULL when unknown or none
    avg_wait_hours = Column(Float, nullable=True)
    median_wait_hours = Column(Float, nullable=True)
    data_source = Column(String(8), nullable=False)  # history | replay | unknown
    calculation = Column(Integer, nullable=True)  # Version, see app/services/port_presence.py
    shown_ships_rule = Column(Integer, nullable=True)  # Days of another rule are worked out again
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"), nullable=False)


class PortWatchPortDaily(Base):
    """IMF PortWatch daily tanker port calls and cargo volumes (metric tonnes) for one port.

    PortWatch estimates these from satellite AIS draft changes, so they are a peer
    benchmark for our own estimates, not official statistics.
    """

    __tablename__ = "portwatch_port_daily"

    portid = Column(String(32), primary_key=True)
    date = Column(Date, primary_key=True)
    portname = Column(String(128), nullable=False)
    portcalls_tanker = Column(Integer, nullable=False, default=0)
    import_tanker_t = Column(Float, nullable=False, default=0)
    export_tanker_t = Column(Float, nullable=False, default=0)
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"))
