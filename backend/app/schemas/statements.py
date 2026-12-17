"""Pydantic schemas for the who-said-what Statements API."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class ActorRef(BaseModel):
    slug: str
    name: str
    actor_type: str


class ActorItem(ActorRef):
    country: Optional[str] = None
    role: Optional[str] = None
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
    is_direct_quote: bool
    verb: Optional[str] = None
    topic: str
    stance: float
    confidence: float
    extraction_method: str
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
