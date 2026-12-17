"""Pydantic schemas for the who-said-what Statements API."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class ActorRef(BaseModel):
    slug: str
    name: str
    actor_type: str


class ActorItem(ActorRef):
    country: Optional[str] = None
    role: Optional[str] = None
    domains: list[str] = []
    statements_made: int = 0
    statements_about: int = 0
    last_statement_at: Optional[datetime] = None


class StatementItem(BaseModel):
    id: int
    speaker: ActorRef
    target: Optional[ActorRef] = None
    said_at: datetime
    quote: str
    context: Optional[str] = None
    language: str = "en"
    is_direct_quote: bool
    verb: Optional[str] = None
    topic: str
    stance: float
    confidence: float
    extraction_method: str
    domains: list[str] = []
    channel_key: Optional[str] = None
    source_name: Optional[str] = None
    source_url: Optional[str] = None
    mention_count: int


class StatementListResponse(BaseModel):
    total: int
    items: list[StatementItem]


class PairCount(BaseModel):
    speaker: ActorRef
    target: ActorRef
    count: int
    avg_stance: float


class SpeakerCount(BaseModel):
    actor: ActorRef
    count: int
    avg_stance: float


class TopicCount(BaseModel):
    topic: str
    count: int


class StatementSummaryResponse(BaseModel):
    domain: Optional[str] = None
    days: int
    total: int
    last_24h: int
    pending_articles: int
    anomalies: int
    top_speakers: list[SpeakerCount]
    top_targets: list[SpeakerCount]
    top_pairs: list[PairCount]
    topics: list[TopicCount]


class AnomalyItem(BaseModel):
    kind: str
    speaker: Optional[ActorRef] = None
    target: Optional[ActorRef] = None
    detected_at: datetime
    severity: float
    description: str
    topic: Optional[str] = None
    stance_delta: Optional[float] = None
    before: Optional[StatementItem] = None
    after: Optional[StatementItem] = None
    statement_count: int = 0


class DomainItem(BaseModel):
    key: str
    name: str
    description: str
    actor_count: int
    topics: list[str]
    statement_count: int = 0
    channel_count: int = 0


class ChannelItem(BaseModel):
    key: str
    name: str
    kind: str
    language: str
    domains: list[str]
    enabled: bool
    in_config: bool
    last_fetched_at: Optional[datetime] = None
    last_status: Optional[str] = None
    last_error: Optional[str] = None
    last_item_count: Optional[int] = None
    items_total: int = 0
    statement_count: int = 0


class CandidateExample(BaseModel):
    title: str
    url: str
    source_name: Optional[str] = None
    published_at: datetime


class CandidateItem(BaseModel):
    """A Hebrew politician found by title, waiting for approval."""

    id: int
    domain: str
    name: str
    surname: str
    name_variants: dict[str, int]
    titles: dict[str, int]
    sightings: int
    status: str  # pending | approved | declined
    first_seen_at: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    actor: Optional[ActorRef] = None
    examples: list[CandidateExample] = []


class CandidateApprove(BaseModel):
    name: Optional[str] = Field(None, max_length=128, description="Hebrew name as it should be matched; default: as found")
    name_en: Optional[str] = Field(None, max_length=128, description="English name (shown in the tab, also matched)")
    match_surname: bool = Field(False, description="Also match the bare surname (off: many surnames are ordinary words)")
    aliases: list[str] = Field(default_factory=list, max_length=20)
    role: Optional[str] = Field(None, max_length=128)


class CandidateApproveResult(BaseModel):
    candidate: CandidateItem
    articles_reread: int
    statements: int
