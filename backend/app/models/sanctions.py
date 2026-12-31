"""The sanctions lists we hold: which ships are on them, and how old our copy is."""

from sqlalchemy import BigInteger, Column, Date, DateTime, Integer, String, text

from app.database import Base


class OfacSanctionedVessel(Base):
    """A ship on the US (OFAC SDN) list."""

    __tablename__ = "ofac_sanctioned_vessels"

    uid = Column(Integer, primary_key=True)  # OFAC ent_num
    imo = Column(BigInteger, nullable=True, index=True)
    mmsi = Column(BigInteger, nullable=True, index=True)
    name = Column(String(255), nullable=False, index=True)
    callsign = Column(String(20), nullable=True)
    sdn_type = Column(String(32), nullable=True)
    program = Column(String(128), nullable=True)
    flag = Column(String(64), nullable=True)
    vessel_type = Column(String(64), nullable=True)
    remarks = Column(String(1000), nullable=True)
    updated_at = Column(DateTime(timezone=True), server_default=text("NOW()"))


class UkSanctionedVessel(Base):
    """A ship on the UK Sanctions List, which has no MMSI numbers. Its own table, as each fetcher deletes
    what its file no longer has."""

    __tablename__ = "uk_sanctioned_vessels"

    uid = Column(String(32), primary_key=True)  # "Unique ID", for example RUS2351
    imo = Column(BigInteger, nullable=True, index=True)
    name = Column(String(255), nullable=False)
    regime = Column(String(255), nullable=False)  # the UK regulation, as written on the list
    measures = Column(String(255), nullable=True)  # what the list imposes on this ship
    designated_on = Column(Date, nullable=True)


class SanctionsListCopy(Base):
    """How old our copy of a list is. Only the UK file says its date and is checked for changes."""

    __tablename__ = "sanctions_list_copies"

    listed_by = Column(String(8), primary_key=True)
    list_date = Column(Date, nullable=False)  # "Report Date" in the file
    checked_at = Column(DateTime(timezone=True), nullable=False)  # last time we knew that our copy was the newest
    etag = Column(String(128), nullable=True)
    ships = Column(Integer, nullable=False)  # with an IMO number
