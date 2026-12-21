# Statements pipeline was removed from the app; these models stay only so the
# existing tables (and their data) keep matching the migrations.
"""Who-said-what statement intelligence models.

- ``actors``: public figures, governments, parties and institutions, merged from all topic
  packs (``app/statements/config/packs``). ``domains`` lists the packs an actor belongs to.
- ``statement_channels``: the news channels from ``channels.toml`` with their fetch health.
- ``statement_articles``: raw items each channel fetched (headline + summary), waiting for
  or already read by the extractor.
- ``actor_candidates``: Hebrew politicians found by title ("ח"כ X") waiting for approval.
- ``statement_gdelt_files``: GDELT archive files already read, per channel.
- ``statements``: one statement by a speaker, optionally about a target. The quote is
  always a verbatim span of the source text so it can be checked against ``source_url``.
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
    affiliations = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    aliases = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    domains = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # pack: from config/packs, kept in step with the file. approved: from a candidate.
    # manual: added or edited through the API; the file no longer changes it.
    origin = Column(String(16), nullable=False, server_default="pack")
    active = Column(Boolean, nullable=False, server_default=text("true"))  # false: removed, not matched
    updated_at = Column(TIMESTAMP(timezone=True))
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))


class ActorCandidate(Base):
    """A person found by title in Hebrew headlines ("ח"כ שיקלי") who is not a known actor yet.

    Waits for a person to approve (becomes an ``actors`` row, origin ``approved``) or decline
    (never proposed again). Grouped by surname: "שיקלי" and "עמיחי שיקלי" are one candidate.
    """

    __tablename__ = "actor_candidates"

    id = Column(Integer, primary_key=True, autoincrement=True)
    domain = Column(String(64), nullable=False)
    surname = Column(String(64), nullable=False)
    name = Column(String(128), nullable=False)  # fullest form seen, e.g. "עמיחי שיקלי"
    name_variants = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # form -> count
    titles = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))  # ח"כ / השר -> count
    sightings = Column(Integer, nullable=False, default=0)
    status = Column(String(16), nullable=False, server_default="pending")  # pending | approved | declined
    actor_id = Column(Integer, ForeignKey("actors.id", ondelete="SET NULL"), nullable=True)
    first_seen_at = Column(TIMESTAMP(timezone=True))
    last_seen_at = Column(TIMESTAMP(timezone=True))
    decided_at = Column(TIMESTAMP(timezone=True))
    created_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))

    __table_args__ = (
        Index("uq_actor_candidates_domain_surname", "domain", "surname", unique=True),
        Index("idx_actor_candidates_status", "status", "sightings"),
    )


class ActorCandidateMention(Base):
    """Which article named a candidate, to show examples and re-read them once approved."""

    __tablename__ = "actor_candidate_mentions"

    candidate_id = Column(Integer, ForeignKey("actor_candidates.id", ondelete="CASCADE"), primary_key=True)
    article_id = Column(BigInteger, ForeignKey("statement_articles.id", ondelete="CASCADE"), primary_key=True, index=True)


class StatementChannel(Base):
    """A configured news channel and the health of its last fetch."""

    __tablename__ = "statement_channels"

    key = Column(String(64), primary_key=True)
    name = Column(String(160), nullable=False)
    kind = Column(String(32), nullable=False)
    language = Column(String(8), nullable=False, default="en")
    domains = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    enabled = Column(Boolean, nullable=False, default=True)
    settings = Column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    in_config = Column(Boolean, nullable=False, default=True)  # false once removed from channels.toml
    last_fetched_at = Column(TIMESTAMP(timezone=True))
    last_status = Column(String(16))  # ok | error
    last_error = Column(Text)
    last_item_count = Column(Integer)
    items_total = Column(Integer, nullable=False, default=0)
    updated_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))


class StatementGdeltFile(Base):
    """A GDELT 15-minute file a ``gdelt`` channel has read (so it is never read twice)."""

    __tablename__ = "statement_gdelt_files"

    channel_key = Column(String(64), ForeignKey("statement_channels.key", ondelete="CASCADE"), primary_key=True)
    stream = Column(String(8), primary_key=True)  # en | he
    file_ts = Column(TIMESTAMP(timezone=True), primary_key=True)
    status = Column(String(16), nullable=False)  # ok | missing (GDELT has no file for that slot)
    rows_read = Column(Integer, nullable=False, default=0)
    items_kept = Column(Integer, nullable=False, default=0)
    done_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))


class StatementArticle(Base):
    """A headline/summary fetched by a channel, input to the extractor."""

    __tablename__ = "statement_articles"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    channel_key = Column(String(64), ForeignKey("statement_channels.key", ondelete="CASCADE"), nullable=False)
    url_hash = Column(String(64), nullable=False)
    url = Column(Text, nullable=False)
    source_name = Column(String(160))
    title = Column(Text, nullable=False)
    summary = Column(Text)
    language = Column(String(8), nullable=False, default="en")
    published_at = Column(TIMESTAMP(timezone=True), nullable=False)
    fetched_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))
    extracted_at = Column(TIMESTAMP(timezone=True))
    news_article_id = Column(BigInteger, ForeignKey("news_articles.id", ondelete="SET NULL"), nullable=True)

    __table_args__ = (
        Index("uq_statement_articles_channel_url", "channel_key", "url_hash", unique=True),
        Index("idx_statement_articles_pending", "published_at", postgresql_where=text("extracted_at IS NULL")),
        Index("idx_statement_articles_news_article", "channel_key", "news_article_id"),
    )


class Statement(Base):
    """A statement by ``speaker`` (optionally about ``target``) at ``said_at``."""

    __tablename__ = "statements"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    dedup_key = Column(String(64), nullable=False, unique=True)
    # Speaker, target and quote without the day: repeats within a few days merge into one row.
    quote_key = Column(String(64), nullable=True)

    speaker_id = Column(Integer, ForeignKey("actors.id", ondelete="CASCADE"), nullable=False)
    target_id = Column(Integer, ForeignKey("actors.id", ondelete="CASCADE"), nullable=True)
    said_at = Column(TIMESTAMP(timezone=True), nullable=False)

    quote = Column(Text, nullable=False)          # verbatim span of the source text
    context = Column(Text)                        # full headline/summary the quote came from
    language = Column(String(8), nullable=False, default="en")
    is_direct_quote = Column(Boolean, nullable=False, default=False)
    verb = Column(String(32))
    topic = Column(String(32), nullable=False, default="general")
    stance = Column(Float, nullable=False, default=0.0)  # -1 hostile .. +1 conciliatory
    # Tone of the sentence itself and what it does (app/statements/sense.py, packs' narratives)
    sentiment = Column(Float)  # -1 negative .. +1 positive
    sentiment_label = Column(String(8))  # negative | neutral | positive
    sense_method = Column(String(32))  # rules | <model name>
    narrative = Column(String(24), nullable=False, server_default="statement", index=True)
    confidence = Column(Float, nullable=False, default=0.5)
    extraction_method = Column(String(16), nullable=False, default="rule")  # rule | llm
    domains = Column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    channel_key = Column(String(64), ForeignKey("statement_channels.key", ondelete="SET NULL"), nullable=True)
    source_name = Column(String(160))
    source_url = Column(Text)
    article_id = Column(
        BigInteger,
        ForeignKey("statement_articles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    mention_count = Column(Integer, nullable=False, default=1)  # syndicated copies merged here

    created_at = Column(TIMESTAMP(timezone=True), server_default=text("NOW()"))

    __table_args__ = (
        Index("idx_statements_speaker_time", "speaker_id", "said_at"),
        Index("idx_statements_target_time", "target_id", "said_at"),
        Index("idx_statements_said_at", "said_at"),
        Index("idx_statements_domains", "domains", postgresql_using="gin"),
        Index("ix_statements_quote_key_said_at", "quote_key", "said_at"),
    )
