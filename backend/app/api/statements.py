"""Who-said-what Statements REST API.

Every read endpoint takes an optional ``domain`` (a topic pack key such as
``oil_geopolitics`` or ``israel_politics``) to scope results to one subject area.

- ``GET /api/statements``: Statements filtered by speaker, target, topic, text and time.
- ``GET /api/statements/domains``: Topic packs with actor/statement/channel counts.
- ``GET /api/statements/channels``: Configured news channels and their fetch health.
- ``GET /api/statements/actors``: Actors with statement counts.
- ``GET /api/statements/summary``: KPI strip: volume, top speakers/targets/pairs, topics.
- ``GET /api/statements/anomalies``: Stance flips ("X said Z, then T"), new targets, bursts.
- ``POST /api/statements/refresh``: Fetch all channels and extract now (admin token).
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.debug import require_debug_token
from app.database import get_db
from app.models.statements import (
    Actor,
    ActorCandidate,
    ActorCandidateMention,
    Statement,
    StatementArticle,
    StatementChannel,
)
from app.schemas.statements import (
    ActorChangeResult,
    ActorCreate,
    ActorUpdate,
    CandidateApprove,
    CandidateApproveResult,
    CandidateExample,
    CandidateItem,
    ActorItem,
    ActorRef,
    AnomalyItem,
    ChannelItem,
    DomainItem,
    PairCount,
    SpeakerCount,
    StatementItem,
    StatementListResponse,
    StatementSummaryResponse,
    TopicCount,
    NarrativeCount,
    NarrativeInfo,
    SentimentCount,
)
from app.statements.anomalies import StatementPoint, detect_all
from app.statements.catalog import domain_packs, get_catalog
from app.statements import actors_admin
from app.statements import candidates as cand_service
from app.statements.ingestor import BATCH_SIZE, StatementIngestor, statement_counts

router = APIRouter()

# History loaded for anomaly detection, so "new target" means new over this span.
ANOMALY_HISTORY_DAYS = 180

DomainQuery = Query(None, description="Topic pack key, e.g. oil_geopolitics or israel_politics")
StartQuery = Query(None, description="First day (YYYY-MM-DD, UTC). Replaces days; for past years.")
EndQuery = Query(None, description="Last day included (YYYY-MM-DD, UTC). Default: today.")


def _window(days: int, start: Optional[date], end: Optional[date]) -> tuple[datetime, datetime]:
    """[since, until): the last ``days`` days, or the dates given (e.g. 2021-05-01..2021-05-31)."""
    now = datetime.now(timezone.utc)
    until = min(now, datetime.combine(end, time.min, tzinfo=timezone.utc) + timedelta(days=1)) if end else now
    since = datetime.combine(start, time.min, tzinfo=timezone.utc) if start else until - timedelta(days=days)
    if since >= until:
        raise HTTPException(status_code=400, detail="start must be on or before end (and not in the future)")
    return since, until


def _check_domain(domain: Optional[str]) -> Optional[str]:
    if domain and domain not in domain_packs():
        raise HTTPException(status_code=404, detail=f"Unknown domain '{domain}'; known: {sorted(domain_packs())}")
    return domain


def _in_domain(domain: Optional[str]):
    return Statement.domains.contains([domain]) if domain else True


def _ref(a: Optional[Actor]) -> Optional[ActorRef]:
    return ActorRef(slug=a.slug, name=a.name, actor_type=a.actor_type) if a else None


async def _actor_map(db: AsyncSession) -> dict[int, Actor]:
    return {a.id: a for a in (await db.execute(select(Actor))).scalars().all()}


async def _actor_id(db: AsyncSession, slug: Optional[str]) -> Optional[int]:
    if not slug:
        return None
    aid = (await db.execute(select(Actor.id).where(Actor.slug == slug))).scalar()
    if aid is None:
        raise HTTPException(status_code=404, detail=f"Unknown actor '{slug}'")
    return aid


def _item(st: Statement, actors: dict[int, Actor]) -> StatementItem:
    return StatementItem(
        id=st.id,
        speaker=_ref(actors[st.speaker_id]),
        target=_ref(actors.get(st.target_id)) if st.target_id else None,
        said_at=st.said_at,
        quote=st.quote,
        context=st.context,
        language=st.language,
        is_direct_quote=st.is_direct_quote,
        verb=st.verb,
        topic=st.topic,
        stance=st.stance,
        confidence=st.confidence,
        extraction_method=st.extraction_method,
        sentiment=st.sentiment,
        sentiment_label=st.sentiment_label,
        sense_method=st.sense_method,
        narrative=st.narrative or "statement",
        domains=list(st.domains or []),
        channel_key=st.channel_key,
        source_name=st.source_name,
        source_url=st.source_url,
        mention_count=st.mention_count,
    )


@router.get("", response_model=StatementListResponse)
async def list_statements(
    domain: Optional[str] = DomainQuery,
    speaker: Optional[str] = Query(None, description="Speaker actor slug"),
    target: Optional[str] = Query(None, description="Target actor slug"),
    about: Optional[str] = Query(None, description="Actor slug as speaker OR target"),
    topic: Optional[str] = Query(None),
    narrative: Optional[str] = Query(None, max_length=24, description="threat, accusation, demand... (see /domains)"),
    sentiment: Optional[str] = Query(None, pattern="^(negative|neutral|positive)$"),
    channel: Optional[str] = Query(None, description="Channel key"),
    q: Optional[str] = Query(None, max_length=200, description="Text search in the quote"),
    days: int = Query(90, ge=1, le=3650),
    start: Optional[date] = StartQuery,
    end: Optional[date] = EndQuery,
    min_confidence: float = Query(0.0, ge=0.0, le=1.0),
    direct_only: bool = Query(False),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    """What did ``speaker`` say about ``target``? Newest first."""
    _check_domain(domain)
    since, until = _window(days, start, end)
    conds = [Statement.said_at >= since, Statement.said_at < until, Statement.confidence >= min_confidence, _in_domain(domain)]
    speaker_id = await _actor_id(db, speaker)
    target_id = await _actor_id(db, target)
    about_id = await _actor_id(db, about)
    if speaker_id is not None:
        conds.append(Statement.speaker_id == speaker_id)
    if target_id is not None:
        conds.append(Statement.target_id == target_id)
    if about_id is not None:
        conds.append(or_(Statement.speaker_id == about_id, Statement.target_id == about_id))
    if topic:
        conds.append(Statement.topic == topic)
    if narrative:
        conds.append(Statement.narrative == narrative)
    if sentiment:
        conds.append(Statement.sentiment_label == sentiment)
    if channel:
        conds.append(Statement.channel_key == channel)
    if q:
        conds.append(Statement.quote.ilike(f"%{q.replace('%', '').replace('_', '')}%"))
    if direct_only:
        conds.append(Statement.is_direct_quote.is_(True))

    total = (await db.execute(select(func.count()).select_from(Statement).where(*conds))).scalar() or 0
    rows = (
        await db.execute(
            select(Statement).where(*conds).order_by(Statement.said_at.desc(), Statement.id.desc()).offset(offset).limit(limit)
        )
    ).scalars().all()
    actors = await _actor_map(db)
    return StatementListResponse(total=total, items=[_item(s, actors) for s in rows])


def _narratives(domains: Optional[tuple[str, ...]]) -> list[NarrativeInfo]:
    rules = get_catalog(domains).narratives
    return [NarrativeInfo(key=r.key, label=r.label) for r in rules] + [NarrativeInfo(key="statement", label="Statement")]


@router.get("/domains", response_model=list[DomainItem])
async def list_domains(db: AsyncSession = Depends(get_db)):
    """Topic packs (config/packs/*.toml) that statements can be scoped to."""
    out = []
    channels = (await db.execute(select(StatementChannel.domains).where(StatementChannel.in_config.is_(True)))).scalars().all()
    for key, pack in domain_packs().items():
        count = (
            await db.execute(select(func.count()).select_from(Statement).where(Statement.domains.contains([key])))
        ).scalar() or 0
        out.append(
            DomainItem(
                key=key,
                name=pack.name,
                description=pack.description,
                actor_count=len(pack.actors),
                topics=get_catalog((key,)).topic_list,
                narratives=_narratives((key,)),
                statement_count=count,
                channel_count=sum(1 for doms in channels if key in (doms or [])),
            )
        )
    return out


@router.get("/channels", response_model=list[ChannelItem])
async def list_channels(domain: Optional[str] = DomainQuery, db: AsyncSession = Depends(get_db)):
    """News channels from channels.toml with the health of their last fetch."""
    _check_domain(domain)
    counts = dict(
        (await db.execute(select(Statement.channel_key, func.count()).group_by(Statement.channel_key))).all()
    )
    rows = (await db.execute(select(StatementChannel).order_by(StatementChannel.name))).scalars().all()
    return [
        ChannelItem(
            key=c.key, name=c.name, kind=c.kind, language=c.language, domains=list(c.domains or []),
            enabled=c.enabled, in_config=c.in_config, last_fetched_at=c.last_fetched_at,
            last_status=c.last_status, last_error=c.last_error, last_item_count=c.last_item_count,
            items_total=c.items_total, statement_count=counts.get(c.key, 0),
        )
        for c in rows
        if not domain or domain in (c.domains or [])
    ]


@router.get("/actors", response_model=list[ActorItem])
async def list_actors(
    domain: Optional[str] = DomainQuery,
    active_only: bool = Query(False, description="Only actors with at least one statement"),
    include_removed: bool = Query(False, description="Also actors removed through the API"),
    db: AsyncSession = Depends(get_db),
):
    """Everyone the extractor can recognise (file list + database), with statement counts."""
    _check_domain(domain)
    in_dom = _in_domain(domain)
    made = dict(
        (await db.execute(select(Statement.speaker_id, func.count()).where(in_dom).group_by(Statement.speaker_id))).all()
    )
    about = dict(
        (
            await db.execute(
                select(Statement.target_id, func.count())
                .where(Statement.target_id.isnot(None), in_dom)
                .group_by(Statement.target_id)
            )
        ).all()
    )
    last = dict(
        (
            await db.execute(
                select(Statement.speaker_id, func.max(Statement.said_at)).where(in_dom).group_by(Statement.speaker_id)
            )
        ).all()
    )
    out = []
    for a in (await db.execute(select(Actor).order_by(Actor.name))).scalars().all():
        if domain and domain not in (a.domains or []):
            continue
        if not a.active and not include_removed:
            continue
        m, ab = made.get(a.id, 0), about.get(a.id, 0)
        if active_only and not (m or ab):
            continue
        out.append(_actor_item(a, m, ab, last.get(a.id)))
    out.sort(key=lambda x: -(x.statements_made + x.statements_about))
    return out


def _actor_item(a: Actor, made: int = 0, about: int = 0, last: Optional[datetime] = None) -> ActorItem:
    return ActorItem(
        slug=a.slug, name=a.name, actor_type=a.actor_type, country=a.country, role=a.role,
        domains=list(a.domains or []), aliases=list(a.aliases or []), affiliations=list(a.affiliations or []),
        origin=a.origin or "pack", active=bool(a.active), updated_at=a.updated_at,
        statements_made=made, statements_about=about, last_statement_at=last,
    )


async def _reread(article_ids: list[int]) -> int:
    """Extract these articles again now; returns statements stored."""
    total, ingestor = 0, StatementIngestor()
    for i in range(0, len(article_ids), BATCH_SIZE):
        total += (await ingestor._extract_batch(None, article_ids=article_ids[i : i + BATCH_SIZE]))["statements"]
    return total


async def _actor_change(db: AsyncSession, fn, *args, **kwargs) -> ActorChangeResult:
    try:
        actor, ids = await fn(db, *args, **kwargs)
    except actors_admin.ActorAdminError as e:
        raise HTTPException(status_code=e.status, detail=str(e))
    await db.commit()
    statements = await _reread(ids)
    await db.refresh(actor)
    made = (await db.execute(select(func.count()).select_from(Statement).where(Statement.speaker_id == actor.id))).scalar() or 0
    about = (await db.execute(select(func.count()).select_from(Statement).where(Statement.target_id == actor.id))).scalar() or 0
    return ActorChangeResult(actor=_actor_item(actor, made, about), articles_reread=len(ids), statements=statements)


@router.get("/actors/{slug}", response_model=ActorItem)
async def get_actor(slug: str, db: AsyncSession = Depends(get_db)):
    actor = (await db.execute(select(Actor).where(Actor.slug == slug))).scalar_one_or_none()
    if actor is None:
        raise HTTPException(status_code=404, detail=f"Unknown actor '{slug}'")
    made = (await db.execute(select(func.count()).select_from(Statement).where(Statement.speaker_id == actor.id))).scalar() or 0
    about = (await db.execute(select(func.count()).select_from(Statement).where(Statement.target_id == actor.id))).scalar() or 0
    return _actor_item(actor, made, about)


@router.post("/actors", response_model=ActorChangeResult, status_code=201)
async def create_actor(body: ActorCreate, db: AsyncSession = Depends(get_db)):
    """Add a person (or party/institution). Stored headlines that name them are read again."""
    return await _actor_change(db, actors_admin.create_actor, **body.model_dump())


@router.patch("/actors/{slug}", response_model=ActorChangeResult)
async def update_actor(slug: str, body: ActorUpdate, db: AsyncSession = Depends(get_db)):
    """Change some fields. A person from the file list belongs to the database afterwards."""
    return await _actor_change(db, actors_admin.update_actor, slug, body.model_dump(exclude_unset=True))


@router.delete("/actors/{slug}", response_model=ActorChangeResult)
async def remove_actor(slug: str, db: AsyncSession = Depends(get_db)):
    """Stop recognising this actor and drop their statements (undo with reset or an edit)."""
    return await _actor_change(db, actors_admin.remove_actor, slug)


@router.post("/actors/{slug}/reset", response_model=ActorChangeResult)
async def reset_actor(slug: str, db: AsyncSession = Depends(get_db)):
    """Back to the version in the file list (undoes edits and removal)."""
    return await _actor_change(db, actors_admin.reset_actor, slug)


async def _anomalies(
    db: AsyncSession, since: datetime, until: datetime, actors: dict[int, Actor], domain: Optional[str]
) -> list[AnomalyItem]:
    """Anomalies detected in [since, until), judged against what was said up to 180 days before."""
    history_start = min(until - timedelta(days=ANOMALY_HISTORY_DAYS), since - timedelta(days=30))
    rows = (
        await db.execute(
            select(
                Statement.id, Statement.speaker_id, Statement.target_id, Statement.topic,
                Statement.said_at, Statement.stance,
            ).where(
                Statement.said_at >= history_start, Statement.said_at < until,
                Statement.confidence >= 0.4, _in_domain(domain),
            )
        )
    ).all()
    slug = {aid: a.slug for aid, a in actors.items()}
    by_slug = {a.slug: a for a in actors.values()}
    points = [
        StatementPoint(id=r.id, speaker=slug[r.speaker_id], target=slug.get(r.target_id) if r.target_id else None,
                       topic=r.topic, said_at=r.said_at, stance=r.stance)
        for r in rows
    ]
    found = detect_all(points, now=until, since=since)

    ids = {i for a in found for i in (a.before_id, a.after_id) if i}
    stmts = {}
    if ids:
        stmts = {s.id: s for s in (await db.execute(select(Statement).where(Statement.id.in_(ids)))).scalars().all()}
    return [
        AnomalyItem(
            kind=a.kind,
            speaker=_ref(by_slug.get(a.speaker)) if a.speaker else None,
            target=_ref(by_slug.get(a.target)) if a.target else None,
            detected_at=a.detected_at,
            severity=a.severity,
            description=a.description,
            topic=a.topic,
            stance_delta=a.stance_delta,
            before=_item(stmts[a.before_id], actors) if a.before_id in stmts else None,
            after=_item(stmts[a.after_id], actors) if a.after_id in stmts else None,
            statement_count=len(a.statement_ids),
        )
        for a in found
    ]


@router.get("/anomalies", response_model=list[AnomalyItem])
async def list_anomalies(
    domain: Optional[str] = DomainQuery,
    days: int = Query(30, ge=1, le=365),
    start: Optional[date] = StartQuery,
    end: Optional[date] = EndQuery,
    kind: Optional[str] = Query(None, pattern="^(stance_flip|new_target|burst)$"),
    speaker: Optional[str] = Query(None),
    target: Optional[str] = Query(None),
    limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """Moments where what someone said is out of line with what they said before."""
    _check_domain(domain)
    actors = await _actor_map(db)
    since, until = _window(days, start, end)
    items = await _anomalies(db, since, until, actors, domain)
    if kind:
        items = [a for a in items if a.kind == kind]
    if speaker:
        items = [a for a in items if a.speaker and a.speaker.slug == speaker]
    if target:
        items = [a for a in items if a.target and a.target.slug == target]
    return items[:limit]


@router.get("/summary", response_model=StatementSummaryResponse)
async def statements_summary(
    domain: Optional[str] = DomainQuery,
    days: int = Query(30, ge=1, le=3650),
    start: Optional[date] = StartQuery,
    end: Optional[date] = EndQuery,
    db: AsyncSession = Depends(get_db),
):
    _check_domain(domain)
    now = datetime.now(timezone.utc)
    since, until = _window(days, start, end)
    actors = await _actor_map(db)
    in_window = [Statement.said_at >= since, Statement.said_at < until, _in_domain(domain)]

    total = (await db.execute(select(func.count()).select_from(Statement).where(*in_window))).scalar() or 0
    last_24h = (
        await db.execute(
            select(func.count()).select_from(Statement)
            .where(Statement.said_at >= now - timedelta(hours=24), _in_domain(domain))
        )
    ).scalar() or 0
    counts = await statement_counts(db)

    speakers = (
        await db.execute(
            select(Statement.speaker_id, func.count(), func.avg(Statement.stance))
            .where(*in_window).group_by(Statement.speaker_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    targets = (
        await db.execute(
            select(Statement.target_id, func.count(), func.avg(Statement.stance))
            .where(*in_window, Statement.target_id.isnot(None))
            .group_by(Statement.target_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    pairs = (
        await db.execute(
            select(Statement.speaker_id, Statement.target_id, func.count(), func.avg(Statement.stance))
            .where(*in_window, Statement.target_id.isnot(None))
            .group_by(Statement.speaker_id, Statement.target_id).order_by(func.count().desc()).limit(10)
        )
    ).all()
    topics = (
        await db.execute(
            select(Statement.topic, func.count()).where(*in_window).group_by(Statement.topic).order_by(func.count().desc())
        )
    ).all()
    narr_rows = (
        await db.execute(
            select(Statement.narrative, func.count(), func.avg(Statement.sentiment))
            .where(*in_window).group_by(Statement.narrative).order_by(func.count().desc())
        )
    ).all()
    labels = {n.key: n.label for n in _narratives((domain,) if domain else None)}
    sentiments = (
        await db.execute(
            select(Statement.sentiment_label, func.count())
            .where(*in_window, Statement.sentiment_label.isnot(None)).group_by(Statement.sentiment_label)
        )
    ).all()
    anomalies = await _anomalies(db, max(since, until - timedelta(days=30)), until, actors, domain)

    return StatementSummaryResponse(
        domain=domain,
        days=max(1, round((until - since).total_seconds() / 86400)),
        total=total,
        last_24h=last_24h,
        pending_articles=counts["pending_articles"],
        anomalies=len(anomalies),
        top_speakers=[SpeakerCount(actor=_ref(actors[s]), count=c, avg_stance=round(float(a or 0), 3)) for s, c, a in speakers],
        top_targets=[SpeakerCount(actor=_ref(actors[t]), count=c, avg_stance=round(float(a or 0), 3)) for t, c, a in targets],
        top_pairs=[
            PairCount(speaker=_ref(actors[s]), target=_ref(actors[t]), count=c, avg_stance=round(float(a or 0), 3))
            for s, t, c, a in pairs
        ],
        topics=[TopicCount(topic=t, count=c) for t, c in topics],
        narratives=[
            NarrativeCount(narrative=n, label=labels.get(n, n.title()), count=c, avg_sentiment=round(float(a or 0), 3))
            for n, c, a in narr_rows
        ],
        sentiments=[SentimentCount(label=lbl, count=c) for lbl, c in sentiments],
    )


# ── People to approve ──────────────────────────────────────────────────────


async def _candidate_item(db: AsyncSession, c: ActorCandidate, examples: int = 3) -> CandidateItem:
    rows = (
        await db.execute(
            select(StatementArticle.title, StatementArticle.url, StatementArticle.source_name, StatementArticle.published_at)
            .join(ActorCandidateMention, ActorCandidateMention.article_id == StatementArticle.id)
            .where(ActorCandidateMention.candidate_id == c.id)
            .order_by(StatementArticle.published_at.desc())
            .limit(examples)
        )
    ).all() if examples else []
    actor = await db.get(Actor, c.actor_id) if c.actor_id else None
    return CandidateItem(
        id=c.id, domain=c.domain, name=c.name, surname=c.surname,
        name_variants=dict(c.name_variants or {}), titles=dict(c.titles or {}), sightings=c.sightings,
        status=c.status, first_seen_at=c.first_seen_at, last_seen_at=c.last_seen_at, decided_at=c.decided_at,
        actor=_ref(actor) if actor else None,
        examples=[CandidateExample(title=t, url=u, source_name=sn, published_at=p) for t, u, sn, p in rows],
    )


@router.get("/candidates", response_model=list[CandidateItem])
async def list_candidates(
    domain: Optional[str] = DomainQuery,
    status: str = Query("pending", pattern="^(pending|approved|declined)$"),
    min_sightings: int = Query(2, ge=1, description="Hide names seen fewer times (most one-offs are noise)"),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
):
    """Hebrew politicians found by title ("ח"כ X") who are not known actors: approve or decline."""
    _check_domain(domain)
    q = select(ActorCandidate).where(ActorCandidate.status == status, ActorCandidate.sightings >= min_sightings)
    if domain:
        q = q.where(ActorCandidate.domain == domain)
    order = ActorCandidate.sightings.desc() if status == "pending" else ActorCandidate.decided_at.desc()
    rows = (await db.execute(q.order_by(order, ActorCandidate.id).limit(limit))).scalars().all()
    return [await _candidate_item(db, c) for c in rows]


@router.post("/candidates/{candidate_id}/approve", response_model=CandidateApproveResult)
async def approve_candidate(candidate_id: int, body: CandidateApprove, db: AsyncSession = Depends(get_db)):
    """Add the person as an actor and read the articles that named them again."""
    try:
        actor, article_ids = await cand_service.approve(
            db, candidate_id, name=body.name, name_en=body.name_en, match_surname=body.match_surname,
            aliases=tuple(body.aliases), role=body.role,
        )
    except cand_service.CandidateError as e:
        raise HTTPException(status_code=409 if "already" in str(e) else 404, detail=str(e))
    await db.commit()
    statements = await _reread(article_ids)
    cand = await db.get(ActorCandidate, candidate_id)
    await db.refresh(cand)
    return CandidateApproveResult(
        candidate=await _candidate_item(db, cand), articles_reread=len(article_ids), statements=statements
    )


@router.post("/candidates/{candidate_id}/decline", response_model=CandidateItem)
async def decline_candidate(candidate_id: int, db: AsyncSession = Depends(get_db)):
    """Not a person to track: hidden and never proposed again (can be reopened)."""
    try:
        cand = await cand_service.decline(db, candidate_id)
    except cand_service.CandidateError as e:
        raise HTTPException(status_code=409 if "already" in str(e) else 404, detail=str(e))
    await db.commit()
    return await _candidate_item(db, cand, examples=0)


@router.post("/candidates/{candidate_id}/reopen", response_model=CandidateItem)
async def reopen_candidate(candidate_id: int, db: AsyncSession = Depends(get_db)):
    """Undo a decline."""
    try:
        cand = await cand_service.reopen(db, candidate_id)
    except cand_service.CandidateError as e:
        raise HTTPException(status_code=409 if "only" in str(e) else 404, detail=str(e))
    await db.commit()
    return await _candidate_item(db, cand)


@router.post("/refresh", dependencies=[Depends(require_debug_token)])
async def refresh_statements(batches: int = Query(1, ge=1, le=20)):
    """Fetch every enabled channel now and extract (the worker also does this on schedule)."""
    return await StatementIngestor().run_once(max_batches=batches, force_fetch=True)
