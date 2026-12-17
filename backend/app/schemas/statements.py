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
    aliases: list[str] = []
    affiliations: list[str] = []
    origin: str = "pack"  # pack (from the file) | approved (from a candidate) | manual (added/edited via API)
    active: bool = True
    updated_at: Optional[datetime] = None
    statements_made: int = 0
    statements_about: int = 0
    last_statement_at: Optional[datetime] = None


class ActorCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=128, description="Display name")
    aliases: list[str] = Field(default_factory=list, max_length=40,
                               description="Names matched in headlines, any language (default: the name)")
    domains: list[str] = Field(..., min_length=1, description="Pack keys, e.g. israel_politics")
    slug: Optional[str] = Field(None, max_length=64, description="Id (default: from the name)")
    actor_type: str = Field("person", pattern="^(person|state|org)$")
    country: Optional[str] = Field(None, max_length=64)
    role: Optional[str] = Field(None, max_length=128)
    affiliations: list[str] = Field(default_factory=list, description="Slugs of parties/institutions they belong to")


class ActorUpdate(BaseModel):
    """Only the fields sent are changed."""

    name: Optional[str] = Field(None, min_length=1, max_length=128)
    aliases: Optional[list[str]] = Field(None, max_length=40)
    domains: Optional[list[str]] = None
    actor_type: Optional[str] = Field(None, pattern="^(person|state|org)$")
    country: Optional[str] = Field(None, max_length=64)
    role: Optional[str] = Field(None, max_length=128)
    affiliations: Optional[list[str]] = None


class ActorChangeResult(BaseModel):
    actor: ActorItem
    articles_reread: int
    statements: int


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
    sentiment: Optional[float] = None  # tone of the sentence: -1 negative .. +1 positive
    sentiment_label: Optional[str] = None  # negative | neutral | positive
    sense_method: Optional[str] = None  # rules | model name
    narrative: str = "statement"  # what the statement does: threat, accusation, demand...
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


class NarrativeCount(BaseModel):
    narrative: str
    label: str
    count: int
    avg_sentiment: float = 0.0


class SentimentCount(BaseModel):
    label: str  # negative | neutral | positive
    count: int


class NarrativeInfo(BaseModel):
    key: str
    label: str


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
    narratives: list[NarrativeCount] = []
    sentiments: list[SentimentCount] = []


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
    narratives: list[NarrativeInfo] = []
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
