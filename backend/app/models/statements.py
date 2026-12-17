"""Who-said-what statement intelligence models.

Stores:
- ``actors``: Public figures, governments and institutions whose statements move oil
  (heads of state, ministers, OPEC, central banks, oil majors). Each has name aliases
  used to match free-text mentions to one canonical actor.
- ``statements``: One public statement by a speaker actor, optionally about a target
  actor, extracted from a free news source. The quote is always a verbatim span of the
  source text so it can be checked against ``source_url``.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, TIMESTAMP

from app.database import Base


class Actor(Base):
    """Canonical public actor (person, state or organization) that can speak or be spoken about."""

    __tablename__ = "actors"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slug = Column(String(64), nullable=False, unique=True, index=True)
    name = Column(String(128), nullable=False)
    actor_type = Column(String(16), nullable=False)  # person | state | org
    country = Column(String(64))
    role = Column(String(128))
    affiliation = Column(String(64))  # slug of the state/org a person speaks for
    aliases = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))


class Statement(Base):
    """A statement by ``speaker`` (optionally about ``target``) at ``said_at``."""

    __tablename__ = "statements"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    dedup_key = Column(String(64), nullable=False, unique=True)

    speaker_id = Column(Integer, ForeignKey("actors.id", ondelete="CASCADE"), nullable=False)
    target_id = Column(Integer, ForeignKey("actors.id", ondelete="CASCADE"), nullable=True)
    said_at = Column(TIMESTAMP(timezone=True), nullable=False)

    quote = Column(Text, nullable=False)          # verbatim span of the source text
    context = Column(Text)                        # full headline/summary the quote came from
    is_direct_quote = Column(Boolean, nullable=False, default=False)
    verb = Column(String(32))                     # says | warns | threatens | ...
    topic = Column(String(32), nullable=False, default="general")
    stance = Column(Float, nullable=False, default=0.0)  # -1 hostile .. +1 conciliatory
    confidence = Column(Float, nullable=False, default=0.5)
    extraction_method = Column(String(16), nullable=False, default="rule")  # rule | llm

    source_name = Column(String(128))
    source_url = Column(Text)
    article_id = Column(
        BigInteger,
        ForeignKey("news_articles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    mention_count = Column(Integer, nullable=False, default=1)  # syndicated copies merged here

    created_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))

    __table_args__ = (
        Index("idx_statements_speaker_time", "speaker_id", "said_at"),
        Index("idx_statements_target_time", "target_id", "said_at"),
        Index("idx_statements_said_at", "said_at"),
    )
